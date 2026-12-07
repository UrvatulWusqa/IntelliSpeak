"""Replay mode (spec 7.5): runs the steps after transcription on the laptop's
CPU from a saved transcript, so work on sections 6.5 to 6.12 costs no GPU credit.

    python -m analysis.dev.replay 2minVideo.medium [--wav samples/2minVideo.wav] [--text]

Transcripts are saved by ``modal run modal_app/analysis_app.py::analyze_file
--save-transcript`` and by the benchmark into analysis/dev/transcripts/.
With the WAV and the VAD model on the laptop (``python analysis/dev/fetch_models.py
--vad analysis/dev/models/silero_vad.onnx``) it also runs the quality check
(6.3); then the transcript summary and the steps still to build.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from analysis.audio import duration_s, load_wav
from analysis.pipeline import STEPS
from analysis.quality import check_quality
from analysis.transcript import Transcript
from analysis.vad import SileroVad, model_path

DEV = Path(__file__).resolve().parent
TRANSCRIPTS = DEV / "transcripts"
SAMPLES = DEV.parents[1] / "samples"


def transcript_path(name: str) -> Path:
    path = Path(name)
    if path.suffix == ".json" and path.exists():
        return path
    return TRANSCRIPTS / f"{name}.json"


def default_wav(name: str) -> Path:
    return SAMPLES / f"{Path(name).name.split('.')[0]}.wav"


def replay(name: str, wav: Path | None = None) -> dict:
    transcript = Transcript.load(transcript_path(name))
    report: dict = {"transcript": transcript.model, "summary": transcript.summary()}
    wav = wav or default_wav(name)
    if wav.exists():
        samples = load_wav(wav)
        report["wav_s"] = duration_s(samples)
        report["wav_matches"] = abs(report["wav_s"] - transcript.duration_s) < 0.5
        if model_path().exists():
            q = check_quality(samples, SileroVad().speech(samples))
            report["quality"] = {"error": q.error, **q.to_dict()}
        else:
            report["quality"] = "VAD model missing (see the module docstring)"
    else:
        report["wav_s"] = None
    after = [s for s in STEPS if s.progress > 20]
    report["steps"] = {s.key: ("built" if s.built else "not built yet") for s in after}
    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Replay the steps after transcription from a saved transcript.")
    parser.add_argument("name", help="file name in analysis/dev/transcripts without .json, or a path")
    parser.add_argument("--wav", type=Path, help="default: samples/<clip>.wav")
    parser.add_argument("--text", action="store_true", help="also print the transcript text (local only)")
    args = parser.parse_args(argv)
    report = replay(args.name, args.wav)
    print(json.dumps(report, indent=2))
    if args.text:
        print(Transcript.load(transcript_path(args.name)).text)


if __name__ == "__main__":
    main()
