"""The speech pipeline's steps and progress (spec 6.1).

Phase 1 runs audio loading and transcription. The later steps (quality check,
pace and pauses, voice, scoring) are listed with their progress values so the
job flow is complete, and report "not built yet" until their phases.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from analysis.audio import AudioFormatError, load_wav
from analysis.transcribe import Transcriber, TranscriptionError
from analysis.transcript import Transcript


@dataclass(frozen=True)
class Step:
    key: str
    progress: int
    label: str
    built: bool


STEPS = (
    Step("prepare", 10, "Preparing audio", True),
    Step("quality", 15, "Checking audio quality", False),   # 6.3, Phase 3
    Step("transcribe", 20, "Transcribing speech", True),    # 6.4 (20 to 60)
    Step("measure", 65, "Measuring pace and pauses", False),  # 6.5 to 6.7
    Step("voice", 75, "Analysing your voice", False),        # 6.8
    Step("score", 85, "Scoring", False),                     # 6.9 to 6.12
)
SAVE = Step("save", 95, "Saving results", True)
WAITING = (5, "Waiting to start")

# Errors a retry cannot change (spec 7: not re-queued).
FINAL_ERRORS = frozenset({"no_speech", "audio_too_quiet"})

Progress = Callable[[int, str], None]


class PipelineError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code

    @property
    def retryable(self) -> bool:
        return self.code not in FINAL_ERRORS


@dataclass
class PipelineResult:
    transcript: Transcript
    result: dict[str, Any] | None = None  # the speech-result-1 contract (6.13), from Phase 4
    metrics_ms: dict[str, int] = field(default_factory=dict)
    skipped_steps: list[str] = field(default_factory=list)


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def run_pipeline(wav: bytes, transcriber: Transcriber, progress: Progress) -> PipelineResult:
    metrics: dict[str, int] = {}
    skipped: list[str] = []
    total = time.perf_counter()
    transcript: Transcript | None = None

    for step in STEPS:
        progress(step.progress, step.label)
        if not step.built:
            skipped.append(step.key)
            continue
        started = time.perf_counter()
        if step.key == "prepare":
            try:
                samples = load_wav(wav)
            except AudioFormatError as exc:
                raise PipelineError("internal_error", "audio is not 16 kHz mono WAV") from exc
            if len(samples) == 0:
                raise PipelineError("no_speech", "empty audio")
        elif step.key == "transcribe":
            try:
                if transcriber.load_ms is None:  # a cold container: time the load separately
                    transcriber.load()
                    metrics["model_load"] = transcriber.load_ms or 0
                    started = time.perf_counter()
                transcript = transcriber.transcribe(samples)
            except TranscriptionError as exc:
                raise PipelineError(exc.code, str(exc)) from exc
            if not transcript.words:
                raise PipelineError("no_speech", "no words transcribed")
            progress(60, step.label)
        metrics[step.key] = _ms(started)

    metrics["total"] = _ms(total)
    assert transcript is not None
    return PipelineResult(transcript=transcript, metrics_ms=metrics, skipped_steps=skipped)
