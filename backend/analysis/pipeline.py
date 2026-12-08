"""The speech pipeline's steps and progress (spec 6.1).

Steps: audio loading, the quality check (6.3), transcription (6.4), the speech
measures (6.5 to 6.7, 6.9), pitch and loudness (6.8), then scoring and feedback
(6.10 to 6.12), which builds the speech result (6.13).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from analysis import result as speech_result
from analysis import voice
from analysis.audio import SAMPLE_RATE, AudioFormatError, load_wav
from analysis.feedback import Context
from analysis.hesitations import Voicing
from analysis.measure import measure
from analysis.quality import Quality, check_quality
from analysis.transcribe import Transcriber, TranscriptionError
from analysis.transcript import Transcript
from analysis.vad import SileroVad, SpeechMap, VadUnavailable, default_vad

log = logging.getLogger("analysis.pipeline")


@dataclass(frozen=True)
class Step:
    key: str
    progress: int
    label: str
    built: bool


STEPS = (
    Step("prepare", 10, "Preparing audio", True),
    Step("quality", 15, "Checking audio quality", True),     # 6.3
    Step("transcribe", 20, "Transcribing speech", True),     # 6.4 (20 to 60)
    Step("measure", 65, "Measuring pace and pauses", True),  # 6.5 to 6.7, 6.9
    Step("voice", 75, "Analysing your voice", True),         # 6.8
    Step("score", 85, "Scoring", True),                      # 6.10 to 6.13
)
SAVE = Step("save", 95, "Saving results", True)
WAITING = (5, "Waiting to start")
TRANSCRIBE_END = 60

# Errors a retry cannot change (spec 7: not re-queued); the result says why
# speech results are unavailable.
FINAL_ERRORS = frozenset({"no_speech", "audio_too_quiet"})

Progress = Callable[[int, str], None]


class PipelineError(Exception):
    def __init__(self, code: str, message: str = "", quality: Quality | None = None):
        super().__init__(message or code)
        self.code = code
        self.quality = quality
        self.metrics_ms: dict[str, int] = {}  # timings of the steps that ran before the error

    @property
    def retryable(self) -> bool:
        return self.code not in FINAL_ERRORS


@dataclass
class PipelineResult:
    transcript: Transcript
    quality: Quality
    speech: SpeechMap
    measures: dict[str, Any] | None = None  # analysis.measure output (6.5 to 6.7, 6.9)
    voice: dict[str, Any] | None = None  # analysis.voice.as_measures output (6.8)
    result: dict[str, Any] | None = None  # the speech-result-1 contract (6.13)
    metrics_ms: dict[str, int] = field(default_factory=dict)
    skipped_steps: list[str] = field(default_factory=list)


class TranscribeTicker:
    """Moves progress from 20 towards 58 while the model runs (spec 6.1:
    "progress moves with transcribed time"). CrisperWhisper has no progress
    callback and its long-form continuation needs the whole clip, so the
    position is estimated from the audio length and turbo's measured speed
    (about 0.03 s per second of audio on a T4, docs/module-4/benchmark-results.md)."""

    def __init__(self, progress: Progress, label: str, audio_s: float, *, rtf: float = 0.03,
                 start: int = 20, end: int = TRANSCRIBE_END - 2, interval_s: float = 2.0):
        self.progress, self.label = progress, label
        self.expected_s = max(2.0, audio_s * rtf)
        self.start, self.end, self.interval_s = start, end, interval_s
        self.error: BaseException | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="transcribe-progress", daemon=True)

    def _loop(self) -> None:
        began, last = time.perf_counter(), self.start
        while not self._stop.wait(self.interval_s):
            share = min(1.0, (time.perf_counter() - began) / self.expected_s)
            value = self.start + round((self.end - self.start) * share)
            if value <= last:
                continue
            try:
                self.progress(value, self.label)
            except BaseException as exc:  # noqa: BLE001 - re-raised on the main thread
                self.error = exc
                return
            last = value

    def __enter__(self) -> TranscribeTicker:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def run_pipeline(wav: bytes, transcriber: Transcriber, progress: Progress, *,
                 vad: SileroVad | None = None, voicing: Voicing | None = None,
                 context: Context | None = None, ticker_interval_s: float = 2.0) -> PipelineResult:
    """``context``: the user's level and settings for the recommendations.
    ``voicing`` replaces pYIN in the hesitation check (tests)."""
    metrics: dict[str, int] = {}
    skipped: list[str] = []
    total = time.perf_counter()
    state: dict[str, Any] = {"voicing": voicing, "context": context}
    try:
        _run_steps(wav, transcriber, progress, vad, ticker_interval_s, metrics, skipped, state)
    except PipelineError as exc:
        exc.metrics_ms = dict(metrics)
        raise
    metrics["total"] = _ms(total)
    return PipelineResult(transcript=state["transcript"], quality=state["quality"], speech=state["speech"],
                          measures=state.get("measures"), voice=state.get("voice"), result=state.get("result"),
                          metrics_ms=metrics, skipped_steps=skipped)


def _run_steps(wav: bytes, transcriber: Transcriber, progress: Progress, vad: SileroVad | None,
               ticker_interval_s: float, metrics: dict[str, int], skipped: list[str], state: dict[str, Any]) -> None:
    samples = np.zeros(0, dtype=np.float32)
    quality: Quality | None = None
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
        elif step.key == "quality":
            try:
                state["speech"] = (vad or default_vad()).speech(samples)
            except VadUnavailable as exc:
                raise PipelineError("internal_error", str(exc)) from exc
            quality = state["quality"] = check_quality(samples, state["speech"])
            log.info("quality confidence=%s warnings=%s speech_s=%s error=%s", quality.confidence,
                     ",".join(quality.warnings) or "-", quality.speech_s, quality.error or "-")
            if quality.error:
                metrics[step.key] = _ms(started)
                raise PipelineError(quality.error, quality.error, quality)
        elif step.key == "transcribe":
            try:
                if transcriber.load_ms is None:  # a cold container: time the load separately
                    transcriber.load()
                    metrics["model_load"] = transcriber.load_ms or 0
                    started = time.perf_counter()
                with TranscribeTicker(progress, step.label, len(samples) / SAMPLE_RATE,
                                      interval_s=ticker_interval_s) as ticker:
                    transcript = state["transcript"] = transcriber.transcribe(samples)
            except TranscriptionError as exc:
                raise PipelineError(exc.code, str(exc), quality) from exc
            if ticker.error is not None:
                raise ticker.error
            if not transcript.words:
                raise PipelineError("no_speech", "no words transcribed", quality)
            progress(TRANSCRIBE_END, step.label)
        elif step.key == "measure":
            m = state["measures"] = measure(state["transcript"], samples, state["speech"], state["voicing"])
            log.info("measure wpm=%s fillers=%s certain=%s repeats=%s pauses=%s hesitations=%s",
                     m["metrics"]["avg_wpm"]["value"], m["metrics"]["fillers_total"]["value"],
                     m["metrics"]["fillers_certain"]["value"], m["metrics"]["repeats"]["value"],
                     m["metrics"]["pauses"]["value"], m["metrics"]["hesitations"]["value"])
        elif step.key == "voice":
            v = state["voice"] = voice.as_measures(voice.analyse(samples, state["speech"]))
            log.info("voice pitch_hz=%s pitch_st=%s loudness_db=%s voiced_frames=%s",
                     v["metrics"]["pitch_variation"]["value"], v["metrics"]["pitch_range"]["value"],
                     v["metrics"]["loudness_variation"]["value"], v["voiced_frames"])
        elif step.key == "score":
            r = state["result"] = speech_result.build(state["transcript"], quality, state["measures"],
                                                      state["voice"], state["context"])
            log.info("score score=%s subscores=%s observations=%s recommendations=%s", r["score"],
                     ",".join(f"{k}:{v}" for k, v in r["subscores"].items()), len(r["observations"]),
                     len(r["recommendations"]))
        metrics[step.key] = _ms(started)


def unavailable_result(code: str, quality: Quality | None) -> dict[str, Any]:
    """The speech result when speech can't be analysed (spec 6.13: only schema,
    status, unavailable_reason and quality are filled; score is null)."""
    return {"schema": speech_result.SCHEMA, "status": "unavailable", "unavailable_reason": code,
            "quality": quality.to_dict() if quality else None}
