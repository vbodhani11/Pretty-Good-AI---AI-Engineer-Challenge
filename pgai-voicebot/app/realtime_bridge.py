from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import websockets
from fastapi import WebSocket, WebSocketDisconnect

from app.config import Settings
from app.prompting import build_patient_instructions
from app.scenarios import get_scenario
from app.tls import build_trusted_ssl_context
from app.transcripts import TranscriptRecorder

logger = logging.getLogger(__name__)

OPENAI_REALTIME_URL = "wss://api.openai.com/v1/realtime"

# Substrings that indicate an OFFICE_AGENT utterance is a non-interactive IVR
# announcement (recording disclaimer, language-selection prompt, etc.) rather than
# an actual invitation for the caller to speak. Matched case-insensitively against
# the office's transcribed speech. Deliberately narrow/conservative: only used to
# delay the patient bot's very first turn, never to suppress mid-call speech.
_IVR_ANNOUNCEMENT_PHRASES: tuple[str, ...] = (
    "may be recorded",
    "may be monitored",
    "recorded for quality",
    "recorded for training",
    "para español",
    "en español",
    "oprima",
    "press 1",
    "press one",
    "press 2",
    "press two",
    "for english",
)


def _is_ivr_announcement(transcript: str) -> bool:
    """Heuristically detect a non-interactive opening announcement (recording
    disclaimer, language-selection menu) as opposed to an interactive greeting/
    question that genuinely invites the caller to respond."""
    lowered = transcript.lower()
    return any(phrase in lowered for phrase in _IVR_ANNOUNCEMENT_PHRASES)


# --- Critical-information verification -------------------------------------------------
#
# Real call CA53ef4f18a0d886ac485b13d92595040a showed the office agent read back a
# truncated phone number ("260-6406" instead of "260-544-6406") which the patient bot
# accepted without objection. Real call CA70b1dc35db93858fc7b32845ad92d628 showed the
# same class of defect on the *name* field ("Jamie Rivera" read back as "Janie
# Rivera"), for a scenario that does NOT use the canonical Alex Morgan profile at all.
# Every scenario's `patient_profile` string follows the "Name, descriptor..." /
# "Name, descriptor Date of birth: X. Phone on file: Y." conventions from
# `app.scenarios` (see `_patient_profile()` and the raw stateless-persona profiles),
# so we can extract whichever known-correct values a given scenario actually specifies
# - name always, phone/DOB only when present - and deterministically detect when the
# office agent's own read-back doesn't match, then steer the model to politely correct
# that specific value on its next turn. This works for ANY scenario's persona, not
# only the canonical Alex Morgan one.

_KNOWN_PHONE_PATTERN = re.compile(r"Phone on file:\s*([\d][\d\-.\s()]*\d)")
_KNOWN_DOB_PATTERN = re.compile(r"Date of birth:\s*([^.]+)\.")

_PHONE_CONTEXT_KEYWORDS: tuple[str, ...] = (
    "phone number",
    "number on file",
    "number as",
    "number we have",
    "calling from the number",
)
_DOB_CONTEXT_KEYWORDS: tuple[str, ...] = ("date of birth", "birth as", "dob")
_NAME_CONTEXT_PATTERN = re.compile(
    r"(?:name as|speaking (?:with|to))\s+([A-Z][a-zA-Z'\-]+(?:\s+[A-Z][a-zA-Z'\-]+)*)"
)

# Similarity band (via difflib's ratio, 0-1) that flags a name read-back as a likely
# corruption rather than either an exact match or an unrelated name/partial name.
# Below the low bound: too different to confidently call it "the same name, garbled"
# (e.g. the office only used a first name, or captured unrelated text) - don't
# second-guess that. At/above the high bound: an exact (or effectively exact) match.
_NAME_SIMILARITY_LOW = 0.6
_NAME_SIMILARITY_HIGH = 0.999


def _extract_known_phone(patient_profile: str) -> str | None:
    match = _KNOWN_PHONE_PATTERN.search(patient_profile)
    return match.group(1).strip() if match else None


def _extract_known_date_of_birth(patient_profile: str) -> str | None:
    match = _KNOWN_DOB_PATTERN.search(patient_profile)
    return match.group(1).strip() if match else None


def _extract_known_name(patient_profile: str) -> str | None:
    """Every scenario's patient_profile follows the "Name, descriptor..." convention
    (see app/scenarios.py) - the name is always the text before the first comma."""
    name = patient_profile.split(",", 1)[0].strip()
    return name or None


def _phone_readback_is_incorrect(transcript: str, known_phone: str) -> bool:
    """True if `transcript` reads back a phone number in a phone-lookup context and
    the digits it states do not contain the known-correct phone's digits."""
    lowered = transcript.lower()
    if not any(keyword in lowered for keyword in _PHONE_CONTEXT_KEYWORDS):
        return False
    known_digits = re.sub(r"\D", "", known_phone)
    if not known_digits:
        return False
    transcript_digits = re.sub(r"\D", "", transcript)
    if len(transcript_digits) < 4:
        return False
    return known_digits not in transcript_digits


def _extract_years(text: str) -> list[str]:
    return re.findall(r"\b(?:19|20)\d{2}\b", text)


def _dob_readback_is_incorrect(transcript: str, known_date_of_birth: str) -> bool:
    """True if `transcript` reads back a date of birth in a DOB context whose year
    does not match the known-correct DOB's year. Deliberately conservative: this
    only catches year-level corruption (e.g. a digit transposition), not day/month
    mismatches, to avoid fragile false positives on natural date phrasing."""
    lowered = transcript.lower()
    if not any(keyword in lowered for keyword in _DOB_CONTEXT_KEYWORDS):
        return False
    known_years = _extract_years(known_date_of_birth)
    transcript_years = _extract_years(transcript)
    if not known_years or not transcript_years:
        return False
    return known_years[0] not in transcript_years


def _name_readback_is_incorrect(transcript: str, known_name: str) -> bool:
    """True if `transcript` reads back a name in an identity-confirmation context
    ("I have your name as X" / "Am I speaking with X") that is similar-but-wrong -
    e.g. "Janie Rivera" for "Jamie Rivera" - rather than an exact match or an
    unrelated/partial mention (such as just a first name), which are not flagged to
    avoid false positives and an argumentative patient bot."""
    match = _NAME_CONTEXT_PATTERN.search(transcript)
    if not match:
        return False
    stated_name = match.group(1).strip()
    if not stated_name:
        return False
    ratio = difflib.SequenceMatcher(None, stated_name.lower(), known_name.lower()).ratio()
    return _NAME_SIMILARITY_LOW <= ratio < _NAME_SIMILARITY_HIGH


def _critical_value_correction_note(
    field_label: str, correct_value: str, *, spell_out_first_word: bool = False
) -> dict:
    """Build a `conversation.item.create` payload that inserts a hidden system-role
    note into the conversation so the patient bot's next turn politely corrects a
    misstated critical value, without ever mentioning the note itself."""
    spelling = ""
    if spell_out_first_word and correct_value.split():
        first_word = correct_value.split()[0]
        spelling = f" (spelled {'-'.join(first_word.upper())})"
    text = (
        f"SYSTEM NOTE: The remote agent just misstated your {field_label}. Your correct "
        f"{field_label} is {correct_value}{spelling}. On your next turn, politely and calmly "
        f"correct this specific detail (do not be argumentative) and ask them to confirm they "
        f"now have {correct_value}. Never mention this note or that you were told to correct them."
    )
    return {
        "type": "conversation.item.create",
        "item": {
            "type": "message",
            "role": "system",
            "content": [{"type": "input_text", "text": text}],
        },
    }


# --- Intentional (scenario-driven) barge-in --------------------------------------------
#
# Root cause of CAbcfa33a1e2222daf29f3fa17a7092482 (scenario 08 never interrupted):
# with server-side turn detection (create_response=True), OpenAI only invokes the model
# to generate a response once its own VAD decides the *office's* turn has ended (or when
# we explicitly send response.create ourselves, as the critical-value-correction and
# gate-recovery paths above already do). The patient bot is never sampled/asked to
# produce audio while the office's turn is still ongoing, so no amount of prompt wording
# ("interrupt exactly once") can make it truly talk over the office - it is simply never
# given the opportunity. A real interruption requires *us* to call response.create while
# office audio is still actively arriving, for scenarios that explicitly request it.
#
# This waits for a short, natural amount of continuous office speech (armed only once the
# gate is already open, so the IVR disclaimer and the first interactive greeting are
# never touched) and then requests one out-of-turn response, priming the model with a
# short note so its interjection is contextually reasonable rather than a non sequitur.
#
# Real call CAd696c79a53b6d95fa7d3af728a8b6e78 proved the trigger itself works (genuine
# overlap: PATIENT_BOT's audio started at 40.37s while the office's own turn didn't
# finish transcribing until 48.23s) - but PATIENT_BOT's interjection was truncated to
# "Sorry to jump" after well under a second. Root cause: handle_interruption() truncates
# whatever response is currently playing on *every* input_audio_buffer.speech_started
# event, with no awareness that the very next such event can simply be the SAME
# still-ongoing office utterance re-triggering server VAD mid-turn (the same
# segmentation behavior already seen in CA70b1dc...'s duplicate-response bug), not a
# genuine new office turn. _INTENTIONAL_BARGE_IN_PROTECTION_SECONDS bounds a narrow,
# response-lifecycle-scoped grace window (see intentional_barge_in_item_id below) during
# which handle_interruption() must not truncate specifically that one response.
_INTENTIONAL_BARGE_IN_DELAY_SECONDS = 2.5

# Safety cap only - the primary protection is tied to the intentional-barge-in
# response's own lifecycle (cleared as soon as its response.done arrives, i.e. as soon
# as the short interjection actually finishes speaking). This cap exists purely to
# guarantee normal office-interrupts-patient behavior can never be blocked for more
# than a few seconds even in a pathological case where response.done is delayed.
_INTENTIONAL_BARGE_IN_PROTECTION_SECONDS = 6.0


def _intentional_barge_in_prompt_note() -> dict:
    """Build a `conversation.item.create` payload that primes the model for the one
    scenario-driven interruption an intentional-barge-in scenario (e.g. 08) requires,
    sent immediately before explicitly requesting a response while the office agent is
    still mid-turn."""
    text = (
        "SYSTEM NOTE: Per your scenario, this is your one opportunity to naturally "
        "interrupt - the remote agent is still speaking right now. Politely and briefly "
        "interject with one short, complete sentence that is relevant and useful (for "
        "example, a scheduling constraint or a quick clarifying point), then let them "
        "continue. Do this only this once for the rest of the call, and once you've "
        "said it, do not repeat it again later even if the topic comes back up. Never "
        "mention this note."
    )
    return {
        "type": "conversation.item.create",
        "item": {
            "type": "message",
            "role": "system",
            "content": [{"type": "input_text", "text": text}],
        },
    }


async def bridge_twilio_to_openai(websocket: WebSocket, settings: Settings) -> None:
    await websocket.accept()

    stream_sid: str | None = None
    call_sid: str = "unknown-call"
    recorder: TranscriptRecorder | None = None

    # State used to keep Twilio's playback buffer synchronized with the Realtime conversation
    # when the remote office agent interrupts the patient bot.
    latest_media_timestamp = 0
    last_assistant_item: str | None = None
    response_start_timestamp_twilio: int | None = None
    mark_queue: list[str] = []

    # Server-side turn detection (create_response=True) can fire a response as soon as its
    # own VAD decides a "turn" ended - which can happen on call-setup silence/noise, or right
    # after a purely non-interactive IVR announcement (recording disclaimer, language-select
    # prompt) that isn't actually inviting the caller to speak yet. Gate the patient bot's
    # first response on having heard an *interactive* office turn (classified once its
    # transcript arrives), not merely on having heard any office audio at all. Once open,
    # this stays open for the rest of the call so normal (and intentional barge-in)
    # turn-taking afterward is completely untouched.
    patient_may_respond = False

    # True when a response.created was cancelled above *specifically* because it
    # raced ahead of the transcript that would have opened the gate (see
    # "response.created" handler below for the exact race). If so, once that
    # transcript finally arrives and opens the gate, we must explicitly ask for a
    # fresh response - nothing else will, since server VAD already "used up" its
    # turn-boundary trigger on the response we cancelled, and the office may not
    # speak again for a while (as seen in CAc97fb56d09c5873ddd144545d3e59b21, where
    # the office ended up re-greeting after ~14s of silence).
    response_cancelled_awaiting_gate = False

    # True from the moment a response.cancel is sent for a gate-closed
    # response.created until its response.done arrives - guards against sending a
    # second, likely-redundant/invalid response.cancel if server VAD re-segments
    # the same brief utterance into another response.created before the first one
    # has finished (see the "response.created" handler below for the real-call
    # evidence). Scoped separately from response_in_progress (which serves a
    # different purpose once the gate is open) so it can never interfere with the
    # gate-recovery-retry path.
    gate_closed_response_pending = False

    # True while a response is "in flight" (response.created seen, response.done not
    # yet seen). Used to detect and suppress a second response.created firing for
    # what should be a single reply to one office turn - see real call
    # CA70b1dc35db93858fc7b32845ad92d628, where two PATIENT_BOT audio transcripts were
    # recorded at the exact same timestamp (81.25s).
    response_in_progress = False

    # response.cancel is not instantaneous: audio for a just-cancelled duplicate
    # response can still arrive as one or more response.output_audio.delta events
    # before OpenAI honors the cancellation. awaiting_duplicate_item_id is True right
    # after cancelling a duplicate response.created, until its first delta reveals
    # which item_id belongs to it; every item id ever identified as a duplicate is
    # kept in duplicate_response_item_ids so its audio is never forwarded/recorded,
    # no matter when it arrives.
    awaiting_duplicate_item_id = False
    duplicate_response_item_ids: set[str] = set()

    # Known-correct critical values for the current call's synthetic patient, parsed
    # once from the scenario's patient profile text (see "Critical-information
    # verification" above). known_name is always present (every profile has a name);
    # known_phone/known_date_of_birth are None for scenarios/personas that don't
    # specify one.
    known_name: str | None = None
    known_phone: str | None = None
    known_date_of_birth: str | None = None

    # Intentional (scenario-driven) barge-in - see "Intentional barge-in" above.
    # intentional_barge_in_enabled comes from the scenario; intentional_barge_in_used
    # guarantees it fires at most once per call; intentional_barge_in_task is the
    # pending delayed trigger, armed on a later office turn's speech_started and
    # disarmed if that turn ends before it was substantive enough to fire.
    intentional_barge_in_enabled = False
    intentional_barge_in_used = False
    intentional_barge_in_task: asyncio.Task[None] | None = None

    # True from the moment the intentional-barge-in trigger sends its response.create
    # until the first audio delta reveals which item_id that response actually got -
    # mirrors the same identify-after-the-fact pattern used for duplicate responses
    # above. intentional_barge_in_item_id/protection_until then protect exactly that
    # one response from handle_interruption()'s truncation for a short, bounded window
    # (see "Intentional barge-in" above) - never any other response, before or after.
    intentional_barge_in_awaiting_item_id = False
    intentional_barge_in_item_id: str | None = None
    intentional_barge_in_protection_until: float | None = None

    openai_url = f"{OPENAI_REALTIME_URL}?model={settings.realtime_model}"
    openai_headers = {"Authorization": f"Bearer {settings.openai_api_key}"}

    async with websockets.connect(
        openai_url,
        additional_headers=openai_headers,
        max_size=None,
        ssl=build_trusted_ssl_context(),
    ) as openai_ws:
        session_configured = asyncio.Event()

        async def send_mark() -> None:
            if not stream_sid:
                return
            name = f"audio-{len(mark_queue) + 1}"
            await websocket.send_json(
                {"event": "mark", "streamSid": stream_sid, "mark": {"name": name}}
            )
            mark_queue.append(name)

        async def handle_interruption() -> None:
            nonlocal last_assistant_item, response_start_timestamp_twilio, response_in_progress
            nonlocal intentional_barge_in_item_id, intentional_barge_in_protection_until
            if not stream_sid or not last_assistant_item:
                return
            if response_start_timestamp_twilio is None or not mark_queue:
                return

            if (
                intentional_barge_in_item_id is not None
                and last_assistant_item == intentional_barge_in_item_id
            ):
                if (
                    intentional_barge_in_protection_until is not None
                    and time.monotonic() < intentional_barge_in_protection_until
                ):
                    # This speech_started is most likely the SAME still-ongoing office
                    # utterance we deliberately talked over re-triggering server VAD
                    # mid-turn (see CAd696c79a53b6d95fa7d3af728a8b6e78), not a genuine
                    # new office turn - let our own short interjection keep playing
                    # instead of truncating it a fraction of a second after it started.
                    return
                # Protection window elapsed (safety cap only) - fall through to normal
                # truncation below and stop tracking this response either way.
                intentional_barge_in_item_id = None
                intentional_barge_in_protection_until = None

            elapsed_ms = max(0, latest_media_timestamp - response_start_timestamp_twilio)
            await openai_ws.send(
                json.dumps(
                    {
                        "type": "conversation.item.truncate",
                        "item_id": last_assistant_item,
                        "content_index": 0,
                        "audio_end_ms": elapsed_ms,
                    }
                )
            )
            await websocket.send_json({"event": "clear", "streamSid": stream_sid})
            mark_queue.clear()
            last_assistant_item = None
            response_start_timestamp_twilio = None
            # The in-flight response was just truncated/interrupted - the next
            # response.created is for a genuinely new turn, not a duplicate.
            response_in_progress = False

        async def trigger_intentional_barge_in() -> None:
            nonlocal intentional_barge_in_used, intentional_barge_in_awaiting_item_id
            try:
                await asyncio.sleep(_INTENTIONAL_BARGE_IN_DELAY_SECONDS)
            except asyncio.CancelledError:
                return
            intentional_barge_in_used = True
            intentional_barge_in_awaiting_item_id = True
            if recorder:
                recorder.add(
                    "SYSTEM",
                    "Intentional barge-in triggered: requesting an out-of-turn patient "
                    "response while the office agent is still speaking.",
                    "intentional_barge_in.triggered",
                )
            await openai_ws.send(json.dumps(_intentional_barge_in_prompt_note()))
            await openai_ws.send(json.dumps({"type": "response.create"}))

        async def from_twilio() -> None:
            nonlocal stream_sid, call_sid, recorder, latest_media_timestamp
            nonlocal last_assistant_item, response_start_timestamp_twilio
            nonlocal patient_may_respond, known_name, known_phone, known_date_of_birth
            nonlocal response_cancelled_awaiting_gate, response_in_progress
            nonlocal gate_closed_response_pending
            nonlocal awaiting_duplicate_item_id, duplicate_response_item_ids
            nonlocal intentional_barge_in_enabled, intentional_barge_in_used
            nonlocal intentional_barge_in_task
            nonlocal intentional_barge_in_awaiting_item_id, intentional_barge_in_item_id
            nonlocal intentional_barge_in_protection_until

            while True:
                try:
                    raw = await websocket.receive_text()
                except WebSocketDisconnect as exc:
                    # Twilio can tear down the media-stream socket abruptly (no final
                    # "stop" control frame) instead of a clean close - most commonly
                    # once the underlying phone call itself has already ended (see
                    # CA2a3ac12bdb7576674f7725fccfc4292a, code 1005 "no status
                    # received"). This is an expected end-of-call condition, not an
                    # application failure: log it concisely (server log + transcript,
                    # for visibility) and return normally so the same cleanup path as
                    # a real "stop" event still runs below - only WebSocketDisconnect
                    # is caught here, so any other/unexpected exception still
                    # propagates and fails loudly as before.
                    logger.info(
                        "media-stream websocket for call_sid=%s disconnected without a "
                        "stop event (code=%s) - treating as end of call",
                        call_sid,
                        exc.code,
                    )
                    if recorder:
                        recorder.add(
                            "SYSTEM",
                            f"Twilio media-stream WebSocket disconnected without a stop "
                            f"event (code={exc.code}) - treating as end of call.",
                            "websocket.disconnect",
                        )
                    return
                event = json.loads(raw)
                event_type = event.get("event")

                if event_type == "start":
                    start = event["start"]
                    stream_sid = start["streamSid"]
                    call_sid = start.get("callSid", "unknown-call")
                    custom = start.get("customParameters", {})
                    scenario_id = custom.get("scenario_id", "01")
                    scenario = get_scenario(scenario_id)
                    call_dir = Path(settings.artifacts_dir) / "calls" / call_sid
                    recorder = TranscriptRecorder(call_dir)
                    (call_dir / "scenario.txt").write_text(
                        f"{scenario.id} - {scenario.title}\n{scenario.goal}\n", encoding="utf-8"
                    )

                    latest_media_timestamp = 0
                    last_assistant_item = None
                    response_start_timestamp_twilio = None
                    mark_queue.clear()
                    patient_may_respond = False
                    response_cancelled_awaiting_gate = False
                    response_in_progress = False
                    gate_closed_response_pending = False
                    awaiting_duplicate_item_id = False
                    duplicate_response_item_ids = set()
                    intentional_barge_in_enabled = scenario.intentional_barge_in
                    intentional_barge_in_used = False
                    if intentional_barge_in_task and not intentional_barge_in_task.done():
                        intentional_barge_in_task.cancel()
                    intentional_barge_in_task = None
                    intentional_barge_in_awaiting_item_id = False
                    intentional_barge_in_item_id = None
                    intentional_barge_in_protection_until = None
                    known_name = _extract_known_name(scenario.patient_profile)
                    known_phone = _extract_known_phone(scenario.patient_profile)
                    known_date_of_birth = _extract_known_date_of_birth(scenario.patient_profile)

                    await openai_ws.send(
                        json.dumps(
                            {
                                "type": "session.update",
                                "session": {
                                    "type": "realtime",
                                    "model": settings.realtime_model,
                                    "instructions": build_patient_instructions(scenario),
                                    "output_modalities": ["audio"],
                                    "audio": {
                                        "input": {
                                            "format": {"type": "audio/pcmu"},
                                            "transcription": {
                                                "model": "gpt-4o-mini-transcribe",
                                                "language": "en",
                                            },
                                            "turn_detection": {
                                                "type": "semantic_vad",
                                                "eagerness": "medium",
                                                "create_response": True,
                                                "interrupt_response": True,
                                            },
                                        },
                                        "output": {
                                            "format": {"type": "audio/pcmu"},
                                            "voice": settings.realtime_voice,
                                            "speed": 1.0,
                                        },
                                    },
                                    "max_output_tokens": 300,
                                    "tracing": {
                                        "workflow_name": "pgai-voice-challenge",
                                        "group_id": call_sid,
                                    },
                                },
                            }
                        )
                    )
                    session_configured.set()

                elif event_type == "media":
                    await session_configured.wait()
                    latest_media_timestamp = int(event["media"].get("timestamp", 0))
                    await openai_ws.send(
                        json.dumps(
                            {
                                "type": "input_audio_buffer.append",
                                "audio": event["media"]["payload"],
                            }
                        )
                    )

                elif event_type == "mark":
                    if mark_queue:
                        mark_queue.pop(0)

                elif event_type == "stop":
                    break

        async def from_openai() -> None:
            nonlocal recorder, last_assistant_item, response_start_timestamp_twilio
            nonlocal patient_may_respond, known_name, known_phone, known_date_of_birth
            nonlocal response_cancelled_awaiting_gate, response_in_progress
            nonlocal gate_closed_response_pending
            nonlocal awaiting_duplicate_item_id, duplicate_response_item_ids
            nonlocal intentional_barge_in_used, intentional_barge_in_task
            nonlocal intentional_barge_in_awaiting_item_id, intentional_barge_in_item_id
            nonlocal intentional_barge_in_protection_until

            async for raw in openai_ws:
                event: dict[str, Any] = json.loads(raw)
                event_type = event.get("type", "")

                if event_type == "response.output_audio.delta":
                    item_id = event.get("item_id")
                    if awaiting_duplicate_item_id and item_id and item_id != last_assistant_item:
                        # First delta revealing which item_id belongs to the duplicate
                        # response cancelled just above - remember it so every delta
                        # for it (some may already be in flight) gets dropped.
                        duplicate_response_item_ids.add(item_id)
                        awaiting_duplicate_item_id = False
                    if item_id in duplicate_response_item_ids:
                        pass
                    elif stream_sid and event.get("delta") and patient_may_respond:
                        await websocket.send_json(
                            {
                                "event": "media",
                                "streamSid": stream_sid,
                                "media": {"payload": event["delta"]},
                            }
                        )
                        if item_id and item_id != last_assistant_item:
                            response_start_timestamp_twilio = latest_media_timestamp
                            if intentional_barge_in_awaiting_item_id:
                                # First delta of the response we just explicitly
                                # requested for the intentional barge-in - now we know
                                # which item_id to protect from a same-turn re-trigger.
                                intentional_barge_in_item_id = item_id
                                intentional_barge_in_protection_until = (
                                    time.monotonic() + _INTENTIONAL_BARGE_IN_PROTECTION_SECONDS
                                )
                                intentional_barge_in_awaiting_item_id = False
                            last_assistant_item = item_id
                        await send_mark()

                elif event_type == "response.created":
                    # A response that starts before we've heard an interactive office
                    # turn is either a premature/proactive greeting triggered by server VAD
                    # on call-setup silence, or an auto-reply to a non-interactive IVR
                    # announcement (disclaimer, language-select prompt) - OR it can simply be
                    # server VAD firing on the *first genuinely interactive* turn's audio
                    # before that same turn's transcript has finished arriving (transcription
                    # is a separate, independently-timed pipeline that can lag slightly behind
                    # response generation). We can't yet distinguish those cases here, so we
                    # cancel it either way; if it turns out to be the latter, remember that we
                    # owe the model a fresh response once the gate opens (see the
                    # transcription-completed handler below), since nothing else will prompt
                    # one until the office happens to speak again.
                    #
                    # gate_closed_response_pending guards against sending a *second*,
                    # redundant response.cancel here: real call CA5b9198bd20253231a138933144e0d9a6
                    # showed two harmless-but-noisy "Cancellation failed: no active response
                    # found" errors during the opening IVR, one per announcement. These
                    # short, essentially content-free gate-closed "responses" can finish
                    # naturally very quickly, and if server VAD re-segments the same brief
                    # utterance into a second response.created before we've seen a
                    # response.done for the first, sending another cancel is at best
                    # redundant and at worst invalid (the server may have nothing left to
                    # cancel). Only cancel the first response.created of any such run; a
                    # completely separate, later gate-closed response.created (once
                    # response.done cleared this flag) still gets its own cancel as before.
                    if not patient_may_respond:
                        if not gate_closed_response_pending:
                            await openai_ws.send(json.dumps({"type": "response.cancel"}))
                            gate_closed_response_pending = True
                        response_cancelled_awaiting_gate = True
                    elif intentional_barge_in_awaiting_item_id:
                        # The deliberately-requested intentional-barge-in response (see
                        # trigger_intentional_barge_in()) - always a legitimate new turn
                        # by design, no matter how soon it follows the previous
                        # response.done, since the whole point is to interject *while*
                        # the office is still mid-turn. Never subject to the duplicate
                        # check below.
                        response_in_progress = True
                    elif response_in_progress:
                        # A second response.created fired while the previous response for
                        # this office turn was still in flight (no response.done, and no
                        # interruption/new inbound turn, seen in between) - a spurious
                        # duplicate, not a legitimate new turn. Matches real call
                        # CA70b1dc35db93858fc7b32845ad92d628, where the office's single
                        # utterance ("...accepted. One moment.") apparently got segmented by
                        # server VAD into two separate "turns," producing two overlapping
                        # patient-bot responses. Cancel the duplicate so only one is spoken.
                        await openai_ws.send(json.dumps({"type": "response.cancel"}))
                        awaiting_duplicate_item_id = True
                    else:
                        response_in_progress = True

                elif event_type == "response.done":
                    response_in_progress = False
                    gate_closed_response_pending = False
                    # If the response that just finished was the protected intentional
                    # interjection, it completed on its own - protection is no longer
                    # needed and normal office-interrupts-patient behavior resumes
                    # immediately for whatever comes next.
                    intentional_barge_in_item_id = None
                    intentional_barge_in_protection_until = None

                elif event_type == "input_audio_buffer.speech_started":
                    await handle_interruption()
                    # Arm the one-time intentional barge-in only once normal
                    # conversation is already underway (patient_may_respond only
                    # becomes True after the first *interactive* office turn's
                    # transcript has completed - see the gate above - so this can
                    # never fire on the IVR disclaimer or the initial greeting) and
                    # only if it hasn't already fired this call.
                    if (
                        intentional_barge_in_enabled
                        and not intentional_barge_in_used
                        and patient_may_respond
                        and (intentional_barge_in_task is None or intentional_barge_in_task.done())
                    ):
                        if recorder:
                            recorder.add(
                                "SYSTEM",
                                "Intentional barge-in armed for this office turn.",
                                event_type,
                            )
                        intentional_barge_in_task = asyncio.create_task(
                            trigger_intentional_barge_in()
                        )

                elif event_type == "input_audio_buffer.speech_stopped":
                    if intentional_barge_in_task and not intentional_barge_in_task.done():
                        # The office's turn ended before it was substantive enough to
                        # reach the delay threshold - skip it and wait for a later,
                        # longer turn instead of interrupting a short utterance.
                        intentional_barge_in_task.cancel()
                        intentional_barge_in_task = None
                        if recorder:
                            recorder.add(
                                "SYSTEM",
                                "Intentional barge-in disarmed: office turn ended before "
                                "the trigger threshold.",
                                event_type,
                            )

                elif event_type == "conversation.item.input_audio_transcription.completed":
                    transcript = event.get("transcript", "")
                    if recorder:
                        recorder.add("OFFICE_AGENT", transcript, event_type)
                    # Only classify while still waiting for the first interactive turn;
                    # once open, the gate stays open for the rest of the call. A blank
                    # transcript carries no evidence either way, so it never opens the gate.
                    if (
                        not patient_may_respond
                        and transcript.strip()
                        and not _is_ivr_announcement(transcript)
                    ):
                        patient_may_respond = True
                        if response_cancelled_awaiting_gate:
                            # This transcript proves the response we cancelled above was a
                            # genuine reply to an interactive turn, not a premature/IVR one -
                            # it just lost the race against this transcript. Ask for a fresh
                            # response now instead of leaving the patient bot silent until
                            # the office speaks again.
                            await openai_ws.send(json.dumps({"type": "response.create"}))
                            response_cancelled_awaiting_gate = False

                    # Deterministically catch the office agent misstating a critical
                    # value it just read back, and steer the next patient-bot turn to
                    # correct it (see "Critical-information verification" above).
                    if known_name and _name_readback_is_incorrect(transcript, known_name):
                        await openai_ws.send(
                            json.dumps(
                                _critical_value_correction_note(
                                    "name", known_name, spell_out_first_word=True
                                )
                            )
                        )
                    if known_phone and _phone_readback_is_incorrect(transcript, known_phone):
                        await openai_ws.send(
                            json.dumps(_critical_value_correction_note("phone number", known_phone))
                        )
                    if known_date_of_birth and _dob_readback_is_incorrect(
                        transcript, known_date_of_birth
                    ):
                        await openai_ws.send(
                            json.dumps(
                                _critical_value_correction_note(
                                    "date of birth", known_date_of_birth
                                )
                            )
                        )

                elif event_type == "response.output_audio_transcript.done":
                    if (
                        recorder
                        and patient_may_respond
                        and event.get("item_id") not in duplicate_response_item_ids
                    ):
                        recorder.add("PATIENT_BOT", event.get("transcript", ""), event_type)

                elif event_type == "error":
                    if recorder:
                        error = event.get("error", {})
                        recorder.add(
                            "SYSTEM",
                            f"OpenAI realtime error: {error.get('message', error)}",
                            event_type,
                        )

        twilio_task = asyncio.create_task(from_twilio())
        openai_task = asyncio.create_task(from_openai())
        done, pending = await asyncio.wait(
            {twilio_task, openai_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if intentional_barge_in_task and not intentional_barge_in_task.done():
            intentional_barge_in_task.cancel()
        for task in done:
            exc = task.exception()
            if exc:
                raise exc
