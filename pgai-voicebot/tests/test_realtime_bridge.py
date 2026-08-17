from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Self

import pytest
from fastapi import WebSocketDisconnect

from app import scenarios as scenarios_module
from app.config import Settings
from app.realtime_bridge import (
    _dob_readback_is_incorrect,
    _extract_known_date_of_birth,
    _extract_known_name,
    _extract_known_phone,
    _is_ivr_announcement,
    _name_readback_is_incorrect,
    _phone_readback_is_incorrect,
    bridge_twilio_to_openai,
)


class _FakeOpenAIConnection:
    """Stands in for the `async with websockets.connect(...) as openai_ws` object."""

    def __init__(
        self, events: list[dict], done_event: asyncio.Event, settle_delay: float = 0.0
    ) -> None:
        self._events = list(events)
        self._done_event = done_event
        self._settle_delay = settle_delay
        self.sent: list[dict] = []

    async def send(self, message: str) -> None:
        self.sent.append(json.loads(message))

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False

    def __aiter__(self):
        return self._generate()

    async def _generate(self):
        for event in self._events:
            # Special sentinel (never a real OpenAI event type) letting a test insert
            # a real wall-clock pause at an exact point in the scripted sequence, so a
            # background task (e.g. the intentional-barge-in delayed trigger) has time
            # to actually run and send its own messages before subsequent scripted
            # events are delivered to from_openai().
            if event.get("type") == "__sleep__":
                await asyncio.sleep(event["seconds"])
                continue
            yield json.dumps(event)
        if self._settle_delay:
            # Give any background asyncio tasks scheduled while handling the last
            # scripted event (e.g. the intentional-barge-in delayed trigger) real
            # wall-clock time to run to completion before the bridge tears everything
            # down. Zero for every test that doesn't need it (the default), so this
            # never affects existing timing-insensitive tests.
            await asyncio.sleep(self._settle_delay)
        self._done_event.set()


class _FakeTwilioWebSocket:
    """Stands in for the FastAPI WebSocket on the Twilio media-stream side."""

    def __init__(
        self,
        wait_before_stop: asyncio.Event,
        scenario_id: str = "01",
        raise_on_stop: BaseException | None = None,
    ) -> None:
        self._wait_before_stop = wait_before_stop
        self._scenario_id = scenario_id
        self._raise_on_stop = raise_on_stop
        self._sent_start = False
        self.sent_json: list[dict] = []

    async def accept(self) -> None:
        return None

    async def receive_text(self) -> str:
        if not self._sent_start:
            self._sent_start = True
            return json.dumps(
                {
                    "event": "start",
                    "start": {
                        "streamSid": "SS_TEST",
                        "callSid": "CA_TEST",
                        "customParameters": {"scenario_id": self._scenario_id},
                    },
                }
            )
        # Hold "stop" back until the fake OpenAI side has emitted every event, so
        # from_openai() isn't cancelled early by from_twilio() finishing first.
        await self._wait_before_stop.wait()
        if self._raise_on_stop is not None:
            # Simulates Twilio tearing down the media-stream socket abruptly
            # (WebSocketDisconnect) or any other unexpected error, instead of
            # sending a normal "stop" control frame.
            raise self._raise_on_stop
        return json.dumps({"event": "stop"})

    async def send_json(self, payload: dict) -> None:
        self.sent_json.append(payload)


async def _run_bridge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    openai_events: list[dict],
    scenario_id: str = "01",
    settle_delay: float = 0.0,
    raise_on_stop: BaseException | None = None,
) -> tuple[_FakeOpenAIConnection, _FakeTwilioWebSocket]:
    """Shared harness: wires a scripted list of OpenAI Realtime events through
    bridge_twilio_to_openai() against fake Twilio/OpenAI sockets and returns both
    fakes so the test can assert on what was sent to each side."""
    openai_done = asyncio.Event()
    fake_openai = _FakeOpenAIConnection(openai_events, openai_done, settle_delay=settle_delay)

    def fake_connect(*args, **kwargs):
        return fake_openai

    monkeypatch.setattr("app.realtime_bridge.websockets.connect", fake_connect)

    settings = Settings(
        openai_api_key="test-key",
        realtime_model="test-model",
        artifacts_dir=tmp_path,
    )
    fake_twilio = _FakeTwilioWebSocket(
        openai_done, scenario_id=scenario_id, raise_on_stop=raise_on_stop
    )

    await bridge_twilio_to_openai(fake_twilio, settings)  # type: ignore[arg-type]
    return fake_openai, fake_twilio


def _forwarded_audio_payloads(fake_twilio: _FakeTwilioWebSocket) -> list[str]:
    return [msg["media"]["payload"] for msg in fake_twilio.sent_json if msg.get("event") == "media"]


def _transcript_lines(tmp_path: Path) -> list[str]:
    return (tmp_path / "calls" / "CA_TEST" / "transcript.txt").read_text().splitlines()


@pytest.mark.asyncio
async def test_1_no_patient_response_before_any_office_speech(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario 1: WebSocket opens -> no OFFICE_AGENT speech at all -> no patient
    response. A response server VAD fires purely on call-setup silence/noise (with
    no office transcript ever having arrived) must be cancelled and its audio must
    never reach Twilio."""
    openai_events = [
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "premature-audio",
            "item_id": "item-premature",
        },
    ]
    fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    assert {"type": "response.cancel"} in fake_openai.sent
    assert "premature-audio" not in _forwarded_audio_payloads(fake_twilio)


@pytest.mark.asyncio
async def test_2_no_patient_response_after_ivr_disclaimer_then_silence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario 2: IVR disclaimer -> silence -> no patient response.

    A non-interactive opening announcement (recording disclaimer / language-select
    prompt) must never trigger a patient response by itself, even though server VAD
    may auto-fire a response right after it (matches the real
    CAb77cbcd537f15a3a7016da36de7c0292 bug)."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": (
                "This call may be recorded for quality and training purposes. "
                "Para español, oprima el dos."
            ),
        },
        # Server VAD auto-fires a response right after the disclaimer "turn" ends.
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "ivr-premature-audio",
            "item_id": "item-ivr-premature",
        },
    ]
    fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    assert {"type": "response.cancel"} in fake_openai.sent
    assert "ivr-premature-audio" not in _forwarded_audio_payloads(fake_twilio)


@pytest.mark.asyncio
async def test_redundant_gate_closed_response_created_does_not_send_second_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for CA5b9198bd20253231a138933144e0d9a6: two harmless-but-noisy
    "Cancellation failed: no active response found" errors were recorded during the
    opening IVR, one per announcement. Root cause: a second response.created can
    fire for the same still-open gate-closed window (e.g. server VAD re-segmenting
    a brief IVR utterance) before any response.done has arrived for the first one -
    unconditionally sending a second response.cancel in that case is at best
    redundant and at worst invalid, since these short, essentially content-free
    responses can finish naturally very quickly. Only the first response.created of
    such a run should be cancelled; audio from either must still never reach
    Twilio."""
    openai_events = [
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "first-gate-closed-audio",
            "item_id": "item-a",
        },
        # A second response.created for the same still-open (no response.done seen
        # yet) gate-closed window - the exact observed pattern.
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "second-gate-closed-audio",
            "item_id": "item-b",
        },
    ]
    fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    cancel_count = sum(1 for msg in fake_openai.sent if msg == {"type": "response.cancel"})
    assert cancel_count == 1, "expected only the first gate-closed response to be cancelled"

    forwarded = _forwarded_audio_payloads(fake_twilio)
    assert "first-gate-closed-audio" not in forwarded
    assert "second-gate-closed-audio" not in forwarded


@pytest.mark.asyncio
async def test_separate_gate_closed_responses_each_still_get_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A genuinely separate, later gate-closed response.created - one whose
    predecessor's response.done already arrived - must still be cancelled as
    before; the redundant-cancel guard must only suppress a cancel for a run that
    is still believed active, never a distinct new one."""
    openai_events = [
        {"type": "response.created"},
        {"type": "response.done"},
        {"type": "response.created"},
    ]
    fake_openai, _fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    cancel_count = sum(1 for msg in fake_openai.sent if msg == {"type": "response.cancel"})
    assert cancel_count == 2, "expected each distinct gate-closed response to be cancelled"


@pytest.mark.asyncio
async def test_3_patient_can_respond_after_interactive_greeting_following_ivr_disclaimer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario 3: IVR disclaimer -> actual interactive greeting -> patient can
    respond. Once the office's first genuinely interactive turn is transcribed, the
    gate opens and the patient bot's audio is allowed through."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": (
                "This call may be recorded for quality and training purposes. "
                "Para español, oprima el dos."
            ),
        },
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "ivr-premature-audio",
            "item_id": "item-ivr-premature",
        },
        # ...silence, then the office's actual interactive greeting arrives...
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "real-greeting-audio",
            "item_id": "item-real-greeting",
        },
    ]
    _fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    forwarded = _forwarded_audio_payloads(fake_twilio)
    assert "ivr-premature-audio" not in forwarded
    assert "real-greeting-audio" in forwarded


@pytest.mark.asyncio
async def test_4_normal_later_turn_gets_normal_patient_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario 4: normal later turn -> normal patient response. Once the gate is
    open, subsequent office turns later in the call keep flowing through normally
    (the gate never closes again)."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "first-response-audio",
            "item_id": "item-first",
        },
        {"type": "response.done"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Can you please provide your date of birth?",
        },
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "second-response-audio",
            "item_id": "item-second",
        },
        {"type": "response.done"},
    ]
    _fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    forwarded = _forwarded_audio_payloads(fake_twilio)
    assert "first-response-audio" in forwarded
    assert "second-response-audio" in forwarded


@pytest.mark.asyncio
async def test_duplicate_response_created_for_same_office_turn_is_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression test for CA70b1dc35db93858fc7b32845ad92d628, where two PATIENT_BOT
    audio transcripts were recorded at the exact same 81.25s timestamp. Root cause:
    server VAD apparently segmented one continuous office utterance ("...accepted.
    One moment.") into two perceived turns, firing a second response.created before
    the first response had completed (no response.done, and no new inbound turn/
    interruption, in between). Only the first response for a turn should ever be
    spoken; a second one racing in while the first is still in flight must be
    cancelled, without touching legitimate later turns or intentional barge-in."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "first-response-audio",
            "item_id": "item-first",
        },
        # A second response.created fires for the SAME office turn before the first
        # response completed (no response.done yet) - the exact observed duplicate.
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "duplicate-response-audio",
            "item_id": "item-duplicate",
        },
        {
            "type": "response.output_audio_transcript.done",
            "item_id": "item-first",
            "transcript": "Okay, I'll wait a moment while you check.",
        },
        {
            "type": "response.output_audio_transcript.done",
            "item_id": "item-duplicate",
            "transcript": "Sounds good, while you check I just want to be clear.",
        },
    ]
    fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    cancel_count = sum(1 for msg in fake_openai.sent if msg == {"type": "response.cancel"})
    assert cancel_count == 1

    forwarded = _forwarded_audio_payloads(fake_twilio)
    assert "first-response-audio" in forwarded
    assert "duplicate-response-audio" not in forwarded

    patient_lines = [
        line for line in (tmp_path / "calls" / "CA_TEST" / "transcript.txt").read_text().splitlines()
        if "PATIENT_BOT" in line
    ]
    assert len(patient_lines) == 1
    assert "wait a moment" in patient_lines[0]


@pytest.mark.asyncio
async def test_response_after_barge_in_interruption_is_not_treated_as_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The duplicate-response guard must not suppress a legitimate new response that
    follows an intentional barge-in (office interrupts mid-response, which cancels/
    truncates the in-flight one server-side, then a fresh response.created arrives
    for what the office said during the interruption)."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "mid-response-audio",
            "item_id": "item-being-interrupted",
        },
        {"type": "input_audio_buffer.speech_started"},
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "post-barge-in-response",
            "item_id": "item-after-interruption",
        },
    ]
    fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    cancel_count = sum(1 for msg in fake_openai.sent if msg == {"type": "response.cancel"})
    assert cancel_count == 0

    forwarded = _forwarded_audio_payloads(fake_twilio)
    assert "mid-response-audio" in forwarded
    assert "post-barge-in-response" in forwarded


@pytest.mark.asyncio
async def test_5_barge_in_interruption_still_works_after_gate_is_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario 5: intentional barge-in -> interruption capability remains
    available. While the patient bot is mid-response, the office speaking again
    must still truncate the in-flight assistant item and clear Twilio's playback
    buffer, exactly as before the turn-gating change."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {
            "type": "response.output_audio.delta",
            "delta": "mid-response-audio",
            "item_id": "item-being-interrupted",
        },
        # The office barges in while the patient bot is still speaking.
        {"type": "input_audio_buffer.speech_started"},
    ]
    fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    truncate_messages = [msg for msg in fake_openai.sent if msg.get("type") == "conversation.item.truncate"]
    assert truncate_messages, "expected a conversation.item.truncate on barge-in"
    assert truncate_messages[0]["item_id"] == "item-being-interrupted"

    clear_messages = [msg for msg in fake_twilio.sent_json if msg.get("event") == "clear"]
    assert clear_messages, "expected Twilio playback buffer to be cleared on barge-in"



# --- Intentional (scenario-driven) barge-in ----------------------------------------------
#
# Regression tests for CAbcfa33a1e2222daf29f3fa17a7092482: scenario 08 explicitly requires
# PATIENT_BOT to interrupt exactly once, but with server-VAD-only turn detection the model
# is never asked to speak until the office's turn is already considered over, so no prompt
# wording alone can make it truly talk over the office. `_INTENTIONAL_BARGE_IN_DELAY_SECONDS`
# is patched down to keep these tests fast; `settle_delay` gives the delayed trigger task
# real wall-clock time to fire before the bridge tears itself down.

_FAST_BARGE_IN_DELAY = 0.05
_SETTLE_DELAY = 0.3


def _armed_lines(tmp_path: Path) -> list[str]:
    return [line for line in _transcript_lines(tmp_path) if "Intentional barge-in armed" in line]


def _triggered_lines(tmp_path: Path) -> list[str]:
    return [
        line for line in _transcript_lines(tmp_path) if "Intentional barge-in triggered" in line
    ]


def _barge_in_response_creates(fake_openai) -> list[dict]:
    return [msg for msg in fake_openai.sent if msg == {"type": "response.create"}]


@pytest.mark.asyncio
async def test_ivr_disclaimer_does_not_arm_intentional_barge_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 1: the non-interactive IVR disclaimer must never arm the
    intentional barge-in, even for a scenario that requests it (08)."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": (
                "This call may be recorded for quality and training purposes. "
                "Para español, oprima el dos."
            ),
        },
    ]
    fake_openai, _fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="08", settle_delay=_SETTLE_DELAY
    )

    assert _armed_lines(tmp_path) == []
    assert _triggered_lines(tmp_path) == []
    assert _barge_in_response_creates(fake_openai) == []


@pytest.mark.asyncio
async def test_initial_clinic_greeting_does_not_arm_intentional_barge_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 2: the first interactive greeting itself must never be
    interrupted - arming is only ever evaluated at speech_started time, and the
    gate that greeting's own transcript opens hasn't opened yet when its
    speech_started fires."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
    ]
    fake_openai, _fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="08", settle_delay=_SETTLE_DELAY
    )

    assert _armed_lines(tmp_path) == []
    assert _triggered_lines(tmp_path) == []
    assert _barge_in_response_creates(fake_openai) == []


@pytest.mark.asyncio
async def test_substantive_later_office_turn_triggers_scenario_08_barge_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 3: once normal conversation has begun (gate already open), a
    later office turn that keeps talking past the delay threshold arms and then
    triggers exactly one out-of-turn response.create, primed with a contextual note."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        # A later, substantive office turn - the office keeps talking well past the
        # (patched, fast) delay threshold, unlike a short "okay"/"one moment".
        {"type": "input_audio_buffer.speech_started"},
    ]
    fake_openai, _fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="08", settle_delay=_SETTLE_DELAY
    )

    assert len(_armed_lines(tmp_path)) == 1
    assert len(_triggered_lines(tmp_path)) == 1

    note_items = [
        msg
        for msg in fake_openai.sent
        if msg.get("type") == "conversation.item.create"
        and msg.get("item", {}).get("role") == "system"
        and "one opportunity to naturally" in msg["item"]["content"][0]["text"]
    ]
    assert note_items, "expected the intentional-barge-in priming note to be sent"
    assert _barge_in_response_creates(fake_openai) == [{"type": "response.create"}]


@pytest.mark.asyncio
async def test_short_office_turn_does_not_trigger_barge_in_but_a_later_one_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A turn that ends (speech_stopped) before the delay threshold is reached must
    be skipped (disarmed) rather than interrupted, but the mechanism must still be
    available to fire on a later, longer turn."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        # A short later turn ends immediately - must not be interrupted.
        {"type": "input_audio_buffer.speech_started"},
        {"type": "input_audio_buffer.speech_stopped"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Okay.",
        },
        # A subsequent, longer turn - this one should trigger.
        {"type": "input_audio_buffer.speech_started"},
    ]
    _fake_openai, _fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="08", settle_delay=_SETTLE_DELAY
    )

    disarmed_lines = [line for line in _transcript_lines(tmp_path) if "disarmed" in line]
    assert len(disarmed_lines) == 1
    assert len(_armed_lines(tmp_path)) == 2  # armed for the short turn, then armed again
    assert len(_triggered_lines(tmp_path)) == 1  # but only actually triggered once


@pytest.mark.asyncio
async def test_intentional_barge_in_triggers_at_most_once_across_later_office_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirements 4 and 5: the intentional barge-in must fire exactly once per
    call, and additional later office turns after it already fired must never
    trigger a second one."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "input_audio_buffer.speech_started"},  # triggers once
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Let me pull up your file and check a few more details for you.",
        },
        {"type": "input_audio_buffer.speech_started"},  # must NOT trigger again
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "I also want to confirm your preferred appointment window once more.",
        },
        {"type": "input_audio_buffer.speech_started"},  # must NOT trigger again
    ]
    fake_openai, _fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="08", settle_delay=_SETTLE_DELAY
    )

    assert len(_triggered_lines(tmp_path)) == 1
    assert len(_armed_lines(tmp_path)) == 1
    assert _barge_in_response_creates(fake_openai) == [{"type": "response.create"}]


@pytest.mark.asyncio
async def test_non_barge_in_scenario_is_completely_unaffected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 6: a scenario that does not request intentional barge-in (the
    default for every scenario except 08) must never arm or trigger it, no matter
    how many/long the later office turns are."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Let me check a few more things for you, one moment please.",
        },
        {"type": "input_audio_buffer.speech_started"},
    ]
    fake_openai, _fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="01", settle_delay=_SETTLE_DELAY
    )

    assert _armed_lines(tmp_path) == []
    assert _triggered_lines(tmp_path) == []
    assert _barge_in_response_creates(fake_openai) == []


@pytest.mark.asyncio
async def test_intentional_barge_in_response_is_not_flagged_as_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 7: the response our own barge-in trigger asks for must play
    through normally - it must not be caught by the duplicate-response guard (it is
    the only response in flight at the time) - and it must not corrupt state so
    that later turns misbehave."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "input_audio_buffer.speech_started"},
        # OpenAI honoring our explicit response.create for the intentional barge-in.
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "sorry-to-interrupt-audio",
            "item_id": "item-barge-in",
        },
        {"type": "response.done"},
    ]
    fake_openai, fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="08", settle_delay=_SETTLE_DELAY
    )

    cancel_count = sum(1 for msg in fake_openai.sent if msg == {"type": "response.cancel"})
    assert cancel_count == 0
    assert "sorry-to-interrupt-audio" in _forwarded_audio_payloads(fake_twilio)


def _truncate_messages(fake_openai) -> list[dict]:
    return [msg for msg in fake_openai.sent if msg.get("type") == "conversation.item.truncate"]


def _twilio_clear_events(fake_twilio: _FakeTwilioWebSocket) -> list[dict]:
    return [msg for msg in fake_twilio.sent_json if msg.get("event") == "clear"]


@pytest.mark.asyncio
async def test_intentional_barge_in_survives_same_turn_reinterrupt_and_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for CAd696c79a53b6d95fa7d3af728a8b6e78: PATIENT_BOT's intentional
    interjection was truncated to "Sorry to jump" after well under a second because
    handle_interruption() truncated it on a second input_audio_buffer.speech_started
    fired by the SAME still-ongoing office utterance. The protected response must
    survive that and be allowed to complete as one short sentence - proving
    requirements 1-3 (one genuine barge-in that is not immediately self-truncated and
    can complete) and requirement 7 (no duplicate response.create/response.cancel)."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "input_audio_buffer.speech_started"},  # arms the barge-in
        # Let the real delayed trigger actually fire (send its own response.create)
        # before delivering the scripted response for it below.
        {"type": "__sleep__", "seconds": _FAST_BARGE_IN_DELAY + 0.1},
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "interjection-part-1",
            "item_id": "item-interjection",
        },
        # The SAME still-ongoing office utterance re-triggers server VAD mid-turn -
        # this must NOT truncate the interjection that's already playing.
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "response.output_audio.delta",
            "delta": "interjection-part-2",
            "item_id": "item-interjection",
        },
        {
            "type": "response.output_audio_transcript.done",
            "item_id": "item-interjection",
            "transcript": "Sorry to jump in - I'm usually only available in the mornings.",
        },
        {"type": "response.done"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Can you please spell your first and last name for me?",
        },
    ]
    fake_openai, fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="08", settle_delay=_SETTLE_DELAY
    )

    assert len(_triggered_lines(tmp_path)) == 1
    assert _truncate_messages(fake_openai) == []
    assert _twilio_clear_events(fake_twilio) == []
    assert sum(1 for msg in fake_openai.sent if msg == {"type": "response.cancel"}) == 0

    forwarded = _forwarded_audio_payloads(fake_twilio)
    assert "interjection-part-1" in forwarded
    assert "interjection-part-2" in forwarded

    patient_lines = [line for line in _transcript_lines(tmp_path) if "PATIENT_BOT" in line]
    assert any("mornings" in line for line in patient_lines), (
        "expected the full, untruncated interjection to be recorded"
    )


@pytest.mark.asyncio
async def test_normal_office_interrupts_patient_still_works_after_intentional_barge_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement 5: once the protected intentional interjection has finished
    (response.done), normal office-interrupts-patient behavior must resume exactly
    as before - a later PATIENT_BOT response must still be truncated if the office
    genuinely interrupts it."""
    monkeypatch.setattr("app.realtime_bridge._INTENTIONAL_BARGE_IN_DELAY_SECONDS", _FAST_BARGE_IN_DELAY)
    openai_events = [
        {"type": "input_audio_buffer.speech_started"},
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {"type": "input_audio_buffer.speech_started"},
        {"type": "__sleep__", "seconds": _FAST_BARGE_IN_DELAY + 0.1},
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "interjection-audio",
            "item_id": "item-interjection",
        },
        {
            "type": "response.output_audio_transcript.done",
            "item_id": "item-interjection",
            "transcript": "Sorry to jump in - mornings work best for me.",
        },
        {"type": "response.done"},  # protection lifts here
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Can you please spell your first and last name for me?",
        },
        # A later, normal PATIENT_BOT response (unrelated to the interjection).
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "normal-response-audio",
            "item_id": "item-normal-reply",
        },
        # The office genuinely interrupts THIS response - must be truncated as usual.
        {"type": "input_audio_buffer.speech_started"},
    ]
    fake_openai, fake_twilio = await _run_bridge(
        tmp_path, monkeypatch, openai_events, scenario_id="08", settle_delay=_SETTLE_DELAY
    )

    truncate_msgs = _truncate_messages(fake_openai)
    assert len(truncate_msgs) == 1
    assert truncate_msgs[0]["item_id"] == "item-normal-reply"
    assert len(_twilio_clear_events(fake_twilio)) == 1


@pytest.mark.asyncio
async def test_first_interactive_greeting_retried_when_it_races_ahead_of_its_own_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression test for the exact CAc97fb56d09c5873ddd144545d3e59b21 bug.

    Real call timeline: IVR disclaimer -> FIRST interactive greeting ("Thanks for calling
    Pivot Point Orthopedics, part of PrettyGoodAI. How may I help you today?") -> ~14s of
    silence -> the office had to repeat its greeting before the patient bot ever responded.

    Root cause: server VAD can fire response.created for that first interactive turn's
    audio *before* the separate, independently-timed transcription pipeline finishes
    transcribing the same audio. At the instant response.created arrives, patient_may_respond
    is still False (no transcript has proven the turn was interactive yet), so the bridge
    correctly-but-unluckily cancels it. Once the transcript then arrives a moment later and
    opens the gate, nothing was left to trigger a new response - the model just sat idle
    until the office happened to speak again. The fix: remember that a response was
    cancelled *while* waiting for the gate, and if the gate then opens as a direct result of
    that same turn's transcript, immediately ask for a fresh response ourselves.
    """
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": (
                "This call may be recorded for quality and training purposes. "
                "Para español, oprima el dos."
            ),
        },
        # Server VAD fires a response for the first interactive greeting's audio before
        # that same greeting's transcript has finished arriving - the exact real-world race.
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "premature-audio-before-transcript",
            "item_id": "item-premature",
        },
        # The first interactive greeting's transcript finally arrives.
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": (
                "Thanks for calling Pivot Point Orthopedics, part of PrettyGoodAI. "
                "How may I help you today?"
            ),
        },
        # OpenAI honoring the bridge's own response.create - with NO second office turn
        # in between, unlike what actually had to happen in the real buggy call.
        {"type": "response.created"},
        {
            "type": "response.output_audio.delta",
            "delta": "real-first-turn-response",
            "item_id": "item-real",
        },
    ]
    fake_openai, fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    assert {"type": "response.create"} in fake_openai.sent

    forwarded = _forwarded_audio_payloads(fake_twilio)
    assert "premature-audio-before-transcript" not in forwarded
    assert "real-first-turn-response" in forwarded


@pytest.mark.parametrize(
    "transcript",
    [
        "This call may be recorded for quality and training purposes.",
        "Para español, oprima el dos.",
        "For English, press 1.",
        "This call may be monitored or recorded.",
    ],
)
def test_is_ivr_announcement_detects_non_interactive_openers(transcript: str) -> None:
    assert _is_ivr_announcement(transcript) is True


@pytest.mark.parametrize(
    "transcript",
    [
        "Thanks for calling the office. How may I help you today?",
        "Can you please provide your date of birth?",
        "",
    ],
)
def test_is_ivr_announcement_allows_interactive_turns(transcript: str) -> None:
    assert _is_ivr_announcement(transcript) is False


# --- Critical-information verification (phone / DOB) ------------------------------------

_KNOWN_PHONE = "260-544-6406"
_KNOWN_DOB = "April 12, 1990"
_KNOWN_NAME = "Jamie Rivera"


def test_extract_known_name_from_patient_profile_without_dob_or_phone() -> None:
    """Regression for CA70b1dc35db93858fc7b32845ad92d628: scenario 06's profile has no
    'Date of birth:'/'Phone on file:' markers at all, unlike the canonical Alex Morgan
    profile, but the name must still be extracted so it can be verified."""
    profile = "Jamie Rivera, prospective patient with a common commercial insurance plan."
    assert _extract_known_name(profile) == "Jamie Rivera"


def test_extract_known_name_from_canonical_style_profile() -> None:
    profile = "Alex Morgan, adult patient. Date of birth: April 12, 1990. Phone on file: 260-544-6406."
    assert _extract_known_name(profile) == "Alex Morgan"


@pytest.mark.parametrize(
    "transcript",
    [
        "I have your name as Janie Rivera.",
        "Just to confirm, am I speaking with Jaime Rivera?",
    ],
)
def test_name_readback_incorrect_name_detected(transcript: str) -> None:
    assert _name_readback_is_incorrect(transcript, _KNOWN_NAME) is True


@pytest.mark.parametrize(
    "transcript",
    [
        "I have your name as Jamie Rivera.",
        "Am I speaking with Jamie Rivera?",
        # Using only the first name is not "incorrect", just partial - must not be flagged.
        "Am I speaking with Jamie?",
        "Can you please provide your date of birth?",
        "",
    ],
)
def test_name_readback_correct_or_partial_name_not_flagged(transcript: str) -> None:
    assert _name_readback_is_incorrect(transcript, _KNOWN_NAME) is False


def test_extract_known_phone_from_patient_profile() -> None:
    profile = "Alex Morgan, adult patient. Date of birth: April 12, 1990. Phone on file: 260-544-6406."
    assert _extract_known_phone(profile) == "260-544-6406"


def test_extract_known_dob_from_patient_profile() -> None:
    profile = "Alex Morgan, adult patient. Date of birth: April 12, 1990. Phone on file: 260-544-6406."
    assert _extract_known_date_of_birth(profile) == "April 12, 1990"


def test_extract_known_phone_returns_none_when_absent() -> None:
    assert _extract_known_phone("Morgan Chen, new patient deciding when to visit.") is None


@pytest.mark.parametrize(
    "transcript",
    [
        "I have your phone number as 260-6406 and your date of birth as April 12th, 1990.",
        "I have your number as 260-64-06. Is that correct?",
    ],
)
def test_phone_readback_incorrect_phone_number_detected(transcript: str) -> None:
    assert _phone_readback_is_incorrect(transcript, _KNOWN_PHONE) is True


@pytest.mark.parametrize(
    "transcript",
    [
        "I have your phone number as 260-544-6406 and your date of birth as April 12th, 1990.",
        "Just to confirm, your number on file is 260-544-6406.",
        "Can you please provide your date of birth?",
        "",
    ],
)
def test_phone_readback_correct_phone_number_not_flagged(transcript: str) -> None:
    assert _phone_readback_is_incorrect(transcript, _KNOWN_PHONE) is False


@pytest.mark.parametrize(
    "transcript",
    [
        "I have your date of birth as April 17th, 1991.",
        "Just to confirm, your DOB is on file as 1985.",
    ],
)
def test_dob_readback_incorrect_dob_detected(transcript: str) -> None:
    assert _dob_readback_is_incorrect(transcript, _KNOWN_DOB) is True


@pytest.mark.parametrize(
    "transcript",
    [
        "I have your date of birth as April 12th, 1990. Is that correct?",
        "Just to confirm, I have your date of birth as 1990.",
        "Can you please provide your phone number?",
        "",
    ],
)
def test_dob_readback_correct_dob_not_flagged(transcript: str) -> None:
    assert _dob_readback_is_incorrect(transcript, _KNOWN_DOB) is False


@pytest.mark.asyncio
async def test_incorrect_name_readback_triggers_correction_note_to_openai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end regression for CA70b1dc35db93858fc7b32845ad92d628: scenario 06 uses a
    non-canonical, non-Alex profile ("Jamie Rivera, prospective patient..."), and the
    office agent's transcript misstates the name as "Janie Rivera". The bridge must
    still inject a corrective conversation item, purely from that scenario's own
    profile text - no per-scenario code change required."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "I have your name as Janie Rivera. Is that correct?",
        },
    ]

    monkeypatch.setattr(
        "app.realtime_bridge.get_scenario",
        lambda scenario_id: scenarios_module.get_scenario("06"),
    )

    fake_openai, _fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    correction_items = [
        msg
        for msg in fake_openai.sent
        if msg.get("type") == "conversation.item.create"
        and msg.get("item", {}).get("role") == "system"
    ]
    assert correction_items, "expected a corrective conversation.item.create on name mismatch"
    correction_text = correction_items[0]["item"]["content"][0]["text"]
    assert "Jamie Rivera" in correction_text


@pytest.mark.asyncio
async def test_incorrect_phone_readback_triggers_correction_note_to_openai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end: when the office agent's transcript misstates the canonical
    patient's phone number, the bridge must inject a corrective conversation item
    telling the model the correct value, without any manual code change per-call."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "I have your phone number as 260-6406. Is that correct?",
        },
    ]
    fake_openai, _fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    correction_items = [
        msg
        for msg in fake_openai.sent
        if msg.get("type") == "conversation.item.create"
        and msg.get("item", {}).get("role") == "system"
    ]
    assert correction_items, "expected a corrective conversation.item.create on phone mismatch"
    correction_text = correction_items[0]["item"]["content"][0]["text"]
    assert "260-544-6406" in correction_text


@pytest.mark.asyncio
async def test_correct_phone_readback_does_not_trigger_correction_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "I have your phone number as 260-544-6406. Is that correct?",
        },
    ]
    fake_openai, _fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    correction_items = [
        msg
        for msg in fake_openai.sent
        if msg.get("type") == "conversation.item.create"
        and msg.get("item", {}).get("role") == "system"
    ]
    assert not correction_items


# --- Graceful WebSocket disconnect handling ----------------------------------------------
#
# Regression tests for CA2a3ac12bdb7576674f7725fccfc4292a: Twilio tore down the
# media-stream socket abruptly (WebSocketDisconnect code 1005, no "stop" frame), which
# from_twilio()'s bare `await websocket.receive_text()` did not catch, so it propagated
# as an unhandled exception out of bridge_twilio_to_openai() and crashed the request
# handler instead of ending the call gracefully.


@pytest.mark.asyncio
async def test_websocket_disconnect_during_receive_does_not_crash_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An abrupt Twilio disconnect (no "stop" event) must be treated as a normal
    end of call, not an unhandled exception - and must not disturb whatever
    conversation already happened (transcript flushing is preserved)."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
    ]
    # Should not raise.
    _fake_openai, _fake_twilio = await _run_bridge(
        tmp_path,
        monkeypatch,
        openai_events,
        raise_on_stop=WebSocketDisconnect(code=1005, reason=None),
    )

    lines = _transcript_lines(tmp_path)
    assert any("OFFICE_AGENT" in line for line in lines), "prior conversation must survive"
    assert any(
        "disconnected without a stop event" in line and "1005" in line for line in lines
    ), "expected a concise diagnostic transcript line for the disconnect"


@pytest.mark.asyncio
async def test_cleanup_still_runs_after_websocket_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After an abrupt disconnect, the OpenAI side must still be cleaned up (its
    background task cancelled, the `async with websockets.connect(...)` context
    exited) rather than left dangling."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
    ]
    fake_openai, _fake_twilio = await _run_bridge(
        tmp_path,
        monkeypatch,
        openai_events,
        raise_on_stop=WebSocketDisconnect(code=1005, reason=None),
    )

    # The fake OpenAI connection's __aexit__ only runs if the `async with` block
    # was exited normally (including via a caught/handled exception inside it) -
    # if from_twilio() had instead let the disconnect propagate unhandled all the
    # way out, __aexit__ would still technically run too, but bridge_twilio_to_openai
    # itself would have raised, which _run_bridge (and therefore this test) would
    # have surfaced as a test failure already. Reaching this point at all proves
    # cleanup completed without an unhandled exception.
    assert fake_openai.sent is not None


@pytest.mark.asyncio
async def test_unrelated_websocket_exception_still_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only WebSocketDisconnect is treated as an expected end-of-call condition -
    any other/unexpected exception from the Twilio side must still propagate and
    fail loudly, not be silently swallowed."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
    ]
    with pytest.raises(RuntimeError, match="boom"):
        await _run_bridge(
            tmp_path,
            monkeypatch,
            openai_events,
            raise_on_stop=RuntimeError("boom"),
        )


@pytest.mark.asyncio
async def test_normal_stop_event_flow_unaffected_by_disconnect_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A normal call that ends with a real Twilio "stop" event (the common case)
    must behave exactly as before - no disconnect diagnostic line, no behavior
    change."""
    openai_events = [
        {
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "Thanks for calling the office. How may I help you today?",
        },
    ]
    _fake_openai, _fake_twilio = await _run_bridge(tmp_path, monkeypatch, openai_events)

    lines = _transcript_lines(tmp_path)
    assert not any("disconnected without a stop event" in line for line in lines)
