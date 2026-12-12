"""The accuracy study (Module 4 spec 10.2): plain Whisper and CrisperWhisper
against hand labels. Instructions: docs/module-4/accuracy-study.md.

Every clip in the study folder (``backend/samples/study/``, git-ignored) has:

* ``<clip>.wav``      16 kHz mono 16-bit (``python -m analysis.dev.to_wav``);
* ``<clip>.txt``      Audacity labels (File > Export > Export Labels), one per line,
                      ``start<TAB>end<TAB>label``:
                        ``F:um`` (any filler, the words as heard: ``F:you know``),
                        ``R:the`` (a repeated word, over the second copy),
                        ``P`` (a silence of 0.5 s or more between two words),
                        ``START`` / ``END`` (points: the first word starts, the last word ends);
* ``<clip>.ref.txt``  what was said, with every filler in braces (``{um}``, ``{you know}``),
                      for the word count and the word error rate;
* a row in ``manifest.csv``: ``clip,room,deliberate_fillers,notes``. Other columns (an older
  manifest's ``speaker`` and ``voice``) are ignored: those labels were unreliable.

Commands (from backend/):

    python -m analysis.dev.study check                # the files are complete and readable
    modal run modal_app/study_app.py --dir samples/study   # transcribe (GPU, Modal; saved, never repeated)
    python -m analysis.dev.study compare              # the results table, docs/module-4/accuracy-study-results.md

``compare`` runs both models' transcripts through the same filler, repeat and
pause rules as the app, so the difference is the transcription alone. Outputs
are numbers only; no transcript text leaves the laptop.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any

from analysis import fillers as filler_rules
from analysis import pace
from analysis.transcript import Transcript, normalise, sentence_ends

DEV = Path(__file__).resolve().parent
BACKEND = DEV.parents[1]
STUDY_DIR = BACKEND / "samples" / "study"
TRANSCRIPTS = DEV / "transcripts"  # study.<clip>.<model>.json, git-ignored like the others
RESULTS = BACKEND.parent / "docs" / "module-4" / "accuracy-study-results.md"
MODELS = ("whisper", "crisper")
MODEL_NAMES = {"whisper": "Whisper large-v3-turbo (plain)", "crisper": "CrisperWhisper turbo"}

PACE_TARGET = 0.05       # within 5% of the hand count (spec 10.2)
LONGEST_TARGET_S = 0.2   # within 0.2 s
EVENT_SLACK_S = 0.25     # a detection this close to a hand label counts as the same event
PAUSE_SLACK_S = 0.15
MIN_PAUSE_S = 0.5
CLIP_SECONDS = (90, 240)  # 2 to 3 minutes asked for; warn well outside it
MANIFEST_COLUMNS = ("clip", "room", "deliberate_fillers", "notes")
VOICE_LABELS_NOTE = "The manifest's speaker and voice labels were unreliable, so they were excluded from the study."


class StudyError(ValueError):
    pass


# -- hand labels ----------------------------------------------------------------------------

@dataclass
class Labels:
    fillers: list[tuple[float, float, str]] = field(default_factory=list)
    repeats: list[tuple[float, float, str]] = field(default_factory=list)
    pauses: list[tuple[float, float]] = field(default_factory=list)
    start: float | None = None
    end: float | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def span_s(self) -> float | None:
        return self.end - self.start if self.start is not None and self.end is not None else None

    @property
    def longest_pause_s(self) -> float:
        return max((e - s for s, e in self.pauses), default=0.0)


def _phrase(text: str) -> str:
    return " ".join(w for w in (normalise(t) for t in text.split()) if w)


def parse_labels(text: str) -> Labels:
    """Audacity's label export. Spectral-selection lines (starting with a backslash) are skipped."""
    out = Labels()
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("\\"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            out.problems.append(f"line {n}: expected start, end and label separated by tabs")
            continue
        try:
            s, e = float(parts[0]), float(parts[1])
        except ValueError:
            out.problems.append(f"line {n}: the times aren't numbers")
            continue
        label = parts[2].strip()
        kind, _, value = label.partition(":")
        kind = kind.strip().upper()
        if e < s:
            out.problems.append(f"line {n}: ends before it starts")
        elif kind == "F" and value.strip():
            out.fillers.append((s, e, _phrase(value)))
        elif kind == "R" and value.strip():
            out.repeats.append((s, e, _phrase(value)))
        elif label.upper() == "P":
            if e - s < MIN_PAUSE_S - 0.05:
                out.problems.append(f"line {n}: a P label shorter than 0.5 s ({e - s:.2f} s)")
            out.pauses.append((s, e))
        elif label.upper() == "START":
            out.start = s
        elif label.upper() == "END":
            out.end = e
        else:
            out.problems.append(f"line {n}: unknown label {label!r} (use F:word, R:word, P, START or END)")
    if out.start is None or out.end is None:
        out.problems.append("missing the START or END label")
    elif out.end <= out.start:
        out.problems.append("END comes before START")
    for label_set in (out.fillers, out.repeats, out.pauses):
        label_set.sort()
    return out


FILLER_IN_BRACES = re.compile(r"\{[^}]*\}")


def reference_words(text: str) -> list[str]:
    """The content words of a reference transcript: fillers in braces left out, repeats kept."""
    return [w for w in (normalise(t) for t in FILLER_IN_BRACES.sub(" ", text).split()) if w]


def reference_fillers(text: str) -> int:
    return len(FILLER_IN_BRACES.findall(text))


# -- what a model's transcript gives, through the app's own rules --------------------------

@dataclass
class Detected:
    fillers: list[tuple[float, float, bool]]  # (s, e, certain)
    repeats: list[tuple[float, float]]
    pauses: list[tuple[float, float]]
    longest_pause_s: float
    content_words: list[str]
    span_s: float
    avg_wpm: int | None


def detect(transcript: Transcript) -> Detected:
    words = transcript.words
    found = filler_rules.analyse(words)
    p = pace.measure(words, sentence_ends(words), found.filler_tokens)
    content = [normalise(w["w"]) for i, w in enumerate(words)
               if w["kind"] == "word" and i not in found.filler_tokens]
    return Detected(fillers=[(f["s"], f["e"], f["certain"]) for f in found.fillers],
                    repeats=[(r["s"], r["e"]) for r in found.repeats],
                    pauses=[(x["s"], x["e"]) for x in p.pauses], longest_pause_s=p.longest_pause_s,
                    content_words=[w for w in content if w], span_s=p.speaking_span_s, avg_wpm=p.avg_wpm)


def match(found: list[tuple[float, float]], truth: list[tuple[float, float]], slack_s: float) -> int:
    """One-to-one matches between detected and hand-labelled events: the closest
    pairs first, each pair overlapping once both are widened by ``slack_s``."""
    pairs = []
    for i, (fs, fe) in enumerate(found):
        for j, (ts, te) in enumerate(truth):
            if fs - slack_s < te and ts - slack_s < fe:
                pairs.append((abs((fs + fe) - (ts + te)) / 2, i, j))
    used_f, used_t, hits = set(), set(), 0
    for _, i, j in sorted(pairs):
        if i not in used_f and j not in used_t:
            used_f.add(i)
            used_t.add(j)
            hits += 1
    return hits


def word_errors(hyp: list[str], ref: list[str]) -> int:
    """Word-level edit distance (substitutions, insertions and deletions)."""
    prev = list(range(len(ref) + 1))
    for i, h in enumerate(hyp, 1):
        cur = [i] + [0] * len(ref)
        for j, r in enumerate(ref, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (h != r))
        prev = cur
    return prev[-1]


def _ratio(num: float, den: float) -> float | None:
    return num / den if den else None


def evaluate(transcript: Transcript, labels: Labels, reference: str) -> dict[str, Any]:
    """One clip, one model: counts for precision and recall, and the errors against targets."""
    d = detect(transcript)
    ref_words = reference_words(reference)
    hand_fillers = [(s, e) for s, e, _ in labels.fillers]
    certain = [(s, e) for s, e, c in d.fillers if c]
    hand_wpm = len(ref_words) / labels.span_s * 60 if labels.span_s else None
    return {
        "fillers_hand": len(hand_fillers),
        "fillers_found": len(d.fillers),
        "fillers_hit": match([(s, e) for s, e, _ in d.fillers], hand_fillers, EVENT_SLACK_S),
        "certain_found": len(certain),
        "certain_hit": match(certain, hand_fillers, EVENT_SLACK_S),
        "repeats_hand": len(labels.repeats),
        "repeats_found": len(d.repeats),
        "repeats_hit": match(d.repeats, [(s, e) for s, e, _ in labels.repeats], EVENT_SLACK_S),
        "pauses_hand": len(labels.pauses),
        "pauses_found": len(d.pauses),
        "pauses_hit": match(d.pauses, labels.pauses, PAUSE_SLACK_S),
        "wpm_hand": round(hand_wpm, 1) if hand_wpm else None,
        "wpm_model": d.avg_wpm,
        "pace_error": round(abs(d.avg_wpm - hand_wpm) / hand_wpm, 4) if hand_wpm and d.avg_wpm else None,
        "longest_hand_s": round(labels.longest_pause_s, 2),
        "longest_model_s": round(d.longest_pause_s, 2),
        "longest_error_s": round(abs(d.longest_pause_s - labels.longest_pause_s), 2),
        "ref_words": len(ref_words),
        "word_errors": word_errors(d.content_words, ref_words),
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pooled precision and recall over every clip (each event counts once), mean errors."""
    tot = {k: sum(r[k] for r in rows) for k in rows[0] if k.endswith(("_hand", "_found", "_hit"))
           and isinstance(rows[0][k], int)}
    pace_errors = [r["pace_error"] for r in rows if r["pace_error"] is not None]
    longest = [r["longest_error_s"] for r in rows]
    return {
        "clips": len(rows),
        "filler_precision": _ratio(tot["fillers_hit"], tot["fillers_found"]),
        "filler_recall": _ratio(tot["fillers_hit"], tot["fillers_hand"]),
        "certain_precision": _ratio(tot["certain_hit"], tot["certain_found"]),
        "certain_recall": _ratio(tot["certain_hit"], tot["fillers_hand"]),
        "repeat_recall": _ratio(tot["repeats_hit"], tot["repeats_hand"]),
        "pause_precision": _ratio(tot["pauses_hit"], tot["pauses_found"]),
        "pause_recall": _ratio(tot["pauses_hit"], tot["pauses_hand"]),
        "pace_error_mean": mean(pace_errors) if pace_errors else None,
        "pace_error_max": max(pace_errors) if pace_errors else None,
        "pace_within_target": sum(e <= PACE_TARGET for e in pace_errors),
        "longest_error_mean": mean(longest) if longest else None,
        "longest_error_max": max(longest) if longest else None,
        "longest_within_target": sum(e <= LONGEST_TARGET_S + 1e-9 for e in longest),
        "wer": _ratio(sum(r["word_errors"] for r in rows), sum(r["ref_words"] for r in rows)),
        "fillers_hand": tot["fillers_hand"],
    }


# -- the study folder -----------------------------------------------------------------------

def read_manifest(folder: Path) -> dict[str, dict[str, str]]:
    path = folder / "manifest.csv"
    if not path.exists():
        raise StudyError(f"{path} is missing (columns: {', '.join(MANIFEST_COLUMNS)})")
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in MANIFEST_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise StudyError(f"manifest.csv is missing the column(s) {', '.join(missing)}")
        return {row["clip"].strip(): row for row in reader if row.get("clip", "").strip()}


def wav_seconds(path: Path) -> tuple[float, str | None]:
    """Length, and what's wrong with the format if anything (the app's WAV: 16 kHz mono 16-bit)."""
    try:
        with wave.open(str(path), "rb") as w:
            seconds = w.getnframes() / w.getframerate()
            ok = (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16_000, 1, 2)
            return seconds, None if ok else "not 16 kHz mono 16-bit (convert it with analysis.dev.to_wav)"
    except (wave.Error, EOFError) as exc:
        return 0.0, f"unreadable WAV ({exc})"


def check(folder: Path = STUDY_DIR) -> tuple[list[str], list[str]]:
    """(problems, notes). Problems stop the study; notes are worth a look."""
    problems, notes = [], []
    try:
        manifest = read_manifest(folder)
    except StudyError as exc:
        return [str(exc)], notes
    clips = sorted(p.stem for p in folder.glob("*.wav"))
    if not clips:
        return [f"no .wav files in {folder}"], notes
    for clip in sorted(set(manifest) - set(clips)):
        problems.append(f"{clip}: in manifest.csv but there's no {clip}.wav")
    for clip in clips:
        seconds, bad = wav_seconds(folder / f"{clip}.wav")
        if bad:
            problems.append(f"{clip}.wav: {bad}")
        elif not CLIP_SECONDS[0] <= seconds <= CLIP_SECONDS[1]:
            notes.append(f"{clip}.wav: {seconds / 60:.1f} minutes (the study asks for 2 to 3)")
        if clip not in manifest:
            problems.append(f"{clip}: no row in manifest.csv")
        label_path, ref_path = folder / f"{clip}.txt", folder / f"{clip}.ref.txt"
        if not label_path.exists():
            problems.append(f"{clip}: {label_path.name} (Audacity labels) is missing")
        else:
            labels = parse_labels(label_path.read_text(encoding="utf-8-sig"))
            problems += [f"{clip}.txt {p}" for p in labels.problems]
            if labels.end is not None and seconds and labels.end > seconds + 0.5:
                problems.append(f"{clip}.txt: labels run past the end of the audio")
            if ref_path.exists():
                ref = ref_path.read_text(encoding="utf-8-sig")
                if reference_fillers(ref) != len(labels.fillers):
                    notes.append(f"{clip}: {len(labels.fillers)} F labels but {reference_fillers(ref)} "
                                 "{braced} fillers in the reference text; check both")
            if not labels.pauses:
                notes.append(f"{clip}: no P labels (no pause of 0.5 s or more?)")
        if not ref_path.exists():
            problems.append(f"{clip}: {ref_path.name} (what was said, fillers in braces) is missing")
    rooms = {row["room"].strip().lower() for row in manifest.values()}
    if len(clips) < 10:
        notes.append(f"{len(clips)} clips; the study asks for 10")
    if "noisy" not in rooms:
        notes.append("no clip recorded in a noisy room")
    return problems, notes


def transcript_path(clip: str, model: str) -> Path:
    return TRANSCRIPTS / f"study.{clip}.{model}.json"


def compare(folder: Path = STUDY_DIR) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    manifest = read_manifest(folder)
    per_model: dict[str, list[dict[str, Any]]] = {m: [] for m in MODELS}
    for clip in sorted(manifest):
        labels = parse_labels((folder / f"{clip}.txt").read_text(encoding="utf-8-sig"))
        reference = (folder / f"{clip}.ref.txt").read_text(encoding="utf-8-sig")
        for model in MODELS:
            path = transcript_path(clip, model)
            if not path.exists():
                raise StudyError(f"{path.name} is missing: run modal_app/study_app.py first")
            row = evaluate(Transcript.load(path), labels, reference)
            per_model[model].append({"clip": clip, "room": manifest[clip]["room"], **row})
    return per_model, {m: aggregate(rows) for m, rows in per_model.items() if rows}


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{100 * x:.0f}%"


def _num(x: float | None, fmt: str = "{:.2f}") -> str:
    return "–" if x is None else fmt.format(x)


def results_markdown(per_model: dict[str, list[dict[str, Any]]], totals: dict[str, dict[str, Any]],
                     date: str) -> str:
    """Numbers only (no transcript text): safe to commit. No speaker or voice breakdown."""
    n = totals[MODELS[0]]["clips"]
    lines = [
        "# Module 4 accuracy study results (spec 10.2)", "",
        f"Run {date} on {n} clips, {totals[MODELS[0]]['fillers_hand']} hand-labelled fillers. Both transcripts go "
        "through the app's own filler, repeat and pause rules, so the difference is the transcription alone. "
        "Precision and recall are pooled over all clips. How the clips were made and labelled: "
        "[accuracy-study.md](accuracy-study.md).", "", VOICE_LABELS_NOTE, "",
        "| Measure | Target | " + " | ".join(MODEL_NAMES[m] for m in MODELS) + " |",
        "| --- | --- | " + " | ".join("---" for _ in MODELS) + " |",
    ]
    rows = [
        ("Filler precision (certain + likely)", "", lambda t: _pct(t["filler_precision"])),
        ("Filler recall (certain + likely)", "", lambda t: _pct(t["filler_recall"])),
        ("Filler precision (certain only)", "", lambda t: _pct(t["certain_precision"])),
        ("Filler recall (certain only)", "", lambda t: _pct(t["certain_recall"])),
        ("Repeat recall", "", lambda t: _pct(t["repeat_recall"])),
        ("Pause precision / recall (0.5 s or more)", "",
         lambda t: f"{_pct(t['pause_precision'])} / {_pct(t['pause_recall'])}"),
        ("Pace error, mean (max)", "within 5%",
         lambda t: f"{_pct(t['pace_error_mean'])} ({_pct(t['pace_error_max'])})"),
        ("Clips with pace within 5%", f"{n} of {n}", lambda t: f"{t['pace_within_target']} of {t['clips']}"),
        ("Longest-pause error, mean (max)", "within 0.2 s",
         lambda t: f"{_num(t['longest_error_mean'])} s ({_num(t['longest_error_max'])} s)"),
        ("Clips with longest pause within 0.2 s", f"{n} of {n}",
         lambda t: f"{t['longest_within_target']} of {t['clips']}"),
        ("Word error rate (content words)", "", lambda t: _pct(t["wer"])),
    ]
    for name, target, cell in rows:
        lines.append(f"| {name} | {target} | " + " | ".join(cell(totals[m]) for m in MODELS) + " |")
    lines += ["", "## Per clip", "",
              f"| Clip | Room | Model | Fillers hand / found / matched | Pace hand / model (wpm) | "
              "Pace error | Longest pause hand / model (s) | WER |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for i in range(n):
        for m in MODELS:
            r = per_model[m][i]
            lines.append(
                f"| {r['clip']} | {r['room']} | {m} | {r['fillers_hand']} / {r['fillers_found']} / "
                f"{r['fillers_hit']} | {_num(r['wpm_hand'], '{:.0f}')} / {_num(r['wpm_model'], '{:.0f}')} | "
                f"{_pct(r['pace_error'])} | {r['longest_hand_s']:.2f} / {r['longest_model_s']:.2f} | "
                f"{_pct(_ratio(r['word_errors'], r['ref_words']))} |")
    lines += ["", "A detection counts as matching a hand label when they overlap once each is widened by "
              f"{EVENT_SLACK_S} s (fillers, repeats) or {PAUSE_SLACK_S} s (pauses), one to one, closest first. "
              "Hand pace = content words in the reference text ÷ (END − START) × 60; the app's pace = content "
              "words ÷ speaking span × 60 (spec 6.6).", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from datetime import date

    parser = argparse.ArgumentParser(prog="python -m analysis.dev.study", description="Accuracy study (spec 10.2)")
    parser.add_argument("command", choices=("check", "compare"))
    parser.add_argument("--dir", type=Path, default=STUDY_DIR)
    parser.add_argument("--out", type=Path, default=RESULTS)
    args = parser.parse_args(argv)
    if args.command == "check":
        problems, notes = check(args.dir)
        for p in problems:
            print("PROBLEM", p)
        for n in notes:
            print("note   ", n)
        print("Ready to transcribe." if not problems else f"{len(problems)} problem(s) to fix first.")
        return 1 if problems else 0
    try:
        per_model, totals = compare(args.dir)
    except StudyError as exc:
        print(exc, file=sys.stderr)
        return 1
    document = results_markdown(per_model, totals, date.today().isoformat())
    if args.out.exists():  # keep the weight sensitivity section (analysis.dev.weights)
        from analysis.dev.weights import extract_section, replace_section

        kept = extract_section(args.out.read_text(encoding="utf-8"))
        if kept:
            document = replace_section(document, kept)
    args.out.write_text(document, encoding="utf-8")
    print(json.dumps({m: {k: (round(v, 3) if isinstance(v, float) else v) for k, v in t.items()}
                      for m, t in totals.items()}, indent=1))
    print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
