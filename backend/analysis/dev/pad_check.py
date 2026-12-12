"""Leading-silence test (Phase 3 note): does 0.5 s of silence before the audio
help the model hear a filler at 0.0 s without moving the timestamps?

    python -m modal run --env dev modal_app/analysis_app.py::pad_check

The Modal entrypoint transcribes each clip twice in one container (no padding,
then padded; times are already shifted back) and calls ``compare`` here.
Numbers only: no transcript text is printed.
"""

from __future__ import annotations

import difflib
import statistics
from typing import Any

from analysis.transcript import Transcript, normalise


def _keys(t: Transcript) -> list[str]:
    return [normalise(w["w"]) for w in t.words]


def compare(base: Transcript, other: Transcript) -> dict[str, Any]:
    """Start-time shift of the words both transcripts share, and what differs."""
    a, b = _keys(base), _keys(other)
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    shifts: list[float] = []
    for block in matcher.get_matching_blocks():
        for k in range(block.size):
            shifts.append(other.words[block.b + k]["s"] - base.words[block.a + k]["s"])
    abs_shifts = sorted(abs(s) for s in shifts)

    def kind_count(t: Transcript, kind: str) -> int:
        return sum(1 for w in t.words if w["kind"] == kind)

    def first(t: Transcript) -> dict[str, Any] | None:
        if not t.words:
            return None
        w = t.words[0]
        return {"kind": w["kind"], "s": w["s"], **({"filler": normalise(w["w"])} if w["kind"] == "filler" else {})}

    return {
        "words": [len(a), len(b)],
        "matched": len(shifts),
        "agreement": round(matcher.ratio(), 3),
        "fillers": [kind_count(base, "filler"), kind_count(other, "filler")],
        "cutoffs": [kind_count(base, "cutoff"), kind_count(other, "cutoff")],
        "first_word": [first(base), first(other)],
        "shift_median_s": round(statistics.median(shifts), 3) if shifts else None,
        "shift_mean_s": round(statistics.fmean(shifts), 3) if shifts else None,
        "abs_shift_p95_s": round(abs_shifts[int(0.95 * (len(abs_shifts) - 1))], 3) if shifts else None,
        "abs_shift_max_s": round(abs_shifts[-1], 3) if shifts else None,
        "share_within_50ms": round(sum(1 for s in abs_shifts if s <= 0.05) / len(abs_shifts), 3) if shifts else None,
    }
