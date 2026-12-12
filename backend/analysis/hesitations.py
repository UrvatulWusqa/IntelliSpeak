"""Possible hesitations: voiced sound the transcript has no word for (spec 6.7).

1. Take the VAD speech regions.
2. Remove every token's time span, widened by ``WIDEN_S`` on each side.
3. Keep leftover intervals of 0.3 to 3.0 s that are mostly voiced (mean pYIN
   voiced probability above 0.5) and don't touch a filler token.

Labelled Estimated; not added to the filler total.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from typing import Any

import numpy as np

from analysis.audio import SAMPLE_RATE

WIDEN_S = 0.08
MIN_S = 0.3
MAX_S = 3.0
VOICED_MIN = 0.5
TOUCH_S = 0.01
MIN_S_SAMPLES = round(MIN_S * SAMPLE_RATE)
# pYIN settings shared with the voice step (spec 6.8).
PYIN = {"fmin": 65, "fmax": 400, "sr": SAMPLE_RATE, "frame_length": 1024, "hop_length": 320}

Voicing = Callable[[np.ndarray], float]  # samples -> mean voiced probability


def pyin_voicing(samples: np.ndarray) -> float:
    import librosa

    _, _, voiced_prob = librosa.pyin(np.ascontiguousarray(samples, dtype=np.float32), **PYIN)
    return float(np.nanmean(voiced_prob)) if voiced_prob.size else 0.0


def warm_up() -> threading.Thread:
    """Imports librosa and compiles pYIN in the background (several seconds on a
    cold container), so it overlaps the model load instead of adding to the run."""
    def run() -> None:
        try:
            pyin_voicing(np.zeros(MIN_S_SAMPLES, dtype=np.float32))
        except Exception:  # noqa: BLE001 - the real call will report a problem
            pass

    thread = threading.Thread(target=run, name="pyin-warm-up", daemon=True)
    thread.start()
    return thread


def subtract(regions: Iterable[tuple[float, float]], spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """``regions`` minus the union of ``spans`` (both lists of (start, end) seconds)."""
    spans = sorted(spans)
    out: list[tuple[float, float]] = []
    for start, end in regions:
        cursor = start
        for s, e in spans:
            if e <= cursor:
                continue
            if s >= end:
                break
            if s > cursor:
                out.append((cursor, s))
            cursor = max(cursor, e)
            if cursor >= end:
                break
        if cursor < end:
            out.append((cursor, end))
    return out


def find(samples: np.ndarray, regions: list[tuple[float, float]], words: list[dict[str, Any]],
         filler_tokens: frozenset[int] | set[int], voicing: Voicing | None = None) -> list[dict[str, Any]]:
    voicing = voicing or pyin_voicing
    spans = [(w["s"] - WIDEN_S, w["e"] + WIDEN_S) for w in words]
    fillers = [spans[i] for i in filler_tokens]
    found: list[dict[str, Any]] = []
    for s, e in subtract(regions, spans):
        if not MIN_S <= e - s <= MAX_S:
            continue
        if any(fs - TOUCH_S <= e and fe + TOUCH_S >= s for fs, fe in fillers):
            continue
        clip = samples[round(s * SAMPLE_RATE):round(e * SAMPLE_RATE)]
        if clip.size < MIN_S_SAMPLES // 2:
            continue
        prob = voicing(clip)
        if prob > VOICED_MIN:
            found.append({"s": round(s, 2), "e": round(e, 2), "voiced": round(prob, 2)})
    return found
