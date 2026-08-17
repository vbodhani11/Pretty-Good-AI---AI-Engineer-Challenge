from __future__ import annotations

import json
from pathlib import Path

import httpx

from app.config import Settings


async def save_recording(
    settings: Settings,
    call_sid: str,
    recording_sid: str,
    recording_url: str,
    duration: str | None,
    channels: str | None,
) -> Path:
    call_dir = Path(settings.artifacts_dir) / "calls" / call_sid
    call_dir.mkdir(parents=True, exist_ok=True)

    # Twilio Recording media URLs accept an extension; MP3 is required/accepted by the challenge.
    media_url = recording_url if recording_url.endswith(".mp3") else f"{recording_url}.mp3"
    async with httpx.AsyncClient(
        auth=(settings.twilio_account_sid, settings.twilio_auth_token), timeout=60
    ) as client:
        response = await client.get(media_url)
        response.raise_for_status()

    output = call_dir / "recording.mp3"
    output.write_bytes(response.content)
    metadata = {
        "call_sid": call_sid,
        "recording_sid": recording_sid,
        "duration_seconds": duration,
        "channels": channels,
        "source_url": recording_url,
    }
    (call_dir / "recording.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return output
