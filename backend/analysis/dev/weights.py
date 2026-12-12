"""Weight sensitivity of the speech score (Module 4 spec 6.10, accuracy study 10.2).

    python -m analysis.dev.weights            # writes "## Weight sensitivity" in the results file

The subscores of each talk are measured once with the current thresholds, from
the saved CrisperWhisper transcripts and the WAVs on this laptop (CPU only, no
GPU or Modal). Only the weights then change: the current set, all equal, and
each weight 10 points up or down with the other three rescaled to keep the
total at 100. For each set: every talk's score and rank, Kendall's tau-b of the
ranking against the current weights, and the talks that move 2 or more places,
with the subscore that moves them. Numbers only, safe to commit. The weights in
the scoring file are not changed.
"""

from __future__ import annotations

import argparse
import math
import re
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

from analysis.dev.study import RESULTS, STUDY_DIR, transcript_path
from analysis.score import load_config, total

AREAS = ("pace", "fluency", "pausing", "vocal_variety")
NAMES = {"pace": "pace", "fluency": "fluency", "pausing": "pausing", "vocal_variety": "vocal variety"}
SAMPLES = Path(__file__).resolve().parents[2] / "samples"
TRANSCRIPTS = Path(__file__).resolve().parent / "transcripts"
SECTION = "## Weight sensitivity"
# The study clips, then the two earlier sample talks (CrisperWhisper turbo, as the app runs).
EXTRA_TALKS = (("2minVideo", "2minVideo.turbo", "2minVideo.wav"), ("6minVideo", "6minVideo.turbo", "6minVideo.wav"))


# -- weight sets ----------------------------------------------------------------------

def shifted(base: dict[str, float], area: str, delta: float) -> dict[str, float]:
    """``area`` moves by ``delta`` points; the other three are rescaled so the total stays 100."""
    new = base[area] + delta
    if not 0 <= new <= 100:
        raise ValueError(f"{area} would be {new}")
    rest = sum(w for a, w in base.items() if a != area)
    return {a: (new if a == area else w * (100 - new) / rest) for a, w in base.items()}


def weight_sets(base: dict[str, float]) -> list[tuple[str, dict[str, float]]]:
    sets = [("current", dict(base)), ("equal", {a: 25.0 for a in AREAS})]
    for area in AREAS:
        for delta in (10, -10):
            sets.append((f"{NAMES[area]} {'+' if delta > 0 else '−'}10", shifted(base, area, delta)))
    return sets


def label(weights: dict[str, float]) -> str:
    return "/".join(f"{weights[a]:.1f}".removesuffix(".0") for a in AREAS)


# -- ranking --------------------------------------------------------------------------

def ranks(scores: list[float]) -> list[int]:
    """1 = best; ties share the better rank (1, 2, 2, 4)."""
    return [1 + sum(other > s for other in scores) for s in scores]


def kendall_tau_b(x: list[float], y: list[float]) -> float:
    """Kendall's tau-b, which allows ties (1 = same order, 0 = unrelated, −1 = reversed)."""
    concordant = discordant = ties_x = ties_y = 0
    n = len(x)
    for i in range(n):
        for j in range(i + 1, n):
            dx, dy = x[i] - x[j], y[i] - y[j]
            if dx == 0 and dy == 0:
                continue
            if dx == 0:
                ties_x += 1
            elif dy == 0:
                ties_y += 1
            elif (dx > 0) == (dy > 0):
                concordant += 1
            else:
                discordant += 1
    denom = math.sqrt((concordant + discordant + ties_x) * (concordant + discordant + ties_y))
    return (concordant - discordant) / denom if denom else 1.0


@dataclass
class Talk:
    name: str
    subscores: dict[str, int | None]


def score_with(talk: Talk, weights: dict[str, float], cfg: dict[str, Any]) -> int | None:
    return total(talk.subscores, {**cfg, "weights": {a: w / 100 for a, w in weights.items()}})


def reason(i: int, talks: list[Talk], base: dict[str, float], weights: dict[str, float],
           current: list[int | None], scores: list[int | None]) -> str:
    """Why talk ``i`` changed rank. When its own score barely moves, the talks it swapped
    places with did; otherwise, the subscore whose weight change moves it the most."""
    talk, up = talks[i], _passed(i, current, scores)
    swapped = [j for j in range(len(talks)) if j != i and _order(current[i], current[j]) != _order(scores[i], scores[j])]
    if abs(scores[i] - current[i]) <= 1:
        gap = max(abs(current[i] - current[j]) for j in swapped)
        names = ", ".join(talks[j].name for j in swapped)
        return (f"its own score barely changes ({current[i]} → {scores[i]}); it changes places with {names}, "
                f"which were within {gap} point{'s' if gap != 1 else ''} of it")
    best, effect = None, 0.0
    for a in AREAS:
        s = talk.subscores[a]
        if s is None:
            continue
        typical = median(t.subscores[a] for t in talks if t.subscores[a] is not None)
        e = (weights[a] - base[a]) * (s - typical)
        if (e > 0) == up and abs(e) > abs(effect):
            best, effect = a, e
    if best is None:
        return f"small changes across all four subscores ({current[i]} → {scores[i]})"
    s = talk.subscores[best]
    typical = median(t.subscores[best] for t in talks if t.subscores[best] is not None)
    side = "above" if s > typical else "below"
    return (f"its {NAMES[best]} ({s}) is {side} the median ({typical:g}), and {NAMES[best]}'s weight goes from "
            f"{base[best]:g} to {weights[best]:.1f} ({current[i]} → {scores[i]})")


def _order(a: int | None, b: int | None) -> int:
    return (a > b) - (a < b)


def _passed(i: int, current: list[int | None], scores: list[int | None]) -> bool:
    """Whether talk ``i`` climbed: it is ahead of, or level with, more talks than before."""
    return sum(_order(scores[i], s) for s in scores) > sum(_order(current[i], c) for c in current)


def analyse(talks: list[Talk], cfg: dict[str, Any]) -> dict[str, Any]:
    base = {a: cfg["weights"][a] * 100 for a in AREAS}
    current = [score_with(t, base, cfg) for t in talks]
    current_ranks = ranks(current)
    out = []
    for name, weights in weight_sets(base):
        scores = [score_with(t, weights, cfg) for t in talks]
        r = ranks(scores)
        moves = []
        for i, t in enumerate(talks):
            shift = current_ranks[i] - r[i]  # positive: climbs
            if abs(shift) >= 2:
                moves.append({"talk": t.name, "from": current_ranks[i], "to": r[i],
                              "why": reason(i, talks, base, weights, current, scores)})
        out.append({"name": name, "weights": weights, "scores": scores, "ranks": r,
                    "tau": kendall_tau_b(current, scores), "moves": moves})
    return {"talks": talks, "sets": out}


# -- measuring and writing ----------------------------------------------------------------

def talk_sources(folder: Path = STUDY_DIR) -> list[tuple[str, Path, Path]]:
    """(name, saved transcript, WAV) of the study clips, then the two earlier sample talks."""
    sources = [(p.stem, transcript_path(p.stem, "crisper"), p) for p in sorted(folder.glob("clip*.wav"))]
    return sources + [(name, TRANSCRIPTS / f"{t}.json", SAMPLES / wav) for name, t, wav in EXTRA_TALKS]


def measure_talks(folder: Path = STUDY_DIR) -> list[Talk]:
    from analysis import voice
    from analysis.audio import load_wav
    from analysis.measure import measure
    from analysis.score import Rates, subscores
    from analysis.transcript import Transcript
    from analysis.vad import SileroVad

    cfg = load_config()
    vad = SileroVad()
    talks = []
    for name, transcript, wav in talk_sources(folder):
        if not (transcript.exists() and wav.exists()):
            print(f"skipped {name}: transcript or WAV missing")
            continue
        samples = load_wav(wav)
        speech = vad.speech(samples)
        measures = measure(Transcript.load(transcript), samples, speech)
        vm = voice.as_measures(voice.analyse(samples, speech))
        talks.append(Talk(name, subscores(Rates.from_measures(measures, vm), cfg)))
    return talks


def section_markdown(result: dict[str, Any], version: str, date: str) -> str:
    talks, sets = result["talks"], result["sets"]
    lines = [SECTION, "",
             f"Run {date} with {version} thresholds on {len(talks)} talks: the team's study clips and the two earlier "
             "sample talks. Subscores were measured once from the saved CrisperWhisper transcripts (CPU only, no GPU); "
             "only the weights change. Weights are pace / fluency / pausing / vocal variety, in points out of 100; "
             "\"±10\" moves one weight and rescales the other three to keep the total at 100. Kendall's tau-b compares "
             "each ranking with the current weights' ranking (1 = the same order). Rank 1 is the best score; ties "
             "share a rank. A talk's score can rise while its rank falls, when the talks around it rise more; the reasons "
             "compare each talk's subscore with the median of all talks. **The weights in the scoring file are "
             "unchanged.**", "",
             "### Subscores (" + version + ")", "",
             "| Talk | Pace | Fluency | Pausing | Vocal variety |", "| --- | --- | --- | --- | --- |"]
    for t in talks:
        lines.append(f"| {t.name} | " + " | ".join("–" if t.subscores[a] is None else str(t.subscores[a])
                                                   for a in AREAS) + " |")
    lines += ["", "### Scores and rank under each weight set", "",
              "| Talk | " + " | ".join(s["name"] for s in sets) + " |",
              "| --- | " + " | ".join("---" for _ in sets) + " |",
              "| *Weights* | " + " | ".join(label(s["weights"]) for s in sets) + " |"]
    for i, t in enumerate(talks):
        lines.append(f"| {t.name} | " + " | ".join(f"{s['scores'][i]} (#{s['ranks'][i]})" for s in sets) + " |")
    lines.append("| *Kendall tau-b* | " + " | ".join(f"{s['tau']:.2f}" for s in sets) + " |")
    lines += ["", "### Talks that move 2 or more places", ""]
    moved = [(s, m) for s in sets for m in s["moves"]]
    if not moved:
        lines.append("None: no weight set moves any talk by 2 or more places.")
    else:
        lines += ["| Weight set | Talk | Rank (current → this set) | Why |", "| --- | --- | --- | --- |"]
        lines += [f"| {s['name']} | {m['talk']} | {m['from']} → {m['to']} | {m['why']} |" for s, m in moved]
    taus = [s["tau"] for s in sets[1:]]
    steady = [t.name for i, t in enumerate(talks) if len({s["ranks"][i] for s in sets}) == 1]
    swings = sorted(((max(s["scores"][i] for s in sets) - min(s["scores"][i] for s in sets), t.name, i)
                     for i, t in enumerate(talks)), reverse=True)
    lines += ["", "### Summary", "",
              f"- Kendall tau-b against the current weights: {min(taus):.2f} to {max(taus):.2f}.",
              f"- {sum(not s['moves'] for s in sets[1:])} of the {len(sets) - 1} other weight sets move no talk "
              "by 2 or more places.",
              f"- Same rank under every set: {', '.join(steady) if steady else 'none'}.",
              "- Largest score ranges across the sets: " + "; ".join(
                  f"{name} {min(s['scores'][i] for s in sets)} to {max(s['scores'][i] for s in sets)}"
                  for _, name, i in swings[:3]) + ".", ""]
    return "\n".join(lines)


def extract_section(document: str) -> str | None:
    match = re.search(rf"^{re.escape(SECTION)}\n.*?(?=^## |\Z)", document, re.S | re.M)
    return match.group(0) if match else None


def replace_section(document: str, section: str) -> str:
    """Puts ``section`` in place of the document's weight sensitivity section, or at the end."""
    pattern = re.compile(rf"^{re.escape(SECTION)}\n.*?(?=^## |\Z)", re.S | re.M)
    if pattern.search(document):
        return pattern.sub(lambda _: section.rstrip("\n") + "\n\n", document).rstrip("\n") + "\n"
    return document.rstrip("\n") + "\n\n" + section.rstrip("\n") + "\n"


NEW_RESULTS = ("# Module 4 accuracy study results (spec 10.2)\n\n"
               "The hand-labelled comparison of the two models is written here by "
               "`python -m analysis.dev.study compare` once the labels exist (see accuracy-study.md).\n")


def main(argv: list[str] | None = None) -> int:
    from datetime import date

    parser = argparse.ArgumentParser(prog="python -m analysis.dev.weights", description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=STUDY_DIR)
    parser.add_argument("--out", type=Path, default=RESULTS)
    args = parser.parse_args(argv)
    cfg = load_config()
    talks = measure_talks(args.dir)
    if len(talks) < 3:
        print("too few talks with a saved transcript and WAV")
        return 1
    result = analyse(talks, cfg)
    for s in result["sets"]:
        print(f"{s['name']:18} {label(s['weights']):22} tau={s['tau']:.2f} moves={len(s['moves'])}")
    document = args.out.read_text(encoding="utf-8") if args.out.exists() else NEW_RESULTS
    args.out.write_text(replace_section(document, section_markdown(result, cfg["version"], date.today().isoformat())),
                        encoding="utf-8")
    print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
