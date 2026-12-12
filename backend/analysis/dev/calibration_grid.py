"""The grid search behind speech-v2.1 (Module 4 spec 6.10, report "Score calibration").

    python -m analysis.dev.calibration_grid            # the 15 best sets
    python -m analysis.dev.calibration_grid --top 40

Reads the stored metrics (``python -m analysis.dev.calibration measure`` first;
CPU only, no clips needed). Every combination of the round values in GRID is
scored on the talks, with the weights and the rest of the scoring file
unchanged, and compared with speech-v2's ranking. Sets with Kendall tau-b of at
least TARGETS["tau"] are listed: first those that meet the median and best
targets, then by how close the median talk is to the middle of its target, how
many talks cross the "Vary your voice" line (vocal variety under its trigger),
and tau. The current scoring file's set is marked with *. Numbers only.
"""

from __future__ import annotations

import argparse
import copy
import itertools
import json
import sys
from pathlib import Path
from statistics import median
from typing import Any

from analysis.dev.calibration import BEFORE, METRICS, TARGETS, load_metrics, stored_rates, with_overrides
from analysis.dev.weights import kendall_tau_b
from analysis.score import Rates, load_config, subscores, total

# "section.key": the round values tried (the chosen speech-v2.1 values are among them).
GRID = {
    "pace.band_full": [[120, 160], [125, 160], [130, 160]],
    "pace.band_zero": [[80, 210], [90, 200]],
    "pace.consistency_ramp": [[40, 70], [50, 80]],
    "fluency.ramp": [[12, 1], [12, 0.5]],
    "pausing.boundary_ramp": [[1, 4], [1, 5], [1, 6], [2, 6]],
    "pausing.boundary_penalty": [40, 60, 80],
    "vocal_variety.pitch_ramp": [[2, 8], [3, 8], [4, 8]],
    "vocal_variety.loudness_ramp": [[4, 10], [5, 12]],
}


def combos(grid: dict[str, list[Any]] = GRID) -> list[dict[str, Any]]:
    return [dict(zip(grid, values)) for values in itertools.product(*grid.values())]


def apply(cfg: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(cfg)
    for path, value in values.items():
        section, key = path.split(".")
        out[section][key] = value
    return out


def current_values(cfg: dict[str, Any], grid: dict[str, list[Any]] = GRID) -> dict[str, Any]:
    return {path: cfg[path.split(".")[0]][path.split(".")[1]] for path in grid}


def evaluate(rates: dict[str, Rates], before: dict[str, int], cfg: dict[str, Any],
             before_voice: dict[str, bool]) -> dict[str, Any]:
    names = list(rates)
    subs = {n: subscores(rates[n], cfg) for n in names}
    after = [total(subs[n], cfg) for n in names]
    line = cfg["recommendations"]["vocal_variety_below"]
    voice = {n: subs[n]["vocal_variety"] is not None and subs[n]["vocal_variety"] < line for n in names}
    lo, hi = TARGETS["median"]
    m = median(after)
    return {"tau": kendall_tau_b([before[n] for n in names], after), "median": m, "best": max(after),
            "worst": min(after), "meets": lo <= m <= hi and max(after) >= TARGETS["best"],
            "voice_changes": sorted(n for n in names if voice[n] != before_voice[n])}


def search(rates: dict[str, Rates], cfg: dict[str, Any], grid: dict[str, list[Any]] = GRID) -> list[dict[str, Any]]:
    before_cfg = with_overrides(cfg, BEFORE)
    before_subs = {n: subscores(r, before_cfg) for n, r in rates.items()}
    before = {n: total(s, before_cfg) for n, s in before_subs.items()}
    line = cfg["recommendations"]["vocal_variety_below"]
    before_voice = {n: s["vocal_variety"] is not None and s["vocal_variety"] < line for n, s in before_subs.items()}
    middle = sum(TARGETS["median"]) / 2
    found = []
    for values in combos(grid):
        row = evaluate(rates, before, apply(cfg, values), before_voice)
        if row["tau"] >= TARGETS["tau"]:
            found.append({**row, "values": values})
    found.sort(key=lambda r: (not r["meets"], abs(r["median"] - middle), len(r["voice_changes"]), -r["tau"]))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analysis.dev.calibration_grid",
                                     description=__doc__.splitlines()[0])
    parser.add_argument("--metrics", type=Path, default=METRICS)
    parser.add_argument("--top", type=int, default=15)
    args = parser.parse_args(argv)
    try:
        rates = stored_rates(load_metrics(args.metrics))
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1
    cfg = load_config()
    found = search(rates, cfg)
    mine = current_values(cfg)
    print(f"{len(combos())} sets tried on {len(rates)} talks; {len(found)} keep tau-b >= {TARGETS['tau']}; "
          f"{sum(r['meets'] for r in found)} also meet median {TARGETS['median']} and best >= {TARGETS['best']}")
    shown = found[:args.top] + [r for r in found[args.top:] if r["values"] == mine]
    for r in shown:
        mark = "*" if r["values"] == mine else " "
        print(f"{mark} tau {r['tau']:.3f} median {r['median']:4g} best {r['best']} worst {r['worst']} "
              f"voice line crossed {len(r['voice_changes'])} {json.dumps(r['values'])}")
    if not any(r["values"] == mine for r in found):
        print(f"* {cfg['version']} itself: not in the grid, or tau-b below {TARGETS['tau']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
