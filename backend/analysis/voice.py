"""Pitch and loudness (spec 6.8; FR4.4.9 and FR4.4.10). All Measured.

Pitch: pYIN from 65 to 600 Hz inside the VAD speech regions only. Frames with
voiced probability above 0.5 are kept, then frames more than an octave from the
median (tracking jumps) are dropped. The ceiling is 600 Hz, not the hesitation
check's 400, so a higher voice's rises are tracked (speech-v1.2).
  * pitch variation (Hz): standard deviation of the kept f0, shown on the report;
  * pitch range (semitones): 12 * log2(p90 / p10), used for scoring, so deep
    and high voices are judged alike.
Loudness: RMS of 50 ms frames over speech, in dB, averaged per second of speech.
  * loudness variation (dB): p90 - p10 of the per-second values.
Windows for the observations (6.11): pitch range over rolling 45 s windows, and
loudness in 20 s windows relative to the talk's median.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from analysis.audio import SAMPLE_RATE
from analysis.hesitations import PYIN
from analysis.vad import FRAME_S, SpeechMap

PITCH_PYIN = {**PYIN, "fmax": 600}  # a 350 Hz voice rising 9 semitones still fits
VOICED_MIN = 0.5
HOP_S = PITCH_PYIN["hop_length"] / SAMPLE_RATE  # 0.02 s
MIN_PITCH_FRAMES = 50  # 1 s of voiced frames
MERGE_GAP_S = 0.25  # speech regions closer than this are tracked in one call
MAX_CHUNK_S = 30.0  # bounds pYIN's memory on long regions
LOUD_FRAME_S = 0.05
LOUD_FRAMES_PER_S = round(1 / LOUD_FRAME_S)
MIN_LOUD_SECONDS = 3
PITCH_WINDOW_S, PITCH_STEP_S = 45.0, 15.0
LOUD_WINDOW_S, LOUD_STEP_S = 20.0, 10.0
EPS = 1e-10


@dataclass
class Voice:
    pitch_variation_hz: float | None
    pitch_range_st: float | None
    pitch_median_hz: float | None
    voiced_frames: int
    loudness_variation_db: float | None
    loudness_median_db: float | None
    pitch_windows: list[dict[str, Any]] = field(default_factory=list)  # {s, e, range_st}
    loudness_windows: list[dict[str, Any]] = field(default_factory=list)  # {s, e, rel_db}


def pyin_track(samples: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """f0 (Hz, NaN when unvoiced) and voiced probability per 20 ms frame."""
    import librosa

    f0, _, voiced_prob = librosa.pyin(np.ascontiguousarray(samples, dtype=np.float32), **PITCH_PYIN)
    return f0, voiced_prob


def chunks(regions: list[tuple[float, float]], merge_gap_s: float = MERGE_GAP_S,
           max_s: float = MAX_CHUNK_S) -> list[tuple[float, float]]:
    """Speech regions merged across short gaps, then split into pieces of at most ``max_s``."""
    merged: list[list[float]] = []
    for s, e in regions:
        if merged and s - merged[-1][1] < merge_gap_s:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    out: list[tuple[float, float]] = []
    for s, e in merged:
        while e - s > max_s:
            out.append((s, s + max_s))
            s += max_s
        out.append((s, e))
    return out


def track_pitch(samples: np.ndarray, regions: list[tuple[float, float]]) -> tuple[np.ndarray, np.ndarray]:
    """Times and f0 of the voiced frames inside speech (before the octave filter)."""
    times, values = [], []
    min_len = PITCH_PYIN["frame_length"]
    for s, e in chunks(regions):
        a, b = round(s * SAMPLE_RATE), round(e * SAMPLE_RATE)
        if b - a < min_len:
            continue
        f0, prob = pyin_track(samples[a:b])
        keep = (prob > VOICED_MIN) & np.isfinite(f0)
        times.append(s + np.flatnonzero(keep) * HOP_S)
        values.append(f0[keep])
    if not times:
        return np.zeros(0), np.zeros(0)
    return np.concatenate(times), np.concatenate(values)


def stable(times: np.ndarray, f0: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Drops frames more than one octave from the median (pitch-tracking jumps)."""
    if f0.size == 0:
        return times, f0
    keep = np.abs(np.log2(f0 / np.median(f0))) <= 1.0
    return times[keep], f0[keep]


def semitone_range(f0: np.ndarray) -> float | None:
    if f0.size < MIN_PITCH_FRAMES:
        return None
    p10, p90 = np.percentile(f0, [10, 90])
    return round(float(12 * np.log2(p90 / p10)), 2)


def loudness_seconds(samples: np.ndarray, speech: SpeechMap) -> tuple[np.ndarray, np.ndarray]:
    """Start time and mean dB of each second of speech (20 speech frames of 50 ms)."""
    size = round(LOUD_FRAME_S * SAMPLE_RATE)
    n = len(samples) // size
    if n == 0 or speech.mask.size == 0:
        return np.zeros(0), np.zeros(0)
    frames = samples[:n * size].astype(np.float64).reshape(n, size)
    db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + EPS)
    centres = (np.arange(n) + 0.5) * LOUD_FRAME_S
    vad_idx = np.minimum((centres / FRAME_S).astype(int), speech.mask.size - 1)
    is_speech = speech.mask[vad_idx]
    starts, db = centres[is_speech] - LOUD_FRAME_S / 2, db[is_speech]
    seconds = len(db) // LOUD_FRAMES_PER_S
    if seconds == 0:
        return np.zeros(0), np.zeros(0)
    db = db[:seconds * LOUD_FRAMES_PER_S].reshape(seconds, LOUD_FRAMES_PER_S).mean(axis=1)
    return starts[:seconds * LOUD_FRAMES_PER_S:LOUD_FRAMES_PER_S], db


def _windows(end_s: float, width: float, step: float) -> list[tuple[float, float]]:
    if end_s <= width:
        return [(0.0, end_s)] if end_s > 0 else []
    starts = np.arange(0.0, end_s - width + 1e-9, step)
    out = [(float(s), float(s + width)) for s in starts]
    if out[-1][1] < end_s - 1e-6:  # cover the end of the talk too
        out.append((end_s - width, end_s))
    return out


def analyse(samples: np.ndarray, speech: SpeechMap) -> Voice:
    duration = len(samples) / SAMPLE_RATE
    times, f0 = stable(*track_pitch(samples, speech.regions()))
    enough = f0.size >= MIN_PITCH_FRAMES
    pitch_windows = []
    for s, e in _windows(duration, PITCH_WINDOW_S, PITCH_STEP_S):
        inside = f0[(times >= s) & (times < e)]
        pitch_windows.append({"s": round(s, 2), "e": round(e, 2), "range_st": semitone_range(inside)})

    starts, loud = loudness_seconds(samples, speech)
    loud_ok = loud.size >= MIN_LOUD_SECONDS
    median = float(np.median(loud)) if loud.size else None
    loud_windows = []
    if loud_ok:
        for s, e in _windows(duration, LOUD_WINDOW_S, LOUD_STEP_S):
            inside = loud[(starts >= s) & (starts < e)]
            rel = round(float(inside.mean()) - median, 1) if inside.size else None
            loud_windows.append({"s": round(s, 2), "e": round(e, 2), "rel_db": rel})
    return Voice(
        pitch_variation_hz=round(float(f0.std()), 1) if enough else None,
        pitch_range_st=semitone_range(f0),
        pitch_median_hz=round(float(np.median(f0)), 1) if enough else None,
        voiced_frames=int(f0.size),
        loudness_variation_db=round(float(np.percentile(loud, 90) - np.percentile(loud, 10)), 1) if loud_ok else None,
        loudness_median_db=round(median, 1) if median is not None else None,
        pitch_windows=pitch_windows,
        loudness_windows=loud_windows,
    )


def summary(measures: dict[str, Any]) -> dict[str, Any]:
    """Numbers only, safe to print and log."""
    m = measures["metrics"]
    return {"pitch_variation_hz": m["pitch_variation"]["value"], "pitch_range_st": m["pitch_range"]["value"],
            "pitch_median_hz": measures["pitch_median_hz"], "voiced_frames": measures["voiced_frames"],
            "loudness_variation_db": m["loudness_variation"]["value"],
            "loudness_median_db": measures["loudness_median_db"],
            "pitch_windows_st": [w["range_st"] for w in measures["windows"]["pitch"]],
            "loudness_windows_rel_db": [w["rel_db"] for w in measures["windows"]["loudness"]]}


def as_measures(v: Voice) -> dict[str, Any]:
    """The contract's voice metrics (6.13) plus the observation windows."""
    return {
        "metrics": {
            "pitch_variation": {"value": v.pitch_variation_hz, "unit": "Hz", "label": "measured"},
            "pitch_range": {"value": v.pitch_range_st, "unit": "semitones", "label": "measured"},
            "loudness_variation": {"value": v.loudness_variation_db, "unit": "dB", "label": "measured"},
        },
        "pitch_median_hz": v.pitch_median_hz,
        "loudness_median_db": v.loudness_median_db,
        "voiced_frames": v.voiced_frames,
        "windows": {"pitch": v.pitch_windows, "loudness": v.loudness_windows},
    }
