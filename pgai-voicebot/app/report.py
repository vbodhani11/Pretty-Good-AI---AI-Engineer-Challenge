from __future__ import annotations

from pathlib import Path


def build_combined_bug_report(artifacts_dir: Path) -> Path:
    calls_dir = artifacts_dir / "calls"
    sections: list[str] = ["# Bug Report", ""]
    analyses = sorted(calls_dir.glob("*/bug-analysis.md"))
    for path in analyses:
        sections.append(f"## Call {path.parent.name}")
        scenario = path.parent / "scenario.txt"
        if scenario.exists():
            sections.append(scenario.read_text(encoding="utf-8").strip())
            sections.append("")
        sections.append(path.read_text(encoding="utf-8").strip())
        sections.append("")
    if not analyses:
        sections.append("No analyzed calls found yet. Run `pgai analyze-all` after completing calls.")
    output = artifacts_dir / "BUG_REPORT.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(sections).rstrip() + "\n", encoding="utf-8")
    return output
