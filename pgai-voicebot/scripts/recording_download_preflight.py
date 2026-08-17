"""Standalone Twilio recording-download preflight check.

Downloads a single, already-existing recording by SID (no phone call is
placed) using the same httpx approach as app/recordings.py, with normal TLS
verification (no truststore, no verify=False, no CERT_NONE). This checks
whether the download path itself works cleanly outside of a
sandboxed/proxied environment. app/recordings.py itself is not modified.

Usage:
    python scripts/recording_download_preflight.py [RECORDING_SID]

Defaults to the recording from the first smoke-test call if no SID is given.
Loads TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN from .env via the app's own
Settings loader. Never prints the auth token.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx

from app.config import get_settings

DEFAULT_RECORDING_SID = "RE55cff23050e8c7c60bd487fa0f1bcd6b"
OUTPUT_PATH = Path("artifacts/preflight-recording.mp3")


async def preflight(recording_sid: str) -> bool:
    settings = get_settings()

    if not settings.twilio_account_sid or not settings.twilio_auth_token:
        print("FAIL: TWILIO_ACCOUNT_SID/TWILIO_AUTH_TOKEN not set in .env")
        return False

    media_url = (
        f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_account_sid}"
        f"/Recordings/{recording_sid}.mp3"
    )

    print(f"recording_sid: {recording_sid}")

    try:
        async with httpx.AsyncClient(
            auth=(settings.twilio_account_sid, settings.twilio_auth_token), timeout=60
        ) as client:
            response = await client.get(media_url)
            response.raise_for_status()

        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT_PATH.write_bytes(response.content)
        print(f"saved: {OUTPUT_PATH} ({len(response.content)} bytes)")
        print("PASS")
        return True
    except Exception as exc:  # noqa: BLE001 - report failure type/message, not secrets
        print(f"FAIL: {type(exc).__name__}: {exc}")
        return False


if __name__ == "__main__":
    sid = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_RECORDING_SID
    ok = asyncio.run(preflight(sid))
    sys.exit(0 if ok else 1)
