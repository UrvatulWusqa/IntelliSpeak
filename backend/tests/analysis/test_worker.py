"""The local worker (spec 7.1): settings, the GPU check, polling, and Ctrl+C putting the run back."""

import json
import threading

import httpx
import pytest

from analysis.config import ConfigError
from analysis.jobs import JobClient, JobStoreError
from analysis.runner import process
from app import worker
from tests.analysis.test_runner_and_jobs import RUN, FakeJobs, FakeStore, FakeTranscriber, FakeVad

ENV = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "sb_secret_x",
       "R2_ACCOUNT_ID": "acct", "R2_ACCESS_KEY_ID": "id", "R2_SECRET_ACCESS_KEY": "secret"}


class QueueJobs(FakeJobs):
    """claim_next_run hands out the given replies in order, then stops the worker."""

    def __init__(self, replies, stop, **kw):
        super().__init__(**kw)
        self.replies, self.stop, self.released = list(replies), stop, []

    def claim_next_run(self, runner, modules):
        self.calls.append(("claim_next", runner, tuple(modules)))
        if not self.replies:
            self.stop.set()
            return None
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def release_run(self, run_id):
        self.released.append(run_id)
        return True


def serve(jobs, stop, **kw):
    return worker.serve(jobs, FakeStore(), kw.pop("transcriber", FakeTranscriber()), FakeVad(), stop,
                        poll_s=0, backoff_s=0, heartbeat_s=60)


# -- settings and GPU ---------------------------------------------------------------------

def test_settings_come_from_the_env_file_with_the_real_environment_on_top(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("SUPABASE_URL=https://file.supabase.co\nCRISPER_MODEL=medium\n", encoding="utf-8")
    settings = worker.load_settings({**ENV, "CRISPER_MODEL": "turbo"}, (env_file, tmp_path / "missing.env"))
    assert settings.supabase_url == "https://example.supabase.co"  # the environment wins
    assert (settings.crisper_model, settings.crisper_backend, settings.device) == ("turbo", "transformers", "cuda")


def test_settings_need_the_database_and_storage():
    with pytest.raises(ConfigError, match="SUPABASE"):
        worker.load_settings({})
    with pytest.raises(ConfigError, match="R2_"):
        worker.load_settings({k: v for k, v in ENV.items() if not k.startswith("R2")})


def test_no_cuda_refuses_to_start_unless_the_cpu_is_chosen():
    gpu = worker.load_settings(ENV)
    with pytest.raises(worker.WorkerSetupError, match="not installed"):
        worker.check_device(gpu, probe=lambda: None)
    with pytest.raises(worker.WorkerSetupError, match="is_available"):
        worker.check_device(gpu, probe=lambda: False)
    worker.check_device(gpu, probe=lambda: True)
    worker.check_device(worker.load_settings({**ENV, "ANALYSIS_DEVICE": "cpu"}), probe=lambda: False)


def test_check_mode_reports_a_missing_gpu_with_exit_code_2(monkeypatch):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("ANALYSIS_DEVICE", raising=False)
    monkeypatch.setattr(worker, "cuda_available", lambda: None)
    assert worker.main(["--check"]) == 2
    monkeypatch.setattr(worker, "cuda_available", lambda: True)
    assert worker.main(["--check"]) == 0


# -- polling ------------------------------------------------------------------------------

def test_the_worker_polls_for_local_speech_runs_and_processes_each():
    stop = threading.Event()
    jobs = QueueJobs([None, dict(RUN), None, dict(RUN, id="run-2")], stop)
    assert serve(jobs, stop) == 2
    claims = [c for c in jobs.calls if c[0] == "claim_next"]
    assert claims[0] == ("claim_next", "local", ("speech",)) and len(claims) == 5
    assert [c[1] for c in jobs.calls if c[0] == "end"] == ["done", "done"]


def test_an_unreachable_database_is_retried_and_logged_once(caplog):
    stop = threading.Event()
    jobs = QueueJobs([JobStoreError("down"), JobStoreError("down"), dict(RUN)], stop)
    with caplog.at_level("INFO", logger="app.worker"):
        assert serve(jobs, stop) == 1
    messages = [r.getMessage() for r in caplog.records]
    assert sum(m.startswith("claim failed") for m in messages) == 1 and "claims working again" in messages


# -- Ctrl+C ---------------------------------------------------------------------------------

class StopDuringTranscription(FakeTranscriber):
    """Ctrl+C arrives while the model is transcribing: that step finishes, nothing after it runs."""

    def __init__(self, stop):
        super().__init__()
        self.stop = stop

    def transcribe(self, samples):
        self.stop.set()
        return super().transcribe(samples)


def test_stopping_finishes_the_step_then_puts_the_run_back():
    stop = threading.Event()
    jobs = QueueJobs([dict(RUN)], stop)
    transcriber = StopDuringTranscription(stop)
    assert worker.serve(jobs, FakeStore(), transcriber, FakeVad(), stop, poll_s=0, backoff_s=0, heartbeat_s=60) == 1
    assert transcriber.calls == 1 and jobs.released == ["run-1"]
    assert not {"transcript", "result", "end"} & set(jobs.kinds())
    progress = [c[1] for c in jobs.calls if c[0] == "progress"]
    assert progress[-1] == 20  # transcription was the last step started


def test_process_reports_released_or_an_error_when_release_fails():
    stop = threading.Event()
    stop.set()
    jobs = QueueJobs([], stop)
    assert process(dict(RUN), jobs=jobs, store=FakeStore(), transcriber=FakeTranscriber(), vad=FakeVad(),
                   heartbeat_s=60, stop=stop) == "released"

    class Broken(QueueJobs):
        def release_run(self, run_id):
            raise JobStoreError("down")

    assert process(dict(RUN), jobs=Broken([], stop), store=FakeStore(), transcriber=FakeTranscriber(),
                   vad=FakeVad(), heartbeat_s=60, stop=stop) == "error"


def test_a_first_ctrl_c_asks_to_stop_and_a_second_quits(monkeypatch):
    handlers = {}
    monkeypatch.setattr(worker.signal, "signal", lambda sig, fn: handlers.__setitem__(sig, fn))
    stop = threading.Event()
    worker.install_stop_handler(stop)
    handler = handlers[worker.signal.SIGINT]
    handler(worker.signal.SIGINT, None)
    assert stop.is_set()
    with pytest.raises(KeyboardInterrupt):
        handler(worker.signal.SIGINT, None)


def test_release_run_calls_the_job_function():
    seen = []

    def handler(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=True)

    client = JobClient("https://example.supabase.co", "sb_secret_x", httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.release_run("run-1") is True
    assert seen == [("/rest/v1/rpc/release_run", {"p_id": "run-1"})]
