"""Transcript building from CrisperWhisper words (spec 4.3 and 6.4)."""

from dataclasses import dataclass

import pytest

from analysis.transcript import Transcript, build_segments, classify, normalise


@dataclass
class W:
    word: str
    start: float | None
    end: float | None
    probability: float | None = 0.9


@pytest.mark.parametrize("token, kind", [
    ("hello", "word"), ("Hello,", "word"), ("[um]", "filler"), ("[UH]", "filler"), ("[um],", "filler"),
    ("um", "filler"), ("Uh,", "filler"), ("hmm.", "filler"), ("[laughter]", "event"), ("[cough]", "event"),
    ("th-", "cutoff"), ("we-,", "cutoff"), ("-", "word"), ("well-known", "word"), ("[]", "event"),
])
def test_tokens_are_classified_from_their_text(token, kind):
    assert classify(token) == kind


def test_normalise_drops_brackets_case_and_punctuation():
    assert normalise("[Um],") == "um"
    assert normalise("don't.") == "don't"


def test_events_are_kept_apart_and_late_words_dropped():
    raw = [W(" So", 0.0, 0.3), W("[um]", 0.31, 0.6, 0.512345), W("[laughter]", 0.7, 1.2), W("we", 1.3, 1.5),
           W("th-", 1.6, 1.7), W("this.", 1.8, 2.4), W("ghost", 10.0, 10.5), W("missing", None, None)]
    t = Transcript.from_words(raw, text=" So um we this. ", model="crisperwhisper-medium", model_version="2.1.0",
                              duration_s=5.0)
    assert [w["w"] for w in t.words] == ["So", "[um]", "we", "th-", "this."]
    assert [w["kind"] for w in t.words] == ["word", "filler", "word", "cutoff", "word"]
    assert t.words[1]["p"] == 0.512
    assert t.events == [{"w": "[laughter]", "s": 0.7, "e": 1.2}]
    assert t.text == "So um we this."
    assert t.summary() == {"duration_s": 5.0, "words": 3, "fillers": 1, "cutoffs": 1, "events": 1, "segments": 1,
                           "filler_words": {"um": 1}}


def test_word_ends_are_clamped_to_the_audio():
    t = Transcript.from_words([W("end", 4.9, 5.4)], text="end", model="m", model_version=None, duration_s=5.0)
    assert t.words[0]["e"] == 5.0


def test_segments_split_on_sentence_punctuation_and_long_gaps():
    words = [{"w": w, "s": s, "e": e, "p": 0.9, "kind": "word"} for w, s, e in [
        ("Hello", 0.0, 0.4), ("there.", 0.5, 0.9), ("Is", 1.0, 1.2), ("it", 1.3, 1.4), ("working?", 1.5, 2.0),
        ("Yes", 2.1, 2.4), ("after", 4.0, 4.3), ("a", 4.4, 4.5), ('pause."', 4.6, 5.0), ("tail", 5.1, 5.3)]]
    assert build_segments(words) == [
        {"s": 0.0, "e": 0.9, "text": "Hello there."},
        {"s": 1.0, "e": 2.0, "text": "Is it working?"},
        {"s": 2.1, "e": 2.4, "text": "Yes"},
        {"s": 4.0, "e": 5.0, "text": 'after a pause."'},
        {"s": 5.1, "e": 5.3, "text": "tail"},
    ]


def test_save_load_and_row(tmp_path):
    t = Transcript.from_words([W("Hi.", 0.0, 0.5)], text="Hi.", model="crisperwhisper-medium",
                              model_version="2.1.0", duration_s=1.0)
    path = t.save(tmp_path / "nested" / "clip.json")
    assert Transcript.load(path) == t
    row = t.row("s1", "u1")
    assert row["session_id"] == "s1" and row["user_id"] == "u1"
    assert set(row) == {"session_id", "user_id", "model", "model_version", "language", "duration_s", "text",
                        "words", "events", "segments"}
