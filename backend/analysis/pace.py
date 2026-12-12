"""Pace, pauses, continuity, the pace chart and pace consistency (spec 6.6, 6.9).

All values come from token times, so all are Measured. Content words are the
tokens of kind word (repeats included) that aren't counted as fillers; gaps are
measured between all tokens, fillers included.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

PAUSE_S = 0.5
LONG_PAUSE_S = 2.0
ARTICULATION_GAP_S = 0.25
CHART_MAX_SEGMENTS = 12
CHART_MIN_SEGMENTS = 3
CHART_SEGMENT_S = 20.0
CONSISTENCY_MIN_WORDS = 10
CONSISTENCY_MIN_SEGMENTS = 3
CONSISTENCY_CV_ZERO = 0.5
STEADY_FROM = 70  # pace consistency at which the reading calls the pace steady
FASTER_BY = 1.15  # a chart segment this much above average is "a faster section"


@dataclass
class Pace:
    speaking_span_s: float
    content_words: int
    avg_wpm: int | None
    articulation_wpm: int | None
    continuity_pct: int | None
    pauses: list[dict[str, Any]] = field(default_factory=list)  # {s, e, d, boundary}
    longest_pause_s: float = 0.0
    segments: list[dict[str, Any]] = field(default_factory=list)  # {s, e, wpm, words}
    fastest_segment: int | None = None
    consistency_pct: int | None = None
    reading: str = ""

    @property
    def long_pauses(self) -> list[dict[str, Any]]:
        return [p for p in self.pauses if p["d"] > LONG_PAUSE_S]


def chart_segments(span_s: float) -> int:
    return min(CHART_MAX_SEGMENTS, max(CHART_MIN_SEGMENTS, math.floor(span_s / CHART_SEGMENT_S)))


def consistency(segment_wpm: list[float]) -> int | None:
    if len(segment_wpm) < CONSISTENCY_MIN_SEGMENTS:
        return None
    values = np.asarray(segment_wpm, dtype=float)
    mean = float(values.mean())
    if mean <= 0:
        return None
    cv = float(values.std()) / mean
    return round(100 * min(1.0, max(0.0, 1 - cv / CONSISTENCY_CV_ZERO)))


def _where(index: int, count: int) -> str:
    share = (index + 0.5) / count
    return "beginning" if share < 1 / 3 else "middle" if share < 2 / 3 else "end"


def reading(avg_wpm: int | None, segments: list[dict[str, Any]], fastest: int | None,
            consistency_pct: int | None) -> str:
    """The pace chart's one-line reading (FR4.4.2)."""
    usable = [s for s in segments if s["words"] >= CONSISTENCY_MIN_WORDS]
    if avg_wpm is None or consistency_pct is None or fastest is None:
        return "There wasn’t enough speech to chart how your pace changed."
    where = _where(fastest, len(segments))
    if consistency_pct >= STEADY_FROM:
        text = f"Your pace stayed close to {avg_wpm} wpm"
        if segments[fastest]["wpm"] >= FASTER_BY * avg_wpm:
            return f"{text}, with one faster section near the {where}."
        return f"{text} throughout."
    low = min(s["wpm"] for s in usable)
    return f"Your pace varied from about {low} to {segments[fastest]['wpm']} wpm; the fastest section was near the {where}."


def measure(words: list[dict[str, Any]], sentence_ends: set[int], filler_tokens: frozenset[int] | set[int]) -> Pace:
    """``sentence_ends``: indices of tokens ending with . ? or ! (a pause after one is a boundary pause)."""
    if not words:
        return Pace(0.0, 0, None, None, None, reading=reading(None, [], None, None))
    start, end = words[0]["s"], words[-1]["e"]
    span = max(0.0, end - start)
    content = [w for i, w in enumerate(words) if w["kind"] == "word" and i not in filler_tokens]

    pauses: list[dict[str, Any]] = []
    longest = 0.0
    articulation_gaps = 0.0
    for i in range(len(words) - 1):
        gap = words[i + 1]["s"] - words[i]["e"]
        if gap <= 0:
            continue
        longest = max(longest, gap)
        if gap >= ARTICULATION_GAP_S:
            articulation_gaps += gap
        if gap >= PAUSE_S:
            pauses.append({"s": words[i]["e"], "e": words[i + 1]["s"], "d": round(gap, 2),
                           "boundary": i in sentence_ends})

    if span <= 0:
        return Pace(0.0, len(content), None, None, None, pauses, round(longest, 2),
                    reading=reading(None, [], None, None))
    avg = round(len(content) / span * 60)
    speaking = span - articulation_gaps
    articulation = round(len(content) / speaking * 60) if speaking > 0 else None
    continuity = round(100 * (span - sum(p["d"] for p in pauses)) / span)

    n = chart_segments(span)
    length = span / n
    counts = [0] * n
    for w in content:
        mid = (w["s"] + w["e"]) / 2
        counts[min(n - 1, max(0, int((mid - start) / length)))] += 1
    segments = [{"s": round(start + k * length, 2), "e": round(start + (k + 1) * length, 2),
                 "wpm": round(c / length * 60), "words": c} for k, c in enumerate(counts)]
    usable = [s["wpm"] for s in segments if s["words"] >= CONSISTENCY_MIN_WORDS]
    fastest = max(range(n), key=lambda k: segments[k]["wpm"]) if any(counts) else None
    pct = consistency(usable)
    return Pace(speaking_span_s=round(span, 2), content_words=len(content), avg_wpm=avg,
                articulation_wpm=articulation, continuity_pct=max(0, min(100, continuity)), pauses=pauses,
                longest_pause_s=round(longest, 2), segments=segments, fastest_segment=fastest,
                consistency_pct=pct, reading=reading(avg, segments, fastest, pct))
