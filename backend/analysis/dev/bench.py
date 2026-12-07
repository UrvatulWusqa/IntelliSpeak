"""Benchmark helpers (spec 10.3): word agreement between models and the results table.

Fillers found are only a rough stand-in for accuracy. Word agreement with the
largest model shows how far a smaller model drifts from it; real accuracy is
measured against hand transcripts in the accuracy study (10.2).
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

from analysis.transcript import Transcript, normalise


def content_tokens(transcript: Transcript) -> list[str]:
    return [normalise(w["w"]) for w in transcript.words if w["kind"] == "word"]


def word_agreement(a: Transcript, b: Transcript) -> float:
    """Share of matching content words in order (0 to 1), punctuation and case ignored."""
    ta, tb = content_tokens(a), content_tokens(b)
    if not ta and not tb:
        return 1.0
    return round(SequenceMatcher(None, ta, tb, autojunk=False).ratio(), 3)


COLUMNS = [
    ("model", "Model"), ("clip", "Clip"), ("audio_s", "Audio (s)"), ("cold_start_s", "Container start (s)"),
    ("load_s", "Model load (s)"), ("transcribe_s", "Transcribe (s)"), ("rtf", "Real-time factor"),
    ("gpu_s", "GPU seconds"), ("peak_mib", "Peak GPU memory (MiB)"), ("words", "Words"),
    ("fillers", "Fillers"), ("cutoffs", "Cut-offs"), ("agreement", "Word agreement with large"),
]


def _cell(value: Any) -> str:
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.3f}" if value < 1 else f"{value:.1f}"
    return str(value)


def markdown_table(rows: list[dict[str, Any]], columns: list[tuple[str, str]] = COLUMNS) -> str:
    lines = ["| " + " | ".join(title for _, title in columns) + " |",
             "| " + " | ".join("---" for _ in columns) + " |"]
    lines += ["| " + " | ".join(_cell(row.get(key)) for key, _ in columns) + " |" for row in rows]
    return "\n".join(lines)
