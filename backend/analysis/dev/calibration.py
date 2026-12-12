"""Score calibration of the speech score (Module 4 spec 6.10, report "Score calibration").

    python -m analysis.dev.calibration measure   # once: stores the talks' metrics (CPU, needs the local WAVs)
    python -m analysis.dev.calibration           # before and after: speech-v2 against the scoring file

``measure`` measures the team's study clips and the two earlier sample talks
from the saved CrisperWhisper transcripts and the WAVs on this laptop (CPU only,
no GPU or Modal), and stores the measures in ``transcripts/calibration.metrics.json``
(git-ignored, like the transcripts). Everything else reads that file and the
saved transcripts, so the clips aren't needed again and are never in the repo.

``compare`` (the default) builds each talk's full speech result twice: with
speech-v2 (the scoring file with BEFORE's numbers put back) and with the current
scoring file. It prints each talk's score, rank and subscores before and after,
Kendall's tau-b between the two rankings, the median and best talk against
TARGETS, and the recommendations that appear or disappear. Numbers and
recommendation ids only. The grid search behind the chosen numbers is
``analysis.dev.calibration_grid``.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from statistics import median
from typing import Any

from analysis.dev.study import STUDY_DIR
from analysis.dev.weights import TRANSCRIPTS, kendall_tau_b, ranks, talk_sources
from analysis.score import Rates, load_config

AREAS = ("pace", "fluency", "pausing", "vocal_variety")
METRICS = TRANSCRIPTS / "calibration.metrics.json"
# speech-v2's numbers where speech-v2.1 changed them; everything else is the scoring file's.
BEFORE = {
    "version": "speech-v2",
    "pace": {"band_full": [110, 160], "band_zero": [80, 210], "consistency_ramp": [40, 70]},
    "fluency": {"ramp": [12, 1]},
    "pausing": {"boundary_ramp": [0.5, 2], "boundary_penalty": 30},
    "vocal_variety": {"pitch_ramp": [2, 6], "loudness_ramp": [4, 10]},
}
# What the calibration aimed for: the median talk, the best talk, and the order kept.
TARGETS = {"median": (60, 70), "best": 85, "tau": 0.9}


def with_overrides(cfg: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(cfg)
    for key, value in overrides.items():
        if isinstance(value, dict):
            out[key] = {**out[key], **copy.deepcopy(value)}
        else:
            out[key] = value
    return out


# -- stored metrics -------------------------------------------------------------------

def measure_talks(folder: Path = STUDY_DIR) -> dict[str, dict[str, Any]]:
    from analysis import voice
    from analysis.audio import load_wav
    from analysis.measure import measure
    from analysis.quality import check_quality
    from analysis.transcript import Transcript
    from analysis.vad import SileroVad

    vad = SileroVad()
    stored = {}
    for name, transcript, wav in talk_sources(folder):
        if not (transcript.exists() and wav.exists()):
            print(f"skipped {name}: transcript or WAV missing")
            continue
        samples = load_wav(wav)
        speech = vad.speech(samples)
        stored[name] = {"transcript": transcript.name,
                        "quality": check_quality(samples, speech).to_dict(),
                        "measures": measure(Transcript.load(transcript), samples, speech),
                        "voice": voice.as_measures(voice.analyse(samples, speech))}
    return stored


def load_metrics(path: Path = METRICS) -> dict[str, dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing: run python -m analysis.dev.calibration measure first")
    return json.loads(path.read_text(encoding="utf-8"))


def stored_rates(stored: dict[str, dict[str, Any]]) -> dict[str, Rates]:
    return {name: Rates.from_measures(t["measures"], t["voice"]) for name, t in stored.items()}


# -- before and after -----------------------------------------------------------------

def results(stored: dict[str, dict[str, Any]], cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Each talk's score, subscores, recommendation ids and number of strengths under ``cfg``."""
    from analysis.quality import Quality
    from analysis.result import build
    from analysis.transcript import Transcript

    out = {}
    for name, t in stored.items():
        r = build(Transcript.load(TRANSCRIPTS / t["transcript"]), Quality(**t["quality"]), t["measures"],
                  t["voice"], cfg=cfg)
        out[name] = {"score": r["score"], "subscores": r["subscores"],
                     "recommendations": [x["trigger"] for x in r["recommendations"]],
                     "strengths": len(r["strengths"])}
    return out


def compare(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]) -> dict[str, Any]:
    names = sorted(before, key=lambda n: (-before[n]["score"], n))
    b, a = [before[n]["score"] for n in names], [after[n]["score"] for n in names]
    rb, ra = ranks(b), ranks(a)
    rows = []
    for i, n in enumerate(names):
        old, new = before[n]["recommendations"], after[n]["recommendations"]
        rows.append({"talk": n, "before": before[n], "after": after[n], "rank": (rb[i], ra[i]),
                     "gained": [x for x in new if x not in old], "lost": [x for x in old if x not in new]})
    tau = kendall_tau_b(b, a)
    summary = {"median": median(a), "best": max(a), "worst": min(a), "tau": tau,
               "median_before": median(b), "best_before": max(b)}
    lo, hi = TARGETS["median"]
    met = {"median": lo <= summary["median"] <= hi, "best": summary["best"] >= TARGETS["best"],
           "tau": tau >= TARGETS["tau"]}
    return {"rows": rows, "summary": summary, "met": met}


def markdown(result: dict[str, Any], before_version: str, after_version: str) -> str:
    s, met = result["summary"], result["met"]
    tick = {True: "met", False: "missed"}
    lo, hi = TARGETS["median"]
    lines = [f"{before_version} → {after_version}: median talk {s['median_before']:g} → {s['median']:g} "
             f"(target {lo}–{hi}, {tick[met['median']]}), best {s['best_before']} → {s['best']} "
             f"(target ≥ {TARGETS['best']}, {tick[met['best']]}), worst {s['worst']}, Kendall tau-b "
             f"{s['tau']:.3f} (target ≥ {TARGETS['tau']}, {tick[met['tau']]}).", "",
             "| Talk | Overall | Rank | Pace | Fluency | Pausing | Vocal variety | Recommendations gained / lost |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in result["rows"]:
        b, a = r["before"], r["after"]
        subs = " | ".join(f"{b['subscores'][k]} → {a['subscores'][k]}" for k in AREAS)
        advice = ", ".join([f"+{x}" for x in r["gained"]] + [f"−{x}" for x in r["lost"]]) or "—"
        lines.append(f"| {r['talk']} | {b['score']} → **{a['score']}** | {r['rank'][0]} → {r['rank'][1]} | "
                     f"{subs} | {advice} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analysis.dev.calibration", description=__doc__.splitlines()[0])
    parser.add_argument("command", nargs="?", choices=("compare", "measure"), default="compare")
    parser.add_argument("--dir", type=Path, default=STUDY_DIR)
    parser.add_argument("--metrics", type=Path, default=METRICS)
    args = parser.parse_args(argv)
    if args.command == "measure":
        stored = measure_talks(args.dir)
        args.metrics.write_text(json.dumps(stored, default=float), encoding="utf-8")
        print(f"stored {len(stored)} talks in {args.metrics}")
        return 0
    try:
        stored = load_metrics(args.metrics)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1
    after_cfg = load_config()
    before_cfg = with_overrides(after_cfg, BEFORE)
    result = compare(results(stored, before_cfg), results(stored, after_cfg))
    sys.stdout.reconfigure(encoding="utf-8")
    print(markdown(result, before_cfg["version"], after_cfg["version"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
