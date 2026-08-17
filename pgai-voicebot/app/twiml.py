from __future__ import annotations

from urllib.parse import urlparse

from twilio.twiml.voice_response import Connect, VoiceResponse


def websocket_url(public_base_url: str) -> str:
    parsed = urlparse(public_base_url)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError("PUBLIC_BASE_URL must be an absolute http(s) URL")
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}/media-stream"


def build_stream_twiml(public_base_url: str, scenario_id: str) -> str:
    response = VoiceResponse()
    connect = Connect()
    stream = connect.stream(url=websocket_url(public_base_url))
    stream.parameter(name="scenario_id", value=scenario_id)
    response.append(connect)
    return str(response)
