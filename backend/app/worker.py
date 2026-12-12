"""The local analysis worker (spec 7, 7.1): ``python -m app.worker``.

The fallback for when the month's Modal allowance is used up, or for working
offline. Set ``ANALYSIS_RUNNER=local`` on the backend so uploads queue runs for
it instead of spawning Modal. The worker loads the model once, then polls
``claim_next_run('local', ['speech'])`` every 2 s and runs one session at a
time with the same ``analysis`` code as Modal (heartbeat every 15 s).

Ctrl+C finishes the step in hand, puts the run back in the queue (without
using up an attempt) and exits; a second Ctrl+C exits at once, and the
watchdog re-queues that run after 2 minutes.

Needs PyTorch's CUDA build and CrisperWhisper (see the README); it refuses to
start without a CUDA GPU unless ``ANALYSIS_DEVICE=cpu`` is set on purpose.
Logs carry ids, durations and error codes only (spec 9).
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
from collections.abc import Callable, Mapping
from typing import Any

from dotenv import dotenv_values

from analysis.config import AnalysisSettings, ConfigError
from analysis.jobs import AudioStore, JobClient, JobStoreError
from analysis.runner import HEARTBEAT_S, process
from app.core.config import ROOT_DIR

log = logging.getLogger("app.worker")

RUNNER = "local"
MODULES = ["speech"]
POLL_S = 2.0
ERROR_BACKOFF_S = 10.0  # Supabase unreachable: try again later, quietly
DEFAULT_BACKEND = "transformers"  # the CrisperWhisper backend that runs on Windows with PyTorch


class WorkerSetupError(RuntimeError):
    """The worker can't start; the message says what to install or set."""


def load_settings(environ: Mapping[str, str], env_files: tuple = ()) -> AnalysisSettings:
    """The repo's .env, then the real environment on top (like the backend)."""
    merged: dict[str, str] = {}
    for path in env_files:
        if path.exists():
            merged.update({k: v for k, v in dotenv_values(path).items() if v is not None})
    merged.update(environ)
    merged.setdefault("CRISPER_BACKEND", DEFAULT_BACKEND)
    settings = AnalysisSettings.from_env(merged)
    settings.require_database()
    settings.require_storage()
    return settings


def check_device(settings: AnalysisSettings, probe: Callable[[], bool | None] | None = None) -> None:
    """Refuses to start on the CPU by accident (spec 7.1)."""
    if settings.device == "cpu":
        log.warning("ANALYSIS_DEVICE=cpu: transcription will be several times slower than real time")
        return
    available = (probe or cuda_available)()
    if available is None:
        raise WorkerSetupError(
            "PyTorch is not installed. Install its CUDA build and CrisperWhisper first (README, "
            "'Local analysis worker'), or set ANALYSIS_DEVICE=cpu to run on the CPU on purpose.")
    if not available:
        raise WorkerSetupError(
            "No CUDA GPU is available to PyTorch (torch.cuda.is_available() is False). Install the CUDA "
            "build of PyTorch and a current NVIDIA driver, or set ANALYSIS_DEVICE=cpu on purpose.")


def cuda_available() -> bool | None:
    """None when PyTorch isn't installed at all."""
    try:
        import torch
    except ImportError:
        return None
    return bool(torch.cuda.is_available())


def serve(jobs: Any, store: Any, transcriber: Any, vad: Any, stop: threading.Event, *,
          poll_s: float = POLL_S, backoff_s: float = ERROR_BACKOFF_S, heartbeat_s: float = HEARTBEAT_S) -> int:
    """Claims and processes runs until ``stop`` is set. Returns the number of runs processed."""
    processed, store_down = 0, False
    while not stop.is_set():
        try:
            run = jobs.claim_next_run(RUNNER, MODULES)
        except JobStoreError as exc:
            if not store_down:
                log.warning("claim failed, retrying every %ss error=%s", backoff_s, exc)
            store_down = True
            stop.wait(backoff_s)
            continue
        if store_down:
            log.info("claims working again")
            store_down = False
        if run is None:
            stop.wait(poll_s)
            continue
        status = process(run, jobs=jobs, store=store, transcriber=transcriber, vad=vad,
                         heartbeat_s=heartbeat_s, stop=stop)
        processed += 1
        log.info("worker run finished run=%s status=%s", run["id"], status)
    return processed


def install_stop_handler(stop: threading.Event) -> None:
    """First Ctrl+C: stop after the current step. Second: exit at once."""
    def handler(signum, frame):  # noqa: ARG001
        if stop.is_set():
            raise KeyboardInterrupt
        log.info("stopping after the current step (Ctrl+C again to quit now)")
        stop.set()

    signal.signal(signal.SIGINT, handler)
    if hasattr(signal, "SIGBREAK"):  # Ctrl+Break on Windows
        signal.signal(signal.SIGBREAK, handler)


def build(settings: AnalysisSettings):
    from analysis.hesitations import warm_up
    from analysis.transcribe import Transcriber
    from analysis.vad import SileroVad

    warm_up()
    transcriber = Transcriber(settings.crisper_model, settings.crisper_backend, settings.device)
    transcriber.load()  # once, kept on the GPU for every run
    log.info("model ready model=%s backend=%s device=%s load_ms=%s", transcriber.model_name,
             settings.crisper_backend, settings.device, transcriber.load_ms)
    return JobClient.from_settings(settings), AudioStore(settings), transcriber, SileroVad()


def main(argv: list[str] | None = None) -> int:
    import os

    parser = argparse.ArgumentParser(prog="python -m app.worker", description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="check the settings and GPU, then exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    try:
        settings = load_settings(os.environ, (ROOT_DIR / ".env", ROOT_DIR / "backend" / ".env"))
        check_device(settings)
    except (ConfigError, WorkerSetupError) as exc:
        log.error("%s", exc)
        return 2
    if args.check:
        log.info("ready: model=%s backend=%s device=%s", settings.crisper_model, settings.crisper_backend,
                 settings.device)
        return 0

    from analysis.transcribe import TranscriptionError
    from analysis.vad import VadUnavailable

    try:
        jobs, store, transcriber, vad = build(settings)
    except (TranscriptionError, VadUnavailable) as exc:
        log.error("could not load the models: %s", exc)
        return 2
    stop = threading.Event()
    install_stop_handler(stop)
    log.info("polling for %s runs every %ss", ",".join(MODULES), POLL_S)
    try:
        processed = serve(jobs, store, transcriber, vad, stop)
    except KeyboardInterrupt:
        log.warning("stopped at once; the watchdog re-queues an unfinished run after 2 minutes")
        return 130
    finally:
        jobs.close()
    log.info("worker stopped runs=%s", processed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
