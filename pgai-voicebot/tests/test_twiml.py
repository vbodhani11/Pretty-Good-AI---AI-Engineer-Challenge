from app.twiml import build_stream_twiml, websocket_url


def test_websocket_url_uses_wss() -> None:
    assert websocket_url("https://example.ngrok.app") == "wss://example.ngrok.app/media-stream"


def test_twiml_contains_stream_and_scenario() -> None:
    xml = build_stream_twiml("https://example.ngrok.app", "07")
    assert "wss://example.ngrok.app/media-stream" in xml
    assert 'name="scenario_id"' in xml
    assert 'value="07"' in xml
