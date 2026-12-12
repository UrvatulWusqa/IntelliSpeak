"""The accuracy study tooling (spec 10.2): labels, checks, matching and the results table."""

import io
import wave

import numpy as np

from analysis.dev import study
from analysis.transcript import Transcript

LABELS = """0.40\t0.40\tSTART
1.00\t1.30\tF:um
3.10\t3.70\tP
4.00\t4.20\tR:the
\\\t120.0\t4000.0
6.00\t6.40\tF:you know
7.00\t9.50\tP
12.00\t12.00\tEND
"""
REFERENCE = "Hello {um} and welcome. Today the the plan {you know} is simple and clear."


def words(*items):
    """(text, start, end) -> transcript words; kinds come from the text, as in the app."""
    from types import SimpleNamespace

    raw = [SimpleNamespace(word=w, start=s, end=e, probability=0.9) for w, s, e in items]
    return Transcript.from_words(raw, text="", model="m", model_version="1", duration_s=13.0)


# A transcript matching the labels: um at 1.0, a 0.6 s and a 2.5 s pause, "the the" at 4.0,
# "you know" at 6.0 (likely filler), 11 content words over 0.4 to 12.0 s.
GOOD = words(("Hello", 0.4, 0.8), ("um,", 1.0, 1.3), ("and", 1.5, 1.8), ("welcome.", 1.9, 3.1),
             ("Today", 3.7, 3.9), ("the", 3.9, 4.0), ("the", 4.0, 4.2), ("plan,", 4.3, 5.9),
             ("you", 6.0, 6.2), ("know,", 6.2, 6.4), ("is", 6.5, 7.0), ("simple", 9.5, 10.5),
             ("and", 10.6, 11.0), ("clear.", 11.1, 12.0))
# Plain Whisper's habit: the um is gone.
NO_UM = words(*[(w["w"], w["s"], w["e"]) for w in GOOD.words if w["w"] != "um,"])


def test_audacity_labels_are_read_and_spectral_lines_skipped():
    labels = study.parse_labels(LABELS)
    assert labels.fillers == [(1.0, 1.3, "um"), (6.0, 6.4, "you know")]
    assert labels.repeats == [(4.0, 4.2, "the")] and labels.pauses == [(3.1, 3.7), (7.0, 9.5)]
    assert (labels.start, labels.end, labels.span_s, labels.longest_pause_s) == (0.4, 12.0, 11.6, 2.5)
    assert labels.problems == []


def test_label_mistakes_are_reported():
    labels = study.parse_labels("1\t2\tX:um\n3\t3.2\tP\nabc\t1\tF:uh\n5\t4\tF:uh\n")
    assert len(labels.problems) == 5  # unknown label, short pause, bad time, backwards, no START/END
    assert any("START" in p for p in labels.problems)


def test_the_reference_text_gives_content_words_and_filler_count():
    assert study.reference_words(REFERENCE) == ["hello", "and", "welcome", "today", "the", "the", "plan", "is",
                                                "simple", "and", "clear"]
    assert study.reference_fillers(REFERENCE) == 2


def test_matching_is_one_to_one_and_closest_first():
    truth = [(1.0, 1.2), (1.5, 1.7)]
    assert study.match([(1.05, 1.25)], truth, 0.25) == 1
    assert study.match([(1.05, 1.25), (1.1, 1.3), (1.55, 1.7)], truth, 0.25) == 2  # each label used once
    assert study.match([(3.0, 3.2)], truth, 0.25) == 0


def test_word_errors_counts_substitutions_insertions_and_deletions():
    assert study.word_errors(["a", "b", "c"], ["a", "b", "c"]) == 0
    assert study.word_errors(["a", "x", "c", "d"], ["a", "b", "c"]) == 2
    assert study.word_errors([], ["a", "b"]) == 2


def test_a_verbatim_transcript_scores_against_the_labels():
    r = study.evaluate(GOOD, study.parse_labels(LABELS), REFERENCE)
    assert (r["fillers_hand"], r["fillers_found"], r["fillers_hit"]) == (2, 2, 2)
    assert (r["certain_found"], r["certain_hit"]) == (1, 1)
    assert (r["repeats_hand"], r["repeats_hit"]) == (1, 1)
    assert (r["pauses_hand"], r["pauses_hit"]) == (2, 2)
    assert r["longest_model_s"] == 2.5 and r["longest_error_s"] == 0.0
    assert r["wpm_hand"] == round(11 / 11.6 * 60, 1) and r["pace_error"] < study.PACE_TARGET
    assert (r["ref_words"], r["word_errors"]) == (11, 0)


def test_a_transcript_without_the_um_loses_recall_only():
    labels = study.parse_labels(LABELS)
    good, plain = study.evaluate(GOOD, labels, REFERENCE), study.evaluate(NO_UM, labels, REFERENCE)
    totals = study.aggregate([plain])
    assert totals["filler_recall"] == 0.5 and totals["filler_precision"] == 1.0
    assert totals["certain_recall"] == 0.0
    assert study.aggregate([good])["filler_recall"] == 1.0


def test_results_table_has_both_models_and_no_transcript_text():
    labels = study.parse_labels(LABELS)
    per_model = {"whisper": [{"clip": "c1", "room": "noisy", **study.evaluate(NO_UM, labels, REFERENCE)}],
                 "crisper": [{"clip": "c1", "room": "noisy", **study.evaluate(GOOD, labels, REFERENCE)}]}
    totals = {m: study.aggregate(rows) for m, rows in per_model.items()}
    md = study.results_markdown(per_model, totals, "2027-01-15")
    assert "| Filler recall (certain + likely) |  | 50% | 100% |" in md
    assert "| Clips with pace within 5% | 1 of 1 | 1 of 1 | 1 of 1 |" in md
    assert "welcome" not in md and "Hello" not in md


def wav_bytes(seconds, rate=16_000, channels=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.zeros(int(seconds * rate) * channels, dtype=np.int16).tobytes())
    return buf.getvalue()


def make_folder(tmp_path, clips=("c1",), seconds=150, labels=LABELS, rows=None):
    for c in clips:
        (tmp_path / f"{c}.wav").write_bytes(wav_bytes(seconds))
        (tmp_path / f"{c}.txt").write_text(labels, encoding="utf-8")
        (tmp_path / f"{c}.ref.txt").write_text(REFERENCE, encoding="utf-8")
    rows = rows or [f"{c},s{i},lower,quiet,yes," for i, c in enumerate(clips)]
    (tmp_path / "manifest.csv").write_text("clip,speaker,voice,room,deliberate_fillers,notes\n" + "\n".join(rows),
                                           encoding="utf-8")
    return tmp_path


def test_check_passes_a_complete_folder_and_notes_what_the_study_needs(tmp_path):
    problems, notes = study.check(make_folder(tmp_path))
    assert problems == []
    assert any("10" in n for n in notes) and any("noisy" in n for n in notes) and not any("voice" in n or "speaker" in n for n in notes)


def test_check_finds_missing_and_wrong_files(tmp_path):
    folder = make_folder(tmp_path, clips=("c1", "c2"), rows=["c1,s1,lower,quiet,yes,", "c3,s2,higher,noisy,no,"])
    (folder / "c2.ref.txt").unlink()
    (folder / "c1.wav").write_bytes(wav_bytes(150, rate=44_100))
    problems, _ = study.check(folder)
    text = "\n".join(problems)
    assert "c1.wav: not 16 kHz mono 16-bit" in text
    assert "c2: no row in manifest.csv" in text and "c2: c2.ref.txt" in text
    assert "c3: in manifest.csv but there's no c3.wav" in text


def test_compare_needs_both_transcripts_then_writes_the_results(tmp_path, monkeypatch):
    folder = make_folder(tmp_path / "study", clips=("c1",)) if (tmp_path / "study").mkdir() is None else None
    monkeypatch.setattr(study, "TRANSCRIPTS", tmp_path / "transcripts")
    assert study.main(["compare", "--dir", str(folder), "--out", str(tmp_path / "out.md")]) == 1
    GOOD.save(study.transcript_path("c1", "crisper"))
    NO_UM.save(study.transcript_path("c1", "whisper"))
    assert study.main(["compare", "--dir", str(folder), "--out", str(tmp_path / "out.md")]) == 0
    assert "| Filler recall (certain + likely) |  | 50% | 100% |" in (tmp_path / "out.md").read_text(encoding="utf-8")


def test_compare_keeps_the_weight_section_and_leaves_out_voice_labels(tmp_path, monkeypatch):
    # make_folder's manifest still has the old speaker and voice columns: they are ignored.
    folder = make_folder(tmp_path / "study") if (tmp_path / "study").mkdir() is None else None
    monkeypatch.setattr(study, "TRANSCRIPTS", tmp_path / "transcripts")
    GOOD.save(study.transcript_path("c1", "crisper"))
    NO_UM.save(study.transcript_path("c1", "whisper"))
    out = tmp_path / "out.md"
    out.write_text("# old\n\n## Weight sensitivity\n\nkept table\n", encoding="utf-8")
    assert study.main(["compare", "--dir", str(folder), "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "By voice" not in text and "| Voice" not in text and "lower" not in text
    assert study.VOICE_LABELS_NOTE in text
    assert text.count("## Weight sensitivity") == 1 and "kept table" in text and "# old" not in text
