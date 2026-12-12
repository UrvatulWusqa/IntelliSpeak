"""Replay mode (spec 7.5): runs the steps after transcription on the laptop's
CPU from a saved transcript, so work on sections 6.5 to 6.12 costs no GPU credit.

    python -m analysis.dev.replay 2minVideo.medium [--wav samples/2minVideo.wav] [--events] [--text]

Transcripts are saved by ``modal run modal_app/analysis_app.py::analyze_file
--save-transcript`` and by the benchmark into analysis/dev/transcripts/.
With the WAV and the VAD model on the laptop (``python analysis/dev/fetch_models.py
--vad analysis/dev/models/silero_vad.onnx``) it also runs the quality check
(6.3), the hesitation check (6.7) and pitch and loudness (6.8, pYIN); without
them hesitations read 0 and there are no voice metrics. Then the speech
measures (6.5 to 6.7, 6.9) and, with the quality check, the score and feedback
(6.10 to 6.12) for a beginner with concise cues, exercises unchecked against
the catalogue (``--level`` and ``--full`` change that).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from analysis import result as speech_result
from analysis import voice
from analysis.audio import duration_s, load_wav
from analysis.feedback import Context
from analysis.measure import measure, summary
from analysis.pipeline import STEPS
from analysis.quality import check_quality
from analysis.transcript import Transcript
from analysis.vad import SileroVad, SpeechMap, model_path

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


NO_SPEECH_MAP = SpeechMap(probs=np.zeros(0, dtype=np.float32), mask=np.zeros(0, dtype=bool))


def score_summary(result: dict) -> dict:
    """Numbers, titles and template text that quotes no transcript words."""
    return {"score": result["score"], "scoring_version": result["scoring_version"], "subscores": result["subscores"],
            "summary": result["summary"], "strengths": result["strengths"],
            "observation_types": [(o["type"], o["severity"], o["t"]) for o in result["observations"]],
            "recommendations": [{"title": r["title"], "area": r["area"], "text": r["text"],
                                 "exercises": r["exercises"]} for r in result["recommendations"]]}


def replay(name: str, wav: Path | None = None, *, events: bool = False, context: Context | None = None) -> dict:
    """``events`` adds the timestamped fillers, repeats, pauses and the
    observation texts (they quote transcript words: for local use, like ``--text``)."""
    transcript = Transcript.load(transcript_path(name))
    report: dict = {"transcript": transcript.model, "summary": transcript.summary()}
    wav = wav or default_wav(name)
    samples, speech, quality, voice_measures = np.zeros(0, dtype=np.float32), NO_SPEECH_MAP, None, None
    if wav.exists():
        samples = load_wav(wav)
        report["wav_s"] = duration_s(samples)
        report["wav_matches"] = abs(report["wav_s"] - transcript.duration_s) < 0.5
        if model_path().exists():
            speech = SileroVad().speech(samples)
            quality = check_quality(samples, speech)
            report["quality"] = {"error": quality.error, **quality.to_dict()}
            voice_measures = voice.as_measures(voice.analyse(samples, speech))
            report["voice"] = voice.summary(voice_measures)
        else:
            report["quality"] = "VAD model missing (see the module docstring)"
    else:
        report["wav_s"] = None
    measures = measure(transcript, samples, speech)
    report["measures"] = summary(measures)
    result = None
    if quality is not None and not quality.error:
        result = speech_result.build(transcript, quality, measures, voice_measures, context)
        report["score"] = score_summary(result)
    if events:
        report["events"] = measures["events"]
        if result:
            report["observations"] = result["observations"]
    after = [s for s in STEPS if s.progress > 20]
    report["steps"] = {s.key: ("built" if s.built else "not built yet") for s in after}
    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Replay the steps after transcription from a saved transcript.")
    parser.add_argument("name", help="file name in analysis/dev/transcripts without .json, or a path")
    parser.add_argument("--wav", type=Path, help="default: samples/<clip>.wav")
    parser.add_argument("--events", action="store_true", help="also print timestamped fillers, repeats, pauses")
    parser.add_argument("--text", action="store_true", help="also print the transcript text (local only)")
    parser.add_argument("--level", choices=("beginner", "intermediate", "advanced"), default="beginner")
    parser.add_argument("--full", action="store_true", help="long recommendation texts (concise cues off)")
    args = parser.parse_args(argv)
    context = Context(skill_level=args.level, concise_cues=not args.full)
    report = replay(args.name, args.wav, events=args.events, context=context)
    print(json.dumps(report, indent=2))
    if args.text:
        print(Transcript.load(transcript_path(args.name)).text)


if __name__ == "__main__":
    main()
