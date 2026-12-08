"""Speech subscores and score (spec 6.10). Every number comes from
``analysis/scoring/speech_v1_1.yaml``; its version is stored with each result.

A subscore whose inputs couldn't be measured (no voiced frames for vocal
variety, say) is None, and the score uses the remaining weights.

PyYAML: pinned in requirements-dev.txt; in the image it comes with transformers
(a hard dependency of transformers 4.x, pinned in analysis/requirements.txt).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

CONFIG_PATH = Path(__file__).resolve().parent / "scoring" / "speech_v1_1.yaml"
LONG_PAUSE_S = 2.0


@lru_cache(maxsize=4)
def load_config(path: str | Path = CONFIG_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def ramp(x: float, a: float, b: float) -> float:
    """0 at a, 1 at b, linear between (falling when a > b), clamped to 0..1."""
    if a == b:
        return 1.0 if x >= b else 0.0
    return min(1.0, max(0.0, (x - a) / (b - a)))


@dataclass(frozen=True)
class Rates:
    """Per-minute counts over the speaking span, the inputs of the subscores."""
    minutes: float
    wpm: float | None
    consistency: float | None
    definite_pm: float
    half_pm: float  # likely fillers + repeats + false starts + hesitations, per minute
    boundary_pm: float
    long_mid_pm: float
    continuity: float | None
    pitch_st: float | None
    loudness_db: float | None

    @classmethod
    def from_measures(cls, measures: dict[str, Any], voice: dict[str, Any] | None) -> Rates:
        m = measures["metrics"]
        minutes = measures["speaking_span_s"] / 60
        per_min = (lambda n: n / minutes) if minutes > 0 else (lambda n: 0.0)
        pauses = measures["events"]["pauses"]
        half = (m["fillers_total"]["contextual"] + m["repeats"]["value"] + m["false_starts"]["value"]
                + m["hesitations"]["value"])
        vm = (voice or {}).get("metrics", {})
        return cls(
            minutes=minutes, wpm=m["avg_wpm"]["value"], consistency=m["pace_consistency"]["value"],
            definite_pm=per_min(m["fillers_total"]["definite"]), half_pm=per_min(half),
            boundary_pm=per_min(sum(1 for p in pauses if p["boundary"])),
            long_mid_pm=per_min(sum(1 for p in pauses if not p["boundary"] and p["d"] > LONG_PAUSE_S)),
            continuity=m["speech_continuity"]["value"],
            pitch_st=(vm.get("pitch_range") or {}).get("value"),
            loudness_db=(vm.get("loudness_variation") or {}).get("value"))


def pace(r: Rates, cfg: dict[str, Any]) -> int | None:
    if r.wpm is None:
        return None
    c = cfg["pace"]
    (full_lo, full_hi), (zero_lo, zero_hi) = c["band_full"], c["band_zero"]
    if r.wpm < full_lo:
        band = 100 * ramp(r.wpm, zero_lo, full_lo)
    elif r.wpm > full_hi:
        band = 100 * ramp(r.wpm, zero_hi, full_hi)
    else:
        band = 100.0
    if r.consistency is None:  # too little speech for the chart: the band alone
        return round(band)
    consistency = 100 * ramp(r.consistency, *c["consistency_ramp"])
    return round(c["band_share"] * band + c["consistency_share"] * consistency)


def fluency(r: Rates, cfg: dict[str, Any]) -> int | None:
    if r.minutes <= 0:
        return None
    c = cfg["fluency"]
    events = r.definite_pm + c["contextual_weight"] * r.half_pm
    return round(100 * ramp(events, *c["ramp"]))


def pausing(r: Rates, cfg: dict[str, Any]) -> int | None:
    if r.minutes <= 0:
        return None
    c = cfg["pausing"]
    value = (100 - c["long_mid_penalty"] * ramp(r.long_mid_pm, *c["long_mid_ramp"])
             - c["boundary_penalty"] * (1 - ramp(r.boundary_pm, *c["boundary_ramp"])))
    if r.continuity is not None and r.continuity > c["continuity_over"]:
        value -= c["continuity_penalty"]
    return round(min(100.0, max(0.0, value)))


def vocal_variety(r: Rates, cfg: dict[str, Any]) -> int | None:
    if r.pitch_st is None:
        return None
    c = cfg["vocal_variety"]
    loud = ramp(r.loudness_db, *c["loudness_ramp"]) if r.loudness_db is not None else 0.0
    return round(c["pitch_share"] * ramp(r.pitch_st, *c["pitch_ramp"]) + c["loudness_share"] * loud)


def subscores(r: Rates, cfg: dict[str, Any] | None = None) -> dict[str, int | None]:
    cfg = cfg or load_config()
    return {"pace": pace(r, cfg), "fluency": fluency(r, cfg), "pausing": pausing(r, cfg),
            "vocal_variety": vocal_variety(r, cfg)}


def total(subs: dict[str, int | None], cfg: dict[str, Any] | None = None) -> int | None:
    weights = (cfg or load_config())["weights"]
    present = {k: v for k, v in subs.items() if v is not None}
    weight = sum(weights[k] for k in present)
    if not present or weight <= 0:
        return None
    return round(sum(weights[k] * v for k, v in present.items()) / weight)
