"""The job client (PostgREST calls) and the runner's flow (spec 6.1 and 7)."""

import io
import json

import httpx
import numpy as np
import pytest
import soundfile as sf

from analysis.feedback import Context
from analysis.jobs import AudioStore, JobClient, JobStoreError, service_headers
from analysis.pipeline import STEPS, run_pipeline
from analysis.runner import run_claimed
from analysis.transcribe import TranscriptionError
from analysis.transcript import Transcript
from analysis.vad import SpeechMap

RUN = {"id": "run-1", "session_id": "ses-1", "user_id": "usr-1", "attempts": 1, "status": "running"}


def wav(seconds=8.0, level=0.1):
    t = np.arange(int(seconds * 16_000)) / 16_000
    buf = io.BytesIO()
    sf.write(buf, (level * np.sin(2 * np.pi * 200 * t)).astype(np.float32), 16_000, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class FakeVad:
    """Speech everywhere (or nowhere), so runner tests don't depend on the model."""

    def __init__(self, speech=True):
        self.speech_everywhere = speech

    def speech(self, samples):
        frames = int(np.ceil(len(samples) / 512))
        mask = np.full(frames, self.speech_everywhere)
        return SpeechMap(probs=mask.astype(np.float32), mask=mask)


def transcript(words=("Hello", "world.")):
    entries = [{"w": w, "s": i * 0.5, "e": i * 0.5 + 0.4, "p": 0.9, "kind": "word"} for i, w in enumerate(words)]
    return Transcript(model="crisperwhisper-medium", model_version="2.1.0", language="en", duration_s=1.0,
                      text=" ".join(words), words=entries)


class FakeTranscriber:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.load_ms, self.calls = result or transcript(), error, None, 0

    def load(self):
        if isinstance(self.error, TranscriptionError) and self.error.code == "model_unavailable":
            raise self.error
        self.load_ms = 1234

    def transcribe(self, samples):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


class FakeJobs:
    def __init__(self, claim=RUN, progress_ok=True, end_error=None):
        self.claim, self.progress_ok, self.end_error = claim, progress_ok, end_error
        self.calls = []
        self.results = []

    def claim_run(self, run_id, runner):
        self.calls.append(("claim", run_id, runner))
        return self.claim

    def heartbeat(self, run_id):
        return True

    def set_progress(self, run_id, progress, label):
        self.calls.append(("progress", progress, label))
        return self.progress_ok

    def coaching_context(self, user_id):
        self.calls.append(("context", user_id))
        return Context(skill_level="advanced", concise_cues=False)

    def session_media(self, session_id):
        return {"id": session_id, "user_id": "usr-1", "audio_key": "usr-1/ses-1/audio.wav", "media_status": "audio_ready"}

    def save_transcript(self, row):
        self.calls.append(("transcript", row["session_id"], len(row["words"])))

    def save_result(self, row):
        self.calls.append(("result", row["module"]))
        self.results.append(row)

    def end_run(self, run_id, status, *, error=None, metrics=None, retryable=True):
        self.calls.append(("end", status, error, retryable, sorted(metrics or {})))
        if self.end_error:
            raise self.end_error
        if status == "failed" and retryable:
            return "queued"
        return status

    def kinds(self):
        return [c[0] for c in self.calls]


class FakeStore:
    def __init__(self, data=None, error=None):
        self.data, self.error = data if data is not None else wav(), error

    def download(self, key):
        if self.error:
            raise self.error
        return self.data


def run(jobs, store=None, transcriber=None, vad=None):
    return run_claimed("run-1", "modal", jobs=jobs, store=store or FakeStore(),
                       transcriber=transcriber or FakeTranscriber(), vad=vad or FakeVad(), heartbeat_s=60)


# -- runner -------------------------------------------------------------------------

def test_a_run_reports_progress_saves_the_transcript_then_ends_done():
    jobs = FakeJobs()
    assert run(jobs) == "done"
    progress = [c[1] for c in jobs.calls if c[0] == "progress"]
    assert progress == [10, 15, 20, 60, 65, 75, 85, 95]
    assert jobs.kinds()[-3:] == ["transcript", "result", "end"]  # the transcript before the result (6.4)
    assert ("transcript", "ses-1", 2) in jobs.calls and ("context", "usr-1") in jobs.calls
    end = jobs.calls[-1]
    assert end[:4] == ("end", "done", None, True)
    assert {"download", "prepare", "quality", "transcribe", "model_load", "measure", "voice", "score", "save",
            "total", "run_total"} <= set(end[4])
    row = jobs.results[-1]
    assert (row["module"], row["status"], row["scoring_version"]) == ("speech", "completed", "speech-v1.1")
    assert row["score"] == row["metrics"]["score"] and row["metrics"]["schema"] == "speech-result-1"
    assert all(r["text"] == r["text_long"] for r in row["metrics"]["recommendations"])  # concise cues off


def test_a_run_that_is_no_longer_queued_is_left_alone():
    jobs = FakeJobs(claim=None)
    assert run(jobs) == "not_claimed"
    assert jobs.kinds() == ["claim"]


def test_no_words_is_no_speech_and_is_not_retried():
    jobs = FakeJobs()
    assert run(jobs, transcriber=FakeTranscriber(result=transcript(words=()))) == "failed"
    assert jobs.calls[-1][:4] == ("end", "failed", "no_speech", False)
    assert "transcript" not in jobs.kinds()
    assert jobs.results[-1]["metrics"]["unavailable_reason"] == "no_speech"


def test_the_quality_check_stops_a_silent_recording_before_transcription():
    jobs, model = FakeJobs(), FakeTranscriber()
    assert run(jobs, transcriber=model, vad=FakeVad(speech=False)) == "failed"
    assert model.calls == 0  # no GPU time spent
    assert jobs.calls[-1][:4] == ("end", "failed", "no_speech", False)
    row = jobs.results[-1]
    assert row["status"] == "failed" and row["score"] is None and row["error_message"] == "no_speech"
    assert row["metrics"]["schema"] == "speech-result-1"
    assert row["metrics"]["status"] == "unavailable"
    assert row["metrics"]["quality"]["speech_ratio"] == 0.0
    assert [c[1] for c in jobs.calls if c[0] == "progress"] == [10, 15]
    assert {"download", "prepare", "quality", "run_total"} <= set(jobs.calls[-1][4])  # timings of the steps that ran


def test_a_quiet_recording_is_audio_too_quiet_and_not_retried():
    jobs = FakeJobs()
    assert run(jobs, store=FakeStore(data=wav(level=0.004))) == "failed"
    assert jobs.calls[-1][:4] == ("end", "failed", "audio_too_quiet", False)
    assert jobs.results[-1]["metrics"]["quality"]["loudness_dbfs"] < -45


class SlowTranscriber(FakeTranscriber):
    def transcribe(self, samples):
        import time

        time.sleep(0.35)
        return super().transcribe(samples)


def test_progress_moves_while_transcribing():
    seen = []
    run_pipeline(wav(seconds=6), SlowTranscriber(), lambda p, label: seen.append(p), vad=FakeVad(),
                 ticker_interval_s=0.05)
    during = [p for p in seen if 20 < p < 60]
    assert during and during == sorted(during) and max(during) <= 58


def test_a_run_taken_back_during_transcription_stops():
    class Jobs(FakeJobs):
        def set_progress(self, run_id, progress, label):
            super().set_progress(run_id, progress, label)
            return progress <= 20  # taken back once transcription is under way

    jobs = Jobs()
    assert run_claimed("run-1", "modal", jobs=jobs, store=FakeStore(), transcriber=SlowTranscriber(), vad=FakeVad(),
                       heartbeat_s=60) == "cancelled"
    assert "end" not in jobs.kinds() and "transcript" not in jobs.kinds()


@pytest.mark.parametrize("code", ["transcription_failed", "model_unavailable"])
def test_model_errors_are_retried(code):
    jobs = FakeJobs()
    assert run(jobs, transcriber=FakeTranscriber(error=TranscriptionError(code, "x"))) == "queued"
    assert jobs.calls[-1][:4] == ("end", "failed", code, True)


def test_storage_and_unexpected_errors_are_internal_and_retried():
    jobs = FakeJobs()
    assert run(jobs, store=FakeStore(error=JobStoreError("audio download failed"))) == "queued"
    assert jobs.calls[-1][:4] == ("end", "failed", "internal_error", True)
    jobs = FakeJobs()
    assert run(jobs, store=FakeStore(data=b"garbage")) == "queued"
    assert jobs.calls[-1][2] == "internal_error"


def test_a_run_taken_back_stops_without_ending_it():
    jobs = FakeJobs(progress_ok=False)
    assert run(jobs) == "cancelled"
    assert "end" not in jobs.kinds()


def test_the_runner_never_raises_when_ending_fails():
    jobs = FakeJobs(end_error=JobStoreError("down"))
    assert run(jobs, store=FakeStore(error=JobStoreError("down"))) == "error"


def test_the_pipeline_lists_every_spec_step_in_order():
    assert [s.progress for s in STEPS] == [10, 15, 20, 65, 75, 85]
    seen = []
    outcome = run_pipeline(wav(), FakeTranscriber(), lambda p, label: seen.append(p), vad=FakeVad())
    assert seen == [10, 15, 20, 60, 65, 75, 85]
    assert outcome.skipped_steps == []
    assert outcome.result["status"] == "ok" and set(outcome.result["subscores"]) == {
        "pace", "fluency", "pausing", "vocal_variety"}
    assert outcome.voice["metrics"]["pitch_range"]["label"] == "measured"
    assert outcome.measures["metrics"]["avg_wpm"]["label"] == "measured"
    assert outcome.quality.speech_s == pytest.approx(8.0, abs=0.05)


# -- job client -----------------------------------------------------------------------

def client_with(handler):
    return JobClient("https://x.supabase.co/", "sb_secret_abc", httpx.Client(transport=httpx.MockTransport(handler)))


def test_coaching_context_reads_the_level_settings_and_catalogue():
    seen = []

    def handler(request):
        seen.append((request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/profiles"):
            return httpx.Response(200, json=[{"skill_level": "intermediate", "concise_cues": False}])
        return httpx.Response(200, json=[{"id": "the-power-pause", "focus_area": "pausing",
                                          "skill_levels": ["beginner"], "sort_order": 2}])

    ctx = client_with(handler).coaching_context("usr-1")
    assert (ctx.skill_level, ctx.concise_cues, len(ctx.catalog)) == ("intermediate", False, 1)
    assert seen[0] == ("/rest/v1/profiles", {"id": "eq.usr-1", "select": "skill_level,concise_cues"})
    assert seen[1][1]["focus_area"] == "in.(steady_pace,filler_words,pausing,vocal_variety)"


def test_coaching_context_falls_back_to_defaults():
    ctx = client_with(lambda request: httpx.Response(500, json={"message": "down"})).coaching_context("usr-1")
    assert ctx == Context()
    empty = client_with(lambda request: httpx.Response(200, json=[])).coaching_context("usr-1")
    assert (empty.skill_level, empty.concise_cues, empty.catalog) == ("beginner", True, None)


def test_service_headers_match_the_backend():
    assert "Authorization" not in service_headers("sb_secret_abc")
    assert service_headers("eyJhbGciOi")["Authorization"] == "Bearer eyJhbGciOi"


def test_rpc_calls_send_the_job_function_arguments():
    seen = []

    def handler(request):
        seen.append((request.url.path, json.loads(request.content), request.headers["apikey"]))
        fn = request.url.path.rsplit("/", 1)[-1]
        body = {"claim_run": [RUN], "heartbeat_run": True, "set_run_progress": False, "end_run": "done"}[fn]
        return httpx.Response(200, json=body)

    jobs = client_with(handler)
    assert jobs.claim_run("run-1", "modal") == RUN
    assert jobs.heartbeat("run-1") is True
    assert jobs.set_progress("run-1", 20, "Transcribing speech") is False
    assert jobs.end_run("run-1", "failed", error="timeout", metrics={"total": 5}, retryable=False) == "done"
    assert seen[0] == ("/rest/v1/rpc/claim_run", {"p_id": "run-1", "p_runner": "modal"}, "sb_secret_abc")
    assert seen[3][1] == {"p_id": "run-1", "p_status": "failed", "p_error": "timeout", "p_metrics": {"total": 5},
                          "p_retryable": False}


def test_an_empty_claim_is_none():
    assert client_with(lambda r: httpx.Response(200, json=[])).claim_run("run-1", "modal") is None


def test_transcripts_are_upserted_by_session():
    seen = {}

    def handler(request):
        seen.update(path=request.url.path, query=dict(request.url.params), prefer=request.headers["prefer"])
        return httpx.Response(201)

    client_with(handler).save_transcript({"session_id": "ses-1"})
    assert seen == {"path": "/rest/v1/transcripts", "query": {"on_conflict": "session_id"},
                    "prefer": "resolution=merge-duplicates,return=minimal"}


def test_errors_keep_only_the_status_and_code():
    def handler(request):
        return httpx.Response(409, json={"code": "23505", "message": "Key (text)=(private words) exists"})

    with pytest.raises(JobStoreError) as exc:
        client_with(handler).save_transcript({"session_id": "ses-1"})
    assert str(exc.value) == "POST /rest/v1/transcripts returned 409 23505"

    def broken(request):
        raise httpx.ConnectError("boom")

    with pytest.raises(JobStoreError, match="ConnectError"):
        client_with(broken).heartbeat("run-1")


def test_audio_store_wraps_download_errors():
    class S3:
        def get_object(self, Bucket, Key):
            if Key == "missing":
                raise RuntimeError("NoSuchKey")
            return {"Body": io.BytesIO(b"RIFF")}

    from analysis.config import AnalysisSettings

    store = AudioStore(AnalysisSettings(), client=S3())
    assert store.download("usr/ses/audio.wav") == b"RIFF"
    with pytest.raises(JobStoreError, match="RuntimeError"):
        store.download("missing")


# -- claim before warm-up (Modal) -------------------------------------------------------

from analysis.runner import claim_then_process  # noqa: E402


def test_the_run_is_claimed_before_the_parts_load():
    jobs, order = FakeJobs(), []

    def parts():
        order.append([c[0] for c in jobs.calls])
        return FakeStore(), FakeTranscriber(), FakeVad()

    assert claim_then_process("run-1", "modal", jobs=jobs, load_parts=parts, heartbeat_s=60) == "done"
    assert order == [["claim"]]


def test_a_run_already_taken_never_loads_the_parts():
    def parts():
        raise AssertionError("loaded")

    assert claim_then_process("run-1", "modal", jobs=FakeJobs(claim=None), load_parts=parts) == "not_claimed"


def test_a_failed_setup_ends_the_run_as_retryable():
    jobs = FakeJobs()

    def parts():
        raise RuntimeError("no VAD")

    assert claim_then_process("run-1", "modal", jobs=jobs, load_parts=parts, heartbeat_s=60) == "queued"
    assert jobs.calls[-1][:4] == ("end", "failed", "internal_error", True)
