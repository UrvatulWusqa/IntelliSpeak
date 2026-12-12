"""Modal app for Module 4 speech analysis (spec 7.2 and 7.5).

Run from the backend folder, choosing the environment each time:

    modal deploy --env dev modal_app/analysis_app.py
    modal serve  --env dev modal_app/analysis_app.py
    modal run    --env dev modal_app/analysis_app.py::analyze_file --path samples/talk.wav --save-transcript
    modal run    --env dev modal_app/analysis_app.py::benchmark

The file is not called analysis.py because it would then shadow the analysis
package when Modal imports it.

* ``analyze_session(run_id)``: the job function the backend spawns after the
  audio upload (Phase 2). It claims the run and writes progress, the
  transcript and the result to Supabase itself. Needs the Modal secrets
  ``intellispeak-supabase`` (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY) and
  ``intellispeak-r2`` (R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY,
  R2_BUCKET: the object-only key) in each environment.
* ``analyze_file``: one local WAV through the pipeline, without the database.
* ``pad_check``: the leading-silence test (Phase 3), plain and padded side by side.
* ``benchmark``: spec 10.3, CrisperWhisper sizes side by side on a T4.

The image is built from analysis/Dockerfile. Only the two files its build
steps need are sent as build context; the package code is mounted when a
container starts, so editing it never rebuilds the image or re-converts a model.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import modal

BACKEND = Path(__file__).resolve().parents[1]
if (BACKEND / "analysis").is_dir() and str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))  # so the analysis package can be mounted

APP_NAME = "intellispeak-analysis"
RUN_MODEL = os.environ.get("CRISPER_MODEL", "turbo")
BENCH_MODELS = ("medium", "turbo", "large")
T4_USD_PER_S = 0.000164  # Modal's T4 price, for the benchmark's cost estimate
# The CLI's --env is applied before this file is imported. A container stays up
# this long after a job, billed: dev keeps it short to save credit (warm reuse
# hardly happens while developing); main keeps the spec's 60 s (7.2).
DEPLOY_ENV = modal.config.config.get("environment") or ""
SCALEDOWN_S = 15 if DEPLOY_ENV == "dev" else 60
BOOTED = time.time()

_BUILD_FILES = modal.FilePatternMatcher(
    "analysis/requirements.txt", "analysis/requirements-late.txt", "analysis/dev/fetch_models.py")
# The code sent with each run: Python files and the scoring settings, never the
# saved transcripts (real speech) or the local models under analysis/dev.
_CODE_FILES = modal.FilePatternMatcher("**/*.py", "**/scoring/*.yaml")


def pipeline_image(models: str) -> modal.Image:
    return (
        modal.Image.from_dockerfile(
            BACKEND / "analysis" / "Dockerfile", context_dir=BACKEND, ignore=~_BUILD_FILES,
            build_args={"CRISPER_MODELS": models, "CRISPER_BACKEND": "ct2"})
        .env({"CRISPER_MODEL": models.split()[0], "ANALYSIS_DEVICE": "cuda"})
        .add_local_python_source("analysis", ignore=~_CODE_FILES)
    )


app = modal.App(APP_NAME)
run_image = pipeline_image(RUN_MODEL)
bench_image = pipeline_image(" ".join(BENCH_MODELS))

# -- the job function -----------------------------------------------------------

_warm: dict = {}


def _jobs():
    """The Supabase client: cheap, so a cold container can claim its run straight away."""
    if "jobs" not in _warm:
        from analysis.config import AnalysisSettings
        from analysis.jobs import JobClient

        _warm["settings"] = AnalysisSettings.from_env()
        _warm["jobs"] = JobClient.from_settings(_warm["settings"])
    return _warm["jobs"]


def _parts():
    """Kept for the life of the container, so a warm container skips the warm-up and model load."""
    if "transcriber" not in _warm:
        from analysis.hesitations import warm_up
        from analysis.jobs import AudioStore
        from analysis.transcribe import Transcriber
        from analysis.vad import SileroVad

        settings = _warm["settings"]
        warm_up()  # librosa's imports and pYIN compile overlap the model load
        _warm["store"] = AudioStore(settings)
        _warm["vad"] = SileroVad()
        _warm["transcriber"] = Transcriber(settings.crisper_model, settings.crisper_backend, settings.device)
    return _warm["store"], _warm["transcriber"], _warm["vad"]


@app.function(
    image=run_image, gpu="T4", timeout=900, scaledown_window=SCALEDOWN_S, max_containers=2,
    secrets=[modal.Secret.from_name("intellispeak-supabase"), modal.Secret.from_name("intellispeak-r2")],
)
def analyze_session(run_id: str) -> str:
    import logging

    from analysis.runner import claim_then_process

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    # Claim first, then warm up (the watchdog re-spawns runs still queued after 2 minutes).
    return claim_then_process(run_id, "modal", jobs=_jobs(), load_parts=_parts)


# -- one local file, no database ---------------------------------------------------

@app.function(image=run_image, gpu="T4", timeout=900, scaledown_window=2)
def transcribe_file(wav: bytes) -> dict:
    from analysis.hesitations import warm_up
    from analysis.measure import summary
    from analysis.pipeline import run_pipeline
    from analysis.dev.replay import score_summary
    from analysis.voice import summary as voice_summary
    from analysis.transcribe import Transcriber

    warm_up()
    transcriber = Transcriber(os.environ.get("CRISPER_MODEL", "turbo"), "ct2", "cuda")
    outcome = run_pipeline(wav, transcriber, lambda progress, label: None)
    return {"transcript": outcome.transcript.to_dict(), "metrics_ms": outcome.metrics_ms,
            "quality": outcome.quality.to_dict(), "skipped": outcome.skipped_steps,
            "measures": summary(outcome.measures) if outcome.measures else None,
            "voice": voice_summary(outcome.voice) if outcome.voice else None,
            "score": score_summary(outcome.result) if outcome.result else None}


@app.local_entrypoint()
def analyze_file(path: str, save_transcript: bool = False):
    from analysis.dev.replay import TRANSCRIPTS
    from analysis.transcript import Transcript

    wav = Path(path)
    started = time.perf_counter()
    out = transcribe_file.remote(wav.read_bytes())
    transcript = Transcript.from_dict(out["transcript"])
    print(json.dumps({"file": wav.name, "model": transcript.model, "wall_s": round(time.perf_counter() - started, 1),
                      "metrics_ms": out["metrics_ms"], "quality": out["quality"], "steps_not_built": out["skipped"],
                      "summary": transcript.summary(), "measures": out.get("measures"),
                      "voice": out.get("voice"), "score": out.get("score")}, indent=2))
    if save_transcript:
        print("saved", transcript.save(TRANSCRIPTS / f"{wav.stem}.json"))


# -- leading-silence test (Phase 3) ------------------------------------------------------

@app.function(image=run_image, gpu="T4", timeout=900, scaledown_window=2)
def pad_compare(clips: list[tuple[str, bytes]], pad_s: float) -> list[dict]:
    from analysis.audio import load_wav
    from analysis.transcribe import Transcriber

    transcriber = Transcriber(os.environ.get("CRISPER_MODEL", "turbo"), "ct2", "cuda")
    transcriber.load()
    out = []
    for name, wav in clips:
        samples = load_wav(wav)
        runs = {}
        for pad in (0.0, pad_s):
            transcriber.pad_s = pad
            started = time.perf_counter()
            runs[str(pad)] = {"transcript": transcriber.transcribe(samples).to_dict(),
                              "transcribe_s": round(time.perf_counter() - started, 2)}
        out.append({"clip": name, "runs": runs})
    return out


@app.local_entrypoint()
def pad_check(clips: str = "samples/fillers.wav,samples/2minVideo.wav,samples/6minVideo.wav", pad: float = 0.5,
              fillers: str = "samples/fillers.txt"):
    from analysis.dev.filler_check import compare as filler_compare
    from analysis.dev.filler_check import parse_list
    from analysis.dev.pad_check import compare
    from analysis.dev.replay import TRANSCRIPTS
    from analysis.transcript import Transcript

    payload = [(Path(c).stem, Path(c).read_bytes()) for c in clips.split(",")]
    expected = parse_list(Path(fillers).read_text(encoding="utf-8")) if Path(fillers).exists() else None
    report = []
    for item in pad_compare.remote(payload, pad):
        base = Transcript.from_dict(item["runs"]["0.0"]["transcript"])
        padded = Transcript.from_dict(item["runs"][str(pad)]["transcript"])
        base.save(TRANSCRIPTS / f"{item['clip']}.turbo.pad0.json")
        padded.save(TRANSCRIPTS / f"{item['clip']}.turbo.pad{str(pad).replace('.', '')}.json")
        row = {"clip": item["clip"], "transcribe_s": [item["runs"][k]["transcribe_s"] for k in item["runs"]],
               "padded_vs_plain": compare(base, padded)}
        saved = TRANSCRIPTS / f"{item['clip']}.turbo.json"
        if saved.exists():  # run-to-run variation, as a yardstick for the padding's effect
            row["plain_vs_benchmark_run"] = compare(Transcript.load(saved), base)
        if expected and item["clip"] == "fillers":
            row["filler_list"] = {k: {key: filler_compare(t, *expected)[key] for key in ("totals", "definite")}
                                  for k, t in (("plain", base), ("padded", padded))}
        report.append(row)
    print(json.dumps(report, indent=1))


# -- benchmark (spec 10.3) ------------------------------------------------------------

@app.function(image=bench_image, gpu="T4", timeout=1800, scaledown_window=2, max_containers=3)
def bench_model(size: str, clips: list[tuple[str, bytes]]) -> dict:
    """One fresh container per model: load once, then transcribe each clip."""
    from analysis.audio import duration_s, load_wav
    from analysis.gpu import GpuMemorySampler
    from analysis.transcribe import Transcriber

    entered = time.time()
    transcriber = Transcriber(size, "ct2", "cuda")
    with GpuMemorySampler() as gpu:
        transcriber.load()
        runs = []
        for name, wav in clips:
            samples = load_wav(wav)
            started = time.perf_counter()
            transcript = transcriber.transcribe(samples)
            runs.append({"clip": name, "audio_s": duration_s(samples),
                         "transcribe_s": round(time.perf_counter() - started, 2),
                         "transcript": transcript.to_dict()})
    return {"model": size, "library": transcriber.library_version, "gpu": gpu.name, "gpu_total_mib": gpu.total_mib,
            "baseline_mib": gpu.baseline_mib, "peak_mib": gpu.peak_mib,
            "python_start_s": round(entered - BOOTED, 2), "load_s": round((transcriber.load_ms or 0) / 1000, 2),
            "function_s": round(time.time() - entered, 2), "runs": runs}


@app.local_entrypoint()
def benchmark(clips: str = "samples/2minVideo.wav,samples/6minVideo.wav", models: str = ",".join(BENCH_MODELS),
              out: str = "../docs/module-4/benchmark-results.md"):
    from analysis.dev.bench import markdown_table, word_agreement
    from analysis.dev.replay import TRANSCRIPTS
    from analysis.transcript import Transcript

    sizes = [m.strip() for m in models.split(",") if m.strip()]
    payload = [(Path(c).stem, Path(c).read_bytes()) for c in clips.split(",")]
    started = time.perf_counter()
    results = list(bench_model.starmap([(size, payload) for size in sizes]))
    wall = round(time.perf_counter() - started, 1)

    transcripts = {(r["model"], run["clip"]): Transcript.from_dict(run["transcript"])
                   for r in results for run in r["runs"]}
    model_rows, clip_rows = [], []
    for r in results:
        busy = r["load_s"] + sum(run["transcribe_s"] for run in r["runs"])
        model_rows.append({"model": r["model"], "python_start_s": r["python_start_s"], "load_s": r["load_s"],
                           "function_s": r["function_s"], "peak_mib": r["peak_mib"],
                           "model_mib": (r["peak_mib"] or 0) - (r["baseline_mib"] or 0) if r["peak_mib"] else None,
                           "gpu_s": round(busy, 1)})
        for run in r["runs"]:
            t = transcripts[(r["model"], run["clip"])]
            s = t.summary()
            ref = transcripts.get(("large", run["clip"]))
            clip_rows.append({
                "model": r["model"], "clip": run["clip"], "audio_s": run["audio_s"],
                "transcribe_s": run["transcribe_s"], "rtf": round(run["transcribe_s"] / run["audio_s"], 3),
                "ten_min_s": round(run["transcribe_s"] / run["audio_s"] * 600, 1),
                "cold_run_gpu_s": round(r["load_s"] + run["transcribe_s"] + 60, 1),
                "words": s["words"], "fillers": s["fillers"], "cutoffs": s["cutoffs"], "events": s["events"],
                "filler_words": ", ".join(f"{k} {v}" for k, v in s["filler_words"].items()) or "none",
                "agreement": word_agreement(t, ref) if ref is not None else None,
            })
            t.save(TRANSCRIPTS / f"{run['clip']}.{r['model']}.json")

    gpu = next((r["gpu"] for r in results if r["gpu"]), "unknown")
    lines = [
        "# Module 4 model benchmark (spec 10.3)",
        "",
        f"Run on {date.today().isoformat()} in the Modal `dev` environment on one {gpu} per model "
        f"(CrisperWhisper {results[0]['library']}, CTranslate2 backend, float16). Wall time for the whole "
        f"benchmark, models in parallel: {wall} s. Numbers only: the transcripts stay on the laptop "
        "(git-ignored) for replay.",
        "",
        "## Per model (one fresh container each)",
        "",
        markdown_table(model_rows, [
            ("model", "Model"), ("python_start_s", "Container start to call (s)"), ("load_s", "Model load (s)"),
            ("function_s", "Function time, all clips (s)"), ("gpu_s", "Busy GPU seconds (load + all clips)"),
            ("peak_mib", "Peak GPU memory (MiB)"), ("model_mib", "Above baseline (MiB)")]),
        "",
        "## Per clip",
        "",
        markdown_table(clip_rows, [
            ("model", "Model"), ("clip", "Clip"), ("audio_s", "Audio (s)"), ("transcribe_s", "Transcribe (s)"),
            ("rtf", "Real-time factor"), ("ten_min_s", "Projected for 10 min (s)"),
            ("cold_run_gpu_s", "GPU s per cold run (load + transcribe + 60 s idle)"), ("words", "Words"),
            ("fillers", "Fillers"), ("filler_words", "Filler words"), ("cutoffs", "Cut-offs"),
            ("events", "Events"), ("agreement", "Word agreement with large")]),
        "",
        "Notes:",
        "",
        "- Real-time factor = transcription time / audio length; the 10-minute projection assumes it stays linear.",
        "- GPU seconds per cold run add the 60 s `scaledown_window` a container stays up after a job; "
        f"at about ${T4_USD_PER_S * 3600:.2f} per T4 hour this sets `MODAL_MONTHLY_RUN_LIMIT`.",
        "- Fillers found are only a rough stand-in for accuracy. Word agreement compares content words "
        "with `large` (1.0 = identical); the accuracy study (10.2) measures real accuracy against hand transcripts.",
        "- Peak memory is the whole device as NVML reports it, which includes the CUDA context.",
        "",
    ]
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print("written", out_path.resolve())
