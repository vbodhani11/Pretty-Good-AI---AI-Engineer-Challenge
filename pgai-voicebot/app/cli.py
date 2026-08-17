from __future__ import annotations

import json
from pathlib import Path

import typer

from app.analyzer import analyze_all, analyze_transcript
from app.caller import launch_call
from app.config import ASSESSMENT_NUMBER, get_settings
from app.report import build_combined_bug_report
from app.scenarios import SCENARIOS

app = typer.Typer(no_args_is_help=True, help="Pretty Good AI voice QA challenge CLI")


@app.command("scenarios")
def scenarios() -> None:
    for scenario in SCENARIOS.values():
        typer.echo(f"{scenario.id}: {scenario.title} — {scenario.goal}")


@app.command("call")
def call(scenario_id: str = typer.Argument(..., help="Scenario id, e.g. 01")) -> None:
    settings = get_settings()
    launched = launch_call(settings, scenario_id=scenario_id)
    typer.echo(
        json.dumps(
            {
                "call_sid": launched.sid,
                "scenario": launched.scenario_id,
                "to": ASSESSMENT_NUMBER,
                "from": launched.from_number,
            },
            indent=2,
        )
    )


@app.command("batch")
def batch(
    count: int = typer.Option(10, min=1, max=12, help="Number of distinct scenarios to run"),
) -> None:
    settings = get_settings()
    ids = list(SCENARIOS)[:count]
    typer.echo(
        "This intentionally launches calls sequentially from the same Twilio number. "
        "Listen to early calls and iterate before running all finals."
    )
    for scenario_id in ids:
        launched = launch_call(settings, scenario_id=scenario_id)
        typer.echo(f"Launched {scenario_id}: {launched.sid}")
        if scenario_id != ids[-1]:
            if not typer.confirm("Launch the next scenario?", default=False):
                break


@app.command("analyze")
def analyze(call_dir: Path = typer.Argument(..., exists=True, file_okay=False)) -> None:
    settings = get_settings()
    result = analyze_transcript(settings, call_dir / "transcript.txt")
    typer.echo(result)


@app.command("analyze-all")
def analyze_everything() -> None:
    settings = get_settings()
    outputs = analyze_all(settings)
    report = build_combined_bug_report(Path(settings.artifacts_dir))
    typer.echo(f"Analyzed {len(outputs)} call(s). Combined report: {report}")


if __name__ == "__main__":
    app()
