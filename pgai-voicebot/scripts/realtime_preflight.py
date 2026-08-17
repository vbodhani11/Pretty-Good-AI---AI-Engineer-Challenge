"""Standalone OpenAI Realtime connectivity preflight check.

Mirrors the exact endpoint, headers, model, and websockets-library call used
in app/realtime_bridge.py, without sending audio or triggering a response.
Opens the connection, waits for the first server event, then closes.

Uses `truststore` to build the TLS SSLContext from the OS-native certificate
store (Keychain on macOS) instead of Python's bundled `certifi` CA bundle.
This matters on machines where a local TLS-inspecting tool (e.g. a corporate
VPN/security client) injects its own root CA into the system trust store:
certifi doesn't know about that CA, so verification fails there even though
the OS itself trusts the connection. Certificate verification itself is never
disabled or weakened; we only change which trust store is consulted.

Usage:
    python scripts/realtime_preflight.py

Loads OPENAI_API_KEY / REALTIME_MODEL from .env via the app's own Settings
loader. Never prints the API key.
"""

from __future__ import annotations

import asyncio
import json
import sys

import websockets

from app.config import get_settings
from app.tls import build_trusted_ssl_context

OPENAI_REALTIME_URL = "wss://api.openai.com/v1/realtime"
TIMEOUT_SECONDS = 15


async def preflight() -> bool:
    settings = get_settings()

    if not settings.openai_api_key:
        print("FAIL: OPENAI_API_KEY is not set in .env")
        return False

    openai_url = f"{OPENAI_REALTIME_URL}?model={settings.realtime_model}"
    openai_headers = {"Authorization": f"Bearer {settings.openai_api_key}"}

    print(f"model: {settings.realtime_model}")

    try:
        async with websockets.connect(
            openai_url,
            additional_headers=openai_headers,
            max_size=None,
            ssl=build_trusted_ssl_context(),
        ) as openai_ws:
            raw = await asyncio.wait_for(openai_ws.recv(), timeout=TIMEOUT_SECONDS)
            event = json.loads(raw)
            event_type = event.get("type", "<unknown>")
            print(f"first_server_event: {event_type}")
            print("PASS")
            return True
    except TimeoutError:
        print(f"FAIL: no server event received within {TIMEOUT_SECONDS}s")
        return False
    except Exception as exc:  # noqa: BLE001 - report the failure type/message, not secrets
        print(f"FAIL: {type(exc).__name__}: {exc}")
        return False


if __name__ == "__main__":
    ok = asyncio.run(preflight())
    sys.exit(0 if ok else 1)
