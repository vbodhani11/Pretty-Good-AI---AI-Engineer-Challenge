from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Lock


@dataclass
class TranscriptTurn:
    elapsed_seconds: float
    speaker: str
    text: str
    source_event: str


class TranscriptRecorder:
    def __init__(self, call_dir: Path) -> None:
        self.call_dir = call_dir
        self.call_dir.mkdir(parents=True, exist_ok=True)
        self.started = time.monotonic()
        self.turns: list[TranscriptTurn] = []
        self._lock = Lock()

    def add(self, speaker: str, text: str, source_event: str) -> None:
        text = " ".join(text.split()).strip()
        if not text:
            return
        with self._lock:
            self.turns.append(
                TranscriptTurn(
                    elapsed_seconds=round(time.monotonic() - self.started, 2),
                    speaker=speaker,
                    text=text,
                    source_event=source_event,
                )
            )
            self._flush()

    def _flush(self) -> None:
        json_path = self.call_dir / "transcript.json"
        txt_path = self.call_dir / "transcript.txt"
        json_path.write_text(
            json.dumps([asdict(turn) for turn in self.turns], indent=2), encoding="utf-8"
        )
        lines = [
            f"[{turn.elapsed_seconds:06.2f}s] {turn.speaker}: {turn.text}" for turn in self.turns
        ]
        txt_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
