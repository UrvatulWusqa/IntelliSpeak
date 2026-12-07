"""Audio loading (spec 6.3, first step).

The browser uploads 16 kHz mono 16-bit PCM WAV (spec 6.2); anything else is
refused rather than resampled, so a format bug in the browser shows up.
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import soundfile as sf

SAMPLE_RATE = 16_000


class AudioFormatError(ValueError):
    """The audio is not a readable 16 kHz mono WAV."""


def load_wav(source: str | Path | bytes) -> np.ndarray:
    """Returns the samples as float32 in [-1, 1]."""
    try:
        handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
        samples, rate = sf.read(handle, dtype="float32", always_2d=True)
    except (sf.LibsndfileError, RuntimeError, TypeError) as exc:
        raise AudioFormatError("not a readable WAV file") from exc
    if rate != SAMPLE_RATE:
        raise AudioFormatError(f"expected {SAMPLE_RATE} Hz, got {rate} Hz")
    if samples.shape[1] != 1:
        raise AudioFormatError(f"expected mono, got {samples.shape[1]} channels")
    return np.ascontiguousarray(samples[:, 0])


def duration_s(samples: np.ndarray) -> float:
    return round(len(samples) / SAMPLE_RATE, 2)
