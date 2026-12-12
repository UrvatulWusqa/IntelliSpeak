"""Runs one claimed analysis run end to end (spec 6.1 and 7).

Claim, heartbeat every 15 s, download the audio, run the pipeline, save the
transcript (before any metric, spec 6.4) and the result, then end the run.
Never raises: every outcome ends in ``end_run`` or leaves the run to the
watchdog. Logs carry ids, durations and error codes only (spec 9).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from analysis.jobs import AudioStore, JobClient, JobStoreError
from analysis.pipeline import FINAL_ERRORS, SAVE, PipelineError, run_pipeline, unavailable_result
from analysis.score import load_config
from analysis.transcribe import Transcriber
from analysis.vad import SileroVad

log = logging.getLogger("analysis.runner")
HEARTBEAT_S = 15.0


class RunCancelled(Exception):
    """The run is no longer ours (re-queued or failed by the watchdog, or the session was deleted)."""


class RunStopped(Exception):
    """The local worker is shutting down (Ctrl+C): the run goes back to the queue."""


class Heartbeat:
    def __init__(self, jobs: JobClient, run_id: str, interval_s: float = HEARTBEAT_S):
        self.jobs, self.run_id, self.interval_s = jobs, run_id, interval_s
        self.lost = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=f"heartbeat-{run_id[:8]}", daemon=True)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                if not self.jobs.heartbeat(self.run_id):
                    self.lost.set()
                    return
            except JobStoreError as exc:  # a missed beat is fine; the watchdog allows 2 minutes
                log.warning("heartbeat failed run=%s error=%s", self.run_id, exc)

    def __enter__(self) -> Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=2)


def run_claimed(run_id: str, runner: str, *, jobs: JobClient, store: AudioStore, transcriber: Transcriber,
                vad: SileroVad | None = None, heartbeat_s: float = HEARTBEAT_S) -> str:
    """Claims ``run_id`` and processes it. Returns the run's status afterwards,
    ``not_claimed`` when it was no longer queued, or ``cancelled``/``error``."""
    try:
        run = jobs.claim_run(run_id, runner)
    except JobStoreError as exc:
        log.error("claim failed run=%s error=%s", run_id, exc)
        return "error"
    if run is None:
        log.info("run not claimed run=%s", run_id)
        return "not_claimed"
    return process(run, jobs=jobs, store=store, transcriber=transcriber, vad=vad, heartbeat_s=heartbeat_s)


def claim_then_process(run_id: str, runner: str, *, jobs: JobClient,
                       load_parts: Callable[[], tuple[AudioStore, Transcriber, SileroVad | None]],
                       heartbeat_s: float = HEARTBEAT_S) -> str:
    """Like ``run_claimed``, but claims before ``load_parts`` (the VAD and the
    warm-up; the model itself loads inside the run). A cold Modal container
    takes the run as soon as it starts, so the watchdog never mistakes a slow
    start for a lost dispatch and spawns the run a second time."""
    try:
        run = jobs.claim_run(run_id, runner)
    except JobStoreError as exc:
        log.error("claim failed run=%s error=%s", run_id, exc)
        return "error"
    if run is None:
        log.info("run not claimed run=%s", run_id)
        return "not_claimed"
    started = time.perf_counter()
    try:
        store, transcriber, vad = load_parts()
    except Exception as exc:  # noqa: BLE001 - a retry may land on a healthy container
        log.error("setup failed run=%s type=%s", run_id, type(exc).__name__)
        return _fail(jobs, run_id, "internal_error", True, {}, started)
    return process(run, jobs=jobs, store=store, transcriber=transcriber, vad=vad, heartbeat_s=heartbeat_s)


def process(run: dict[str, Any], *, jobs: JobClient, store: AudioStore, transcriber: Transcriber,
            vad: SileroVad | None = None, heartbeat_s: float = HEARTBEAT_S,
            stop: threading.Event | None = None) -> str:
    """``stop`` (the local worker's Ctrl+C) is checked between steps: the step
    in hand finishes, then the run is released back to the queue (``released``)."""
    run_id, session_id, user_id = run["id"], run["session_id"], run["user_id"]
    started = time.perf_counter()
    log.info("run started run=%s session=%s attempt=%s", run_id, session_id, run.get("attempts"))

    with Heartbeat(jobs, run_id, heartbeat_s) as beat:
        def progress(value: int, label: str) -> None:
            if stop is not None and stop.is_set():
                raise RunStopped()
            if beat.lost.is_set() or not jobs.set_progress(run_id, value, label):
                raise RunCancelled()

        metrics: dict[str, int] = {}
        try:
            session = jobs.session_media(session_id)
            if not session.get("audio_key"):
                raise PipelineError("internal_error", "session has no audio")
            download = time.perf_counter()
            wav = store.download(session["audio_key"])
            metrics["download"] = round((time.perf_counter() - download) * 1000)

            context = jobs.coaching_context(user_id)
            outcome = run_pipeline(wav, transcriber, progress, vad=vad, context=context)
            metrics.update(outcome.metrics_ms)

            progress(SAVE.progress, SAVE.label)
            save = time.perf_counter()
            jobs.save_transcript(outcome.transcript.row(session_id, user_id))
            if outcome.result is not None:
                jobs.save_result({"session_id": session_id, "user_id": user_id, "module": "speech",
                                  "status": "completed", "score": outcome.result.get("score"),
                                  "metrics": outcome.result, "scoring_version": outcome.result["scoring_version"],
                                  "error_message": None})
            metrics["save"] = round((time.perf_counter() - save) * 1000)
            metrics["run_total"] = round((time.perf_counter() - started) * 1000)
            status = jobs.end_run(run_id, "done", metrics=metrics)
            log.info("run ended run=%s status=%s ms=%s quality=%s skipped=%s", run_id, status, metrics["run_total"],
                     outcome.quality.confidence, ",".join(outcome.skipped_steps))
            return status
        except RunCancelled:
            log.warning("run cancelled run=%s", run_id)
            return "cancelled"
        except RunStopped:
            return _release(jobs, run_id)
        except PipelineError as exc:
            metrics.update(exc.metrics_ms)
            if exc.code in FINAL_ERRORS:
                _save_unavailable(jobs, run_id, session_id, user_id, exc)
            return _fail(jobs, run_id, exc.code, exc.retryable, metrics, started)
        except JobStoreError as exc:
            log.error("store error run=%s error=%s", run_id, exc)
            return _fail(jobs, run_id, "internal_error", True, metrics, started)
        except Exception as exc:  # noqa: BLE001 - a runner must never die on one run
            log.exception("unexpected error run=%s type=%s", run_id, type(exc).__name__)
            return _fail(jobs, run_id, "internal_error", True, metrics, started)


def _save_unavailable(jobs: JobClient, run_id: str, session_id: str, user_id: str, exc: PipelineError) -> None:
    """Records why speech results are unavailable (spec 6.13), with the quality
    measures, so the report can say so. ``status = failed`` is the existing
    table's word for the contract's ``unavailable``."""
    try:
        jobs.save_result({"session_id": session_id, "user_id": user_id, "module": "speech", "status": "failed",
                          "score": None, "metrics": unavailable_result(exc.code, exc.quality),
                          "scoring_version": load_config()["version"], "error_message": exc.code})
    except JobStoreError as store_exc:
        log.error("unavailable result not saved run=%s error=%s", run_id, store_exc)


def _release(jobs: JobClient, run_id: str) -> str:
    try:
        released = jobs.release_run(run_id)
    except Exception as exc:  # noqa: BLE001 - the watchdog re-queues it after 2 minutes
        log.error("release failed run=%s error=%s", run_id, exc)
        return "error"
    log.info("run released run=%s released=%s", run_id, released)
    return "released" if released else "cancelled"


def _fail(jobs: JobClient, run_id: str, code: str, retryable: bool, metrics: dict[str, int], started: float) -> str:
    metrics["run_total"] = round((time.perf_counter() - started) * 1000)
    try:
        status = jobs.end_run(run_id, "failed", error=code, metrics=metrics, retryable=retryable)
    except Exception as exc:  # noqa: BLE001 - the watchdog will re-queue or fail it
        log.error("end_run failed run=%s error=%s", run_id, exc)
        return "error"
    log.info("run failed run=%s code=%s status=%s", run_id, code, status)
    return status
