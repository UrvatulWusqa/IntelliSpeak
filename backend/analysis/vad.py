"""Voice activity detection with Silero VAD (spec 6.3), through onnxruntime.

The ONNX model (MIT licence, from the silero-vad 6.3 wheel) is fetched at image
build time by ``analysis/dev/fetch_models.py --vad``; torch is not needed. The
model reads 512-sample frames (32 ms at 16 kHz) with the previous frame's last
64 samples as context, and carries a recurrent state between frames, as the
library's own OnnxWrapper does.

``SILERO_VAD_PATH`` points at the model; the default is the image's
``/models/vad/silero_vad.onnx``, then ``analysis/dev/models/silero_vad.onnx``
for laptop runs and tests.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from analysis.audio import SAMPLE_RATE

FRAME = 512
CONTEXT = 64
FRAME_S = FRAME / SAMPLE_RATE  # 0.032 s
IMAGE_MODEL = Path("/models/vad/silero_vad.onnx")
DEV_MODEL = Path(__file__).resolve().parent / "dev" / "models" / "silero_vad.onnx"

# Thresholds as in Silero's get_speech_timestamps: speech starts at 0.5 and ends
# below 0.35; runs under 250 ms are dropped, gaps under 100 ms are bridged, and
# each region is widened by one frame (about 30 ms) on each side.
ON, OFF = 0.5, 0.35
MIN_SPEECH_FRAMES = 8
MIN_SILENCE_FRAMES = 3
PAD_FRAMES = 1


class VadUnavailable(RuntimeError):
    """The VAD model file is missing or can't be loaded."""


def model_path() -> Path:
    configured = os.environ.get("SILERO_VAD_PATH", "").strip()
    if configured:
        return Path(configured)
    return IMAGE_MODEL if IMAGE_MODEL.exists() else DEV_MODEL


@dataclass(frozen=True)
class SpeechMap:
    """Per-frame speech probabilities and the speech mask derived from them."""

    probs: np.ndarray
    mask: np.ndarray

    @property
    def speech_s(self) -> float:
        return float(self.mask.sum()) * FRAME_S

    def regions(self) -> list[tuple[float, float]]:
        """Speech regions as (start, end) seconds."""
        out: list[tuple[float, float]] = []
        edges = np.diff(np.concatenate([[0], self.mask.astype(np.int8), [0]]))
        for start, end in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
            out.append((round(start * FRAME_S, 3), round(end * FRAME_S, 3)))
        return out


def _runs(mask: np.ndarray, value: bool) -> list[tuple[int, int]]:
    edges = np.diff(np.concatenate([[False], mask == value, [False]]).astype(np.int8))
    return list(zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)))


def speech_mask(probs: np.ndarray) -> np.ndarray:
    """Hysteresis on the probabilities, then the minimum lengths and padding."""
    mask = np.zeros(len(probs), dtype=bool)
    on = False
    for i, p in enumerate(probs):
        if not on and p >= ON:
            on = True
        elif on and p < OFF:
            on = False
        mask[i] = on
    for start, end in _runs(mask, False):  # bridge short gaps between speech
        if start > 0 and end < len(mask) and end - start < MIN_SILENCE_FRAMES:
            mask[start:end] = True
    for start, end in _runs(mask, True):  # drop blips
        if end - start < MIN_SPEECH_FRAMES:
            mask[start:end] = False
    padded = mask.copy()
    for start, end in _runs(mask, True):
        padded[max(0, start - PAD_FRAMES):min(len(mask), end + PAD_FRAMES)] = True
    return padded


class SileroVad:
    def __init__(self, path: str | Path | None = None):
        path = Path(path) if path else model_path()
        try:
            import onnxruntime

            opts = onnxruntime.SessionOptions()
            opts.inter_op_num_threads = 1
            opts.intra_op_num_threads = 1
            self._session = onnxruntime.InferenceSession(
                str(path), sess_options=opts, providers=["CPUExecutionProvider"])
        except Exception as exc:  # noqa: BLE001 - missing file, missing package or a bad model
            raise VadUnavailable(f"{type(exc).__name__} loading the VAD model") from exc

    def probabilities(self, samples: np.ndarray) -> np.ndarray:
        """One speech probability per 32 ms frame (the last frame zero-padded)."""
        n = int(np.ceil(len(samples) / FRAME))
        audio = np.zeros(n * FRAME, dtype=np.float32)
        audio[:len(samples)] = samples
        state = np.zeros((2, 1, 128), dtype=np.float32)
        context = np.zeros((1, CONTEXT), dtype=np.float32)
        sr = np.array(SAMPLE_RATE, dtype=np.int64)
        probs = np.empty(n, dtype=np.float32)
        for i in range(n):
            x = np.concatenate([context, audio[None, i * FRAME:(i + 1) * FRAME]], axis=1)
            out, state = self._session.run(None, {"input": x, "state": state, "sr": sr})
            probs[i] = out[0, 0]
            context = x[:, -CONTEXT:]
        return probs

    def speech(self, samples: np.ndarray) -> SpeechMap:
        probs = self.probabilities(samples)
        return SpeechMap(probs=probs, mask=speech_mask(probs))


@lru_cache(maxsize=1)
def default_vad() -> SileroVad:
    """Loaded once per process (a warm container or the local worker keeps it)."""
    return SileroVad()
