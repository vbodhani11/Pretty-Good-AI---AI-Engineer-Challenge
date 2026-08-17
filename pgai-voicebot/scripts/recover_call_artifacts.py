"""Recover missing local artifacts (final call status + recording) for a call that
already completed on Twilio's side, using the existing Call SID only - this never
places a phone call.

Context: CA2a3ac12bdb7576674f7725fccfc4292a's media-stream WebSocket disconnected
abruptly (no "stop" frame), so our own `/call-status` and `/recording-status`
webhook-driven artifacts never got written locally even though the call itself
completed and Twilio still holds an authoritative record (call status + recording).
This script queries Twilio's REST API directly (read-only calls().fetch() and
recordings.list()) to recover that record purely by SID, and reuses
app.recordings.save_recording() - the same download path already used by the
/recording-status webhook - so no new download logic is introduced.

Usage:
    python scripts/recover_call_artifacts.py CA2a3ac12bdb7576674f7725fccfc4292a

Loads TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN from .env via the app's own Settings
loader. Never prints the auth token. Never overwrites transcript.txt/transcript.json.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from twilio.rest import Client

from app.config import get_settings
from app.recordings import save_recording


async def recover(call_sid: str) -> bool:
    settings = get_settings()
    if not settings.twilio_account_sid or not settings.twilio_auth_token:
        print("FAIL: TWILIO_ACCOUNT_SID/TWILIO_AUTH_TOKEN not set in .env")
        return False

    client = Client(settings.twilio_account_sid, settings.twilio_auth_token)

    print(f"call_sid: {call_sid}")
    try:
        call = client.calls(call_sid).fetch()
    except Exception as exc:  # noqa: BLE001 - report failure type/message, not secrets
        print(f"FAIL: could not fetch call: {type(exc).__name__}: {exc}")
        return False

    print(f"twilio call status: {call.status}")
    print(f"twilio call duration (s): {call.duration}")

    call_dir = Path(settings.artifacts_dir) / "calls" / call_sid
    call_dir.mkdir(parents=True, exist_ok=True)

    # Backfill call-status.jsonl with a clearly-labeled recovered entry (never
    # overwrites/removes existing lines, and never touches transcript files).
    status_path = call_dir / "call-status.jsonl"
    recovered_status_entry = {
        "recovered_via": "rest_api_backfill",
        "recovered_at": datetime.now(UTC).isoformat(),
        "CallSid": call.sid,
        "CallStatus": call.status,
        "CallDuration": str(call.duration) if call.duration is not None else None,
    }
    with status_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(recovered_status_entry) + "\n")
    print(f"appended recovered status entry to {status_path}")

    if call.status != "completed":
        print(f"NOTE: Twilio reports status='{call.status}', not 'completed' - stopping here.")
        return True

    try:
        recordings = client.recordings.list(call_sid=call_sid)
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: could not list recordings: {type(exc).__name__}: {exc}")
        return False

    if not recordings:
        print("NOTE: Twilio reports the call completed, but no recording was found for it.")
        return True

    recording = recordings[0]
    print(f"recording_sid: {recording.sid}")
    print(f"recording status: {recording.status}")
    print(f"recording duration (s): {recording.duration}")
    print(f"recording channels: {recording.channels}")

    if recording.status != "completed":
        print(f"NOTE: recording status is '{recording.status}', not 'completed' - not downloading.")
        return True

    recording_url = f"https://api.twilio.com{recording.uri.removesuffix('.json')}"
    output_path = await save_recording(
        settings,
        call_sid=call_sid,
        recording_sid=recording.sid,
        recording_url=recording_url,
        duration=str(recording.duration) if recording.duration is not None else None,
        channels=str(recording.channels) if recording.channels is not None else None,
    )
    print(f"saved: {output_path}")
    print("PASS")
    return True


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python scripts/recover_call_artifacts.py <CallSid>")
        sys.exit(2)
    ok = asyncio.run(recover(sys.argv[1]))
    sys.exit(0 if ok else 1)
