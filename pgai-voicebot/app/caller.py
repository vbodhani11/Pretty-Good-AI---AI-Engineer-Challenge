from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from twilio.rest import Client

from app.config import ASSESSMENT_NUMBER, Settings
from app.scenarios import get_scenario


@dataclass(frozen=True)
class CallLaunch:
    sid: str
    scenario_id: str
    to: str
    from_number: str


def assert_assessment_destination(number: str) -> None:
    if number != ASSESSMENT_NUMBER:
        raise ValueError(
            f"Safety guard blocked call to {number}. This assessment bot may call only {ASSESSMENT_NUMBER}."
        )


def launch_call(settings: Settings, scenario_id: str, destination: str = ASSESSMENT_NUMBER) -> CallLaunch:
    settings.require_runtime_credentials()
    get_scenario(scenario_id)
    assert_assessment_destination(destination)

    query = urlencode({"scenario_id": scenario_id})
    voice_url = f"{settings.public_base_url}/voice?{query}"
    status_url = f"{settings.public_base_url}/call-status?{query}"
    recording_url = f"{settings.public_base_url}/recording-status?{query}"

    client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    call = client.calls.create(
        to=destination,
        from_=settings.twilio_phone_number,
        url=voice_url,
        method="POST",
        record=True,
        recording_channels="dual",
        recording_track="both",
        recording_status_callback=recording_url,
        recording_status_callback_method="POST",
        status_callback=status_url,
        status_callback_method="POST",
        status_callback_event=["initiated", "ringing", "answered", "completed"],
        # Hard safety ceiling only - not a target duration. CA70b1dc35db93858fc7b32845ad92d628
        # was cut off mid-sentence by the previous 240s limit while still in progress, so this
        # is raised to 300s (5 minutes) purely as a wider safety net. Scenarios/prompts still
        # target natural ~1-3 minute conversations and are expected to end well before this.
        time_limit=300,
    )
    return CallLaunch(
        sid=call.sid,
        scenario_id=scenario_id,
        to=destination,
        from_number=settings.twilio_phone_number,
    )
