"""Transcription for the accuracy study (Module 4 spec 10.2). Never deployed:
it runs only with ``modal run``, so the app's deploys never build its image.

    python -m analysis.dev.study check                                   # first
    modal run --env dev modal_app/study_app.py --dir samples/study       # all clips, both models
    modal run --env dev modal_app/study_app.py --dir samples/study --only clip01   # one clip (a trial run)
    python -m analysis.dev.study compare                                 # then the results, locally

* ``crisper``: CrisperWhisper turbo, verbatim mode, exactly as the app runs it
  (the analysis image from analysis/Dockerfile).
* ``whisper``: plain Whisper large-v3-turbo through faster-whisper, its default
  decoding (beam 5, English, word timestamps). It is the model CrisperWhisper
  turbo was trained from, so the comparison shows what verbatim training adds.

Each transcript is saved to analysis/dev/transcripts/study.<clip>.<model>.json
(git-ignored: real speech) and a clip that already has one is skipped, so a
rerun never pays twice. One T4 container per model, kept for all clips: about
3 GPU minutes for 10 three-minute clips (under $0.05) plus a one-off image build.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import modal

BACKEND = Path(__file__).resolve().parents[1]
if (BACKEND / "analysis").is_dir() and str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

RUN_MODEL = os.environ.get("CRISPER_MODEL", "turbo")
WHISPER_MODEL = "large-v3-turbo"
FASTER_WHISPER = "faster-whisper==1.2.1"

app = modal.App("intellispeak-study")

# The app's analysis image, defined exactly as analysis_app.pipeline_image does (keep the
# two in step), so Modal reuses the cached image. Not imported from there: inside a
# container only this file is present.
_BUILD_FILES = modal.FilePatternMatcher(
    "analysis/requirements.txt", "analysis/requirements-late.txt", "analysis/dev/fetch_models.py")
_CODE_FILES = modal.FilePatternMatcher("**/*.py", "**/scoring/*.yaml")
crisper_image = (
    modal.Image.from_dockerfile(
        BACKEND / "analysis" / "Dockerfile", context_dir=BACKEND, ignore=~_BUILD_FILES,
        build_args={"CRISPER_MODELS": RUN_MODEL, "CRISPER_BACKEND": "ct2"})
    .env({"CRISPER_MODEL": RUN_MODEL, "ANALYSIS_DEVICE": "cuda"})
    .add_local_python_source("analysis", ignore=~_CODE_FILES)
)


def _fetch_whisper() -> None:
    from faster_whisper.utils import download_model

    download_model(WHISPER_MODEL, cache_dir="/models/whisper")


# faster-whisper (CTranslate2) needs CUDA 12's cuBLAS and cuDNN 9 on the GPU; a slim
# image has neither, so they come from NVIDIA's pip wheels (as faster-whisper's README says).
_NVIDIA = "/usr/local/lib/python3.12/site-packages/nvidia"
whisper_image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(FASTER_WHISPER, "numpy<2.6", "soundfile==0.14.0", "nvidia-cublas-cu12==12.*", "nvidia-cudnn-cu12==9.*")
    .env({"LD_LIBRARY_PATH": f"{_NVIDIA}/cublas/lib:{_NVIDIA}/cudnn/lib"})
    .run_function(_fetch_whisper)
)


def _samples(wav: bytes):
    import io

    import numpy as np
    import soundfile as sf

    data, rate = sf.read(io.BytesIO(wav), dtype="float32")
    if rate != 16_000 or data.ndim != 1:
        raise ValueError("the study expects 16 kHz mono WAV (analysis.dev.to_wav)")
    return np.ascontiguousarray(data)


@app.cls(image=whisper_image, gpu="T4", timeout=1800, scaledown_window=2, max_containers=1)
class Whisper:
    @modal.enter()
    def load(self) -> None:
        import faster_whisper

        self.version = faster_whisper.__version__
        self.model = faster_whisper.WhisperModel(WHISPER_MODEL, device="cuda", compute_type="float16",
                                                 download_root="/models/whisper")

    @modal.method()
    def transcribe(self, wav: bytes) -> dict:
        samples = _samples(wav)
        started = time.perf_counter()
        segments, info = self.model.transcribe(samples, language="en", word_timestamps=True)
        words, text = [], []
        for seg in segments:  # a generator: decoding happens here
            text.append(seg.text)
            words += [{"word": w.word, "start": w.start, "end": w.end, "probability": w.probability}
                      for w in (seg.words or [])]
        return {"words": words, "text": "".join(text), "duration_s": len(samples) / 16_000,
                "model": f"whisper-{WHISPER_MODEL}", "model_version": self.version,
                "transcribe_s": round(time.perf_counter() - started, 2)}


@app.cls(image=crisper_image, gpu="T4", timeout=1800, scaledown_window=2, max_containers=1)
class Crisper:
    @modal.enter()
    def load(self) -> None:
        from analysis.transcribe import Transcriber

        self.transcriber = Transcriber(RUN_MODEL, "ct2", "cuda")
        self.transcriber.load()

    @modal.method()
    def transcribe(self, wav: bytes) -> dict:
        started = time.perf_counter()
        transcript = self.transcriber.transcribe(_samples(wav))
        return {"transcript": transcript.to_dict(), "transcribe_s": round(time.perf_counter() - started, 2)}


def whisper_transcript(out: dict):
    """Plain Whisper's words in the app's transcript form (the same filler rules apply)."""
    from types import SimpleNamespace

    from analysis.transcript import Transcript

    return Transcript.from_words((SimpleNamespace(**w) for w in out["words"]), text=out["text"],
                                 model=out["model"], model_version=out["model_version"],
                                 duration_s=out["duration_s"])


@app.local_entrypoint()
def main(dir: str = "samples/study", only: str = "", models: str = "whisper,crisper"):
    from analysis.dev.study import transcript_path
    from analysis.transcript import Transcript

    folder = Path(dir)
    clips = sorted(p.stem for p in folder.glob("*.wav") if not only or p.stem in only.split(","))
    if not clips:
        raise SystemExit(f"no clips to transcribe in {folder}")
    for model in models.split(","):
        todo = [c for c in clips if not transcript_path(c, model).exists()]
        print(f"{model}: {len(todo)} to transcribe, {len(clips) - len(todo)} already saved", flush=True)
        if not todo:
            continue
        worker = {"whisper": Whisper, "crisper": Crisper}[model]()
        started = time.perf_counter()
        for clip, out in zip(todo, worker.transcribe.map([(folder / f"{c}.wav").read_bytes() for c in todo])):
            transcript = whisper_transcript(out) if model == "whisper" else Transcript.from_dict(out["transcript"])
            transcript.save(transcript_path(clip, model))
            print(json.dumps({"clip": clip, "model": model, "transcribe_s": out["transcribe_s"],
                              **{k: v for k, v in transcript.summary().items() if k != "filler_words"}}), flush=True)
        print(f"{model}: done in {time.perf_counter() - started:.0f} s", flush=True)
    print("next: python -m analysis.dev.study compare")
