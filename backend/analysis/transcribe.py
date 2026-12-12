"""CrisperWhisper transcription (spec 6.4).

The model is loaded once and kept (a warm Modal container or the local worker
reuses it). CrisperWhisper is imported only here, when a model is loaded, so the
rest of the package works without it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from analysis.audio import SAMPLE_RATE, duration_s
from analysis.transcript import Transcript


class TranscriptionError(RuntimeError):
    """The model could not be loaded or failed on this audio."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code  # model_unavailable or transcription_failed


@dataclass
class Transcriber:
    size: str = "turbo"  # small, medium, turbo or large
    backend: str = "ct2"
    device: str = "cuda"
    pad_s: float = 0.0  # silence added before the audio, taken off every time afterwards
    load_ms: int | None = None
    library_version: str | None = None
    _model: object | None = field(default=None, repr=False)

    @property
    def model_name(self) -> str:
        return f"crisperwhisper-{self.size}"

    @property
    def compute_type(self) -> str:
        return "float16" if self.device == "cuda" else "float32"

    def load(self) -> None:
        if self._model is not None:
            return
        started = time.perf_counter()
        try:
            import crisperwhisper

            self._model = crisperwhisper.CrisperWhisperModel(
                self.size, backend=self.backend, device=self.device, compute_type=self.compute_type)
            self.library_version = crisperwhisper.__version__
        except Exception as exc:  # noqa: BLE001 - any load failure means no model
            raise TranscriptionError("model_unavailable", f"{type(exc).__name__} while loading {self.size}") from exc
        self.load_ms = round((time.perf_counter() - started) * 1000)

    def transcribe(self, samples: np.ndarray) -> Transcript:
        self.load()
        audio = samples
        if self.pad_s > 0:
            audio = np.concatenate([np.zeros(round(self.pad_s * SAMPLE_RATE), dtype=np.float32), samples])
        try:
            result = self._model.transcribe(
                audio, sr=SAMPLE_RATE, language="en", mode="verbatim",
                word_timestamps=True, word_confidence=True)
        except Exception as exc:  # noqa: BLE001
            raise TranscriptionError("transcription_failed", f"{type(exc).__name__} during transcription") from exc
        return Transcript.from_words(
            result.words or [], text=result.text, model=self.model_name,
            model_version=self.library_version, duration_s=duration_s(samples), language="en",
            offset_s=round(self.pad_s * SAMPLE_RATE) / SAMPLE_RATE if self.pad_s > 0 else 0.0)
