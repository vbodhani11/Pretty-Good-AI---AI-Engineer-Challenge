from __future__ import annotations

from pathlib import Path

from openai import OpenAI

from app.config import Settings

EVALUATION_PROMPT = """
You are reviewing a QA call between a simulated patient (PATIENT_BOT) and a medical-office AI
(OFFICE_AGENT). Identify meaningful bugs or quality issues in the OFFICE_AGENT only.

Prioritize issues that affect correctness, safety, task completion, consistency, policy/business logic,
clarification, turn-taking, or user trust. Do not nitpick punctuation or transcription artifacts.

For each real issue, write:
### Bug: <short title>
- Severity: High | Medium | Low
- Evidence: quote or tightly paraphrase the relevant exchange and include the timestamp if present
- What happened: <clear description>
- Why it matters: <impact>
- Expected behavior: <what the office agent should have done>

If there is no meaningful bug, say exactly: "No material bug identified in this call."
Do not invent office policies that are not established by the conversation. Clearly label uncertainty.

TRANSCRIPT:
"""


def analyze_transcript(settings: Settings, transcript_path: Path) -> str:
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is required for bug analysis")
    transcript = transcript_path.read_text(encoding="utf-8")
    client = OpenAI(api_key=settings.openai_api_key)
    response = client.responses.create(
        model=settings.analysis_model,
        input=EVALUATION_PROMPT + transcript,
    )
    result = response.output_text.strip()
    (transcript_path.parent / "bug-analysis.md").write_text(result + "\n", encoding="utf-8")
    return result


def analyze_all(settings: Settings) -> list[Path]:
    root = Path(settings.artifacts_dir) / "calls"
    outputs: list[Path] = []
    for transcript in sorted(root.glob("*/transcript.txt")):
        analyze_transcript(settings, transcript)
        outputs.append(transcript.parent / "bug-analysis.md")
    return outputs
