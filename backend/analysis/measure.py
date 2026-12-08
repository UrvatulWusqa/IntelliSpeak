"""The pipeline's "measure" step: fillers, repeats, false starts, pauses, pace,
pace chart, pace consistency and hesitations (spec 6.5 to 6.7, 6.9).

The output uses the speech result contract's names (6.13) so Phase 6 can copy
it into the result; every metric carries its evidence label (FR4.4.11).
Times are seconds from the start of the recording.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from analysis import fillers as filler_rules
from analysis import hesitations, pace
from analysis.transcript import Transcript, segment_ranges
from analysis.vad import SpeechMap

MEASURED, ESTIMATED = "measured", "estimated"


def _metric(value: Any, label: str, unit: str | None = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"value": value, "label": label}
    if unit:
        out["unit"] = unit
    out.update(extra)
    return out


def _public(items: list[dict[str, Any]], *keys: str) -> list[dict[str, Any]]:
    return [{k: item[k] for k in keys if k in item} for item in items]


def measure(transcript: Transcript, samples: np.ndarray, speech: SpeechMap,
            voicing: hesitations.Voicing | None = None) -> dict[str, Any]:
    words = transcript.words
    found = filler_rules.analyse(words)
    segment_ends = {b - 1 for _, b in segment_ranges(words)}
    p = pace.measure(words, segment_ends, found.filler_tokens)
    hes = hesitations.find(samples, speech.regions(), words, found.filler_tokens, voicing)

    minutes = p.speaking_span_s / 60
    total = len(found.fillers)
    spoken = sum(1 for w in words if w["kind"] in ("word", "filler"))
    return {
        "speaking_span_s": p.speaking_span_s,
        "metrics": {
            "avg_wpm": _metric(p.avg_wpm, MEASURED, "wpm"),
            "pace_consistency": _metric(p.consistency_pct, MEASURED, "%"),
            "fillers_total": _metric(total, MEASURED, definite=found.certain, contextual=found.likely,
                                     per_min=round(total / minutes, 2) if minutes > 0 else None,
                                     per_word=round(total / spoken, 4) if spoken else None),
            "fillers_certain": _metric(found.certain, MEASURED),
            "fillers_likely": _metric(found.likely, ESTIMATED),
            "repeats": _metric(len(found.repeats), MEASURED),
            "false_starts": _metric(len(found.false_starts), MEASURED),
            "pauses": _metric(len(p.pauses), MEASURED,
                              boundary=sum(1 for x in p.pauses if x["boundary"]),
                              mid_sentence=sum(1 for x in p.pauses if not x["boundary"])),
            "long_pauses": _metric(len(p.long_pauses), MEASURED),
            "longest_pause": _metric(p.longest_pause_s, MEASURED, "s"),
            "articulation_rate": _metric(p.articulation_wpm, MEASURED, "wpm"),
            "speech_continuity": _metric(p.continuity_pct, MEASURED, "%"),
            "hesitations": _metric(len(hes), ESTIMATED),
        },
        "content_words": p.content_words,
        "fillers_by_word": found.by_word(),
        "fillers_by_word_split": found.by_word_split(),
        "pace_segments": _public(p.segments, "s", "e", "wpm", "words"),
        "pace_fastest_segment": p.fastest_segment,
        "pace_reading": p.reading,
        "events": {
            "fillers": _public(found.fillers, "w", "s", "e", "certain", "group"),
            "repeats": _public(found.repeats, "w", "s", "e", "n"),
            "false_starts": _public(found.false_starts, "w", "s", "e"),
            "pauses": p.pauses,
            "hesitations": hes,
        },
        "openers": _public(found.openers, "w", "s"),
    }


def summary(measures: dict[str, Any]) -> dict[str, Any]:
    """Numbers only (no transcript words besides filler names), safe to print and log."""
    m = measures["metrics"]
    return {
        "speaking_span_s": measures["speaking_span_s"],
        "avg_wpm": m["avg_wpm"]["value"],
        "articulation_wpm": m["articulation_rate"]["value"],
        "pace_consistency_pct": m["pace_consistency"]["value"],
        "continuity_pct": m["speech_continuity"]["value"],
        "fillers": f"{m['fillers_total']['value']} ({m['fillers_total']['definite']} certain, "
                   f"{m['fillers_total']['contextual']} likely)",
        "fillers_per_min": m["fillers_total"]["per_min"],
        "fillers_by_word": measures["fillers_by_word_split"],
        "repeats": m["repeats"]["value"],
        "false_starts": m["false_starts"]["value"],
        "pauses": f"{m['pauses']['value']} ({m['pauses']['boundary']} boundary, {m['pauses']['mid_sentence']} mid)",
        "long_pauses": m["long_pauses"]["value"],
        "longest_pause_s": m["longest_pause"]["value"],
        "hesitations": m["hesitations"]["value"],
        "pace_chart_wpm": [s["wpm"] for s in measures["pace_segments"]],
        "pace_reading": measures["pace_reading"],
    }
