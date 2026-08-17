from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, Form, Query, Request, Response, WebSocket

from app.config import get_settings
from app.realtime_bridge import bridge_twilio_to_openai
from app.recordings import save_recording
from app.scenarios import get_scenario
from app.twiml import build_stream_twiml

app = FastAPI(title="Pretty Good AI Voice QA Bot")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.api_route("/voice", methods=["GET", "POST"])
def voice(scenario_id: str = Query(default="01")) -> Response:
    settings = get_settings()
    get_scenario(scenario_id)
    xml = build_stream_twiml(settings.public_base_url, scenario_id)
    return Response(content=xml, media_type="application/xml")


@app.websocket("/media-stream")
async def media_stream(websocket: WebSocket) -> None:
    settings = get_settings()
    await bridge_twilio_to_openai(websocket, settings)


@app.post("/recording-status")
async def recording_status(
    scenario_id: str = Query(default="01"),
    CallSid: str = Form(...),
    RecordingSid: str = Form(...),
    RecordingUrl: str = Form(...),
    RecordingStatus: str = Form(...),
    RecordingDuration: str | None = Form(default=None),
    RecordingChannels: str | None = Form(default=None),
) -> dict[str, str]:
    settings = get_settings()
    if RecordingStatus == "completed":
        path = await save_recording(
            settings,
            call_sid=CallSid,
            recording_sid=RecordingSid,
            recording_url=RecordingUrl,
            duration=RecordingDuration,
            channels=RecordingChannels,
        )
        return {"status": "saved", "path": str(path), "scenario_id": scenario_id}
    return {"status": RecordingStatus, "scenario_id": scenario_id}


@app.post("/call-status")
async def call_status(request: Request, scenario_id: str = Query(default="01")) -> dict[str, str]:
    settings = get_settings()
    form = await request.form()
    call_sid = str(form.get("CallSid", "unknown-call"))
    call_dir = Path(settings.artifacts_dir) / "calls" / call_sid
    call_dir.mkdir(parents=True, exist_ok=True)
    status_path = call_dir / "call-status.jsonl"
    payload = {"scenario_id": scenario_id, **{str(k): str(v) for k, v in form.items()}}
    with status_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")
    return {"status": "ok"}
