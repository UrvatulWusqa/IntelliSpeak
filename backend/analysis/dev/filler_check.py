"""Compares the fillers a model transcribed with a hand-made list (spec 10.3).

    python -m analysis.dev.filler_check samples/fillers.txt fillers.medium fillers.turbo fillers.large

The list file has a "NORMALIZED COUNTS" section (``- um: 4``) and optional
quoted repeats or restarts (``Repeated phrase: "I would, I would"``).

For each filler the transcript's count is compared with the list: found =
min(both), missed = list - found, extra = transcript - found. um and uh are
counted from words marked ``filler``. The others (so, like, you know...) are
only fillers in context, which section 6.5 decides later, so here they count
every time the words appear, and "extra" can include ordinary uses ("I'd like").
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from analysis.dev.replay import transcript_path
from analysis.transcript import DEFINITE_FILLERS, Transcript, normalise

_QUOTED = re.compile(r"[\"“”]([^\"“”]+)[\"“”]")


def parse_list(text: str) -> tuple[dict[str, int], list[str]]:
    counts: dict[str, int] = {}
    phrases: list[str] = []
    section = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.isupper() and stripped:
            section = stripped
            continue
        if section.startswith("NORMALIZED") and stripped.startswith("-") and ":" in stripped:
            name, _, value = stripped[1:].rpartition(":")
            if value.strip().isdigit():
                counts[" ".join(normalise(t) for t in name.split())] = int(value)
        elif section.startswith("SEPARATE") and stripped.startswith("-"):
            phrases.extend(m.group(1) for m in _QUOTED.finditer(stripped))
    return counts, phrases


def tokens(transcript: Transcript) -> list[str]:
    return [t for t in (normalise(w["w"]) for w in transcript.words) if t]


def count_phrase(stream: list[str], phrase: list[str]) -> int:
    n = len(phrase)
    return sum(1 for i in range(len(stream) - n + 1) if stream[i:i + n] == phrase)


def compare(transcript: Transcript, expected: dict[str, int], phrases: list[str]) -> dict:
    stream = tokens(transcript)
    marked = [normalise(w["w"]) for w in transcript.words if w["kind"] == "filler"]
    rows = []
    for name, want in expected.items():
        words = name.split()
        got = marked.count(name) if name in DEFINITE_FILLERS else count_phrase(stream, words)
        found = min(got, want)
        rows.append({"filler": name, "listed": want, "transcribed": got, "found": found,
                     "missed": want - found, "extra": got - found})
    totals = {k: sum(r[k] for r in rows) for k in ("listed", "transcribed", "found", "missed", "extra")}
    definite = [r for r in rows if r["filler"] in DEFINITE_FILLERS]
    repeats = {p: count_phrase(stream, tokens_of(p)) > 0 for p in phrases}
    return {"model": transcript.model, "rows": rows, "totals": totals,
            "definite": {k: sum(r[k] for r in definite) for k in ("listed", "found", "missed", "extra")},
            "other_fillers_marked": sorted(set(marked) - set(expected)),
            "cutoffs": sum(1 for w in transcript.words if w["kind"] == "cutoff"),
            "phrases_heard": repeats}


def tokens_of(phrase: str) -> list[str]:
    return [t for t in (normalise(p) for p in phrase.split()) if t]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Compare transcribed fillers with a hand-made list.")
    parser.add_argument("list_file", type=Path)
    parser.add_argument("transcripts", nargs="+", help="names in analysis/dev/transcripts, without .json")
    args = parser.parse_args(argv)
    expected, phrases = parse_list(args.list_file.read_text(encoding="utf-8"))
    for name in args.transcripts:
        print(json.dumps(compare(Transcript.load(transcript_path(name)), expected, phrases), indent=1))


if __name__ == "__main__":
    main()
