"""Audio quality check (spec 6.3), run before transcription.

Fatal results stop the run without spending GPU time on transcription:
``no_speech`` (under 10% speech or under 5 s of it) and ``audio_too_quiet``
(speech below -45 dBFS RMS). Warnings go on the report: ``clipped`` (over 1% of
samples at full scale), ``noisy`` (SNR under 10 dB) and ``short`` (under 30 s
of speech). Confidence is high with no warnings, medium with one, low with more.

Frames are the VAD's 32 ms frames (the spec says 30 ms; 32 ms is what the
Silero model reads at 16 kHz).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from analysis.vad import FRAME, SpeechMap

MIN_SPEECH_RATIO = 0.10
MIN_SPEECH_S = 5.0
QUIET_DBFS = -45.0
CLIP_LEVEL = 0.99
CLIP_RATIO = 0.01
NOISY_DB = 10.0
SHORT_S = 30.0
MAX_SNR_DB = 60.0  # digital silence between words would otherwise give an endless SNR
_FLOOR = 1e-10


@dataclass
class Quality:
    confidence: str
    warnings: list[str] = field(default_factory=list)
    error: str | None = None  # no_speech or audio_too_quiet
    speech_ratio: float = 0.0
    speech_s: float = 0.0
    snr_db: float | None = None
    loudness_dbfs: float | None = None
    clipping_ratio: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """The ``quality`` object of the speech result (spec 6.13)."""
        return {"confidence": self.confidence, "warnings": list(self.warnings),
                "speech_ratio": self.speech_ratio, "speech_s": self.speech_s, "snr_db": self.snr_db,
                "loudness_dbfs": self.loudness_dbfs, "clipping_ratio": self.clipping_ratio}


def _db(value: float) -> float:
    return 10.0 * float(np.log10(max(value, _FLOOR)))


def frame_energies(samples: np.ndarray, frames: int) -> np.ndarray:
    audio = np.zeros(frames * FRAME, dtype=np.float32)
    n = min(len(samples), len(audio))
    audio[:n] = samples[:n]
    return np.mean(audio.reshape(frames, FRAME).astype(np.float64) ** 2, axis=1)


def check_quality(samples: np.ndarray, speech: SpeechMap) -> Quality:
    duration = len(samples) / 16_000 if len(samples) else 0.0
    mask = speech.mask
    energies = frame_energies(samples, len(mask))
    speech_s = round(min(speech.speech_s, duration), 2)
    ratio = round(speech_s / duration, 3) if duration else 0.0
    clipping = round(float(np.mean(np.abs(samples) > CLIP_LEVEL)) if len(samples) else 0.0, 4)
    q = Quality(confidence="low", speech_ratio=ratio, speech_s=speech_s, clipping_ratio=clipping)

    if ratio < MIN_SPEECH_RATIO or speech_s < MIN_SPEECH_S:
        q.error = "no_speech"
        return q

    speech_energy = energies[mask]
    q.loudness_dbfs = round(_db(float(np.mean(speech_energy))), 1)  # RMS of speech frames, in dBFS
    noise = energies[~mask]
    # The noise floor is the quiet end of the non-speech frames; with almost no
    # pauses, the quietest frames of the whole recording stand in for it.
    floor = np.percentile(noise, 20) if len(noise) >= 10 else np.percentile(energies, 5)
    q.snr_db = round(min(MAX_SNR_DB, _db(float(np.median(speech_energy))) - _db(float(floor))), 1)

    if q.loudness_dbfs < QUIET_DBFS:
        q.error = "audio_too_quiet"
        return q
    if clipping > CLIP_RATIO:
        q.warnings.append("clipped")
    if q.snr_db < NOISY_DB:
        q.warnings.append("noisy")
    if speech_s < SHORT_S:
        q.warnings.append("short")
    q.confidence = ("high", "medium")[len(q.warnings)] if len(q.warnings) < 2 else "low"
    return q
