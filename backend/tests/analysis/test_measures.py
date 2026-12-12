"""Speech measures (spec 6.5 to 6.7, 6.9; tests in 10.1)."""

import numpy as np
import pytest

from analysis import fillers, hesitations, pace
from analysis.measure import measure, summary
from analysis.transcript import Transcript, classify, segment_ranges, sentence_ends, sentence_ranges
from analysis.vad import SpeechMap

SR = 16_000


def toks(text: str, dur: float = 0.25, gap: float = 0.05, start: float = 0.0) -> list[dict]:
    """Tokens from a script. ``+0.6`` adds that much silence before the next token."""
    words, t, extra = [], start, 0.0
    for part in text.split():
        if part.startswith("+"):
            extra += float(part[1:])
            continue
        t += extra
        extra = 0.0
        words.append({"w": part, "s": round(t, 3), "e": round(t + dur, 3), "p": 0.9, "kind": classify(part)})
        t += dur + gap
    return words


def found(text: str):
    return fillers.analyse(toks(text))


def names(text: str) -> list[tuple[str, bool]]:
    return [(f["w"], f["certain"]) for f in found(text).fillers]


# -- fillers ----------------------------------------------------------------------------

def test_definite_fillers_always_count_and_are_certain():
    assert names("[UM] hi um there [uh] friends.") == [("um", True), ("um", True), ("uh", True)]


def test_urdu_fillers_are_certain():
    result = found("matlab the idea, yaani it works. Acha. Achha fine yani done.")
    assert [f["w"] for f in result.fillers] == ["matlab", "yaani", "acha", "achha", "yani"]
    assert result.certain == 5 and result.likely == 0


@pytest.mark.parametrize("text, expected", [
    ("So, we begin.", ["so"]),
    ("So +0.4 we begin.", ["so"]),
    ("So we begin.", []),
    ("We are so, happy.", []),            # not the first word of the segment
    ("[um] well, we begin.", ["um", "well"]),
    ("So, basically, we begin.", ["so", "basically"]),
    ("Okay. Right, next.", ["okay", "right"]),
    ("Actually help me.", []),
])
def test_sentence_start_fillers(text, expected):
    assert [f["w"] for f in found(text).fillers] == expected


@pytest.mark.parametrize("text, counted", [
    ("it was, like, huge.", True),
    ("it was like +0.4 huge.", True),
    ("it was like huge.", False),
    ("I would like to go.", False),
    ("I would, like, go.", False),
    ("I’d, like, go.", False),
    ("I just, like, left.", False),
    ("I feel, like, tired.", False),
    ("it looked, like, rain.", False),
    ("It is kind of like, a tool.", False),
])
def test_like_rule(text, counted):
    assert (("like", False) in names(text)) is counted


def test_sort_of_like_keeps_the_phrase_rule_but_not_like():
    assert names("Sort of like having a partner.") == [("sort of", False)]
    assert names("It was sort of like a game.") == []


@pytest.mark.parametrize("text, expected", [
    ("and you know, it works.", ["you know"]),
    ("Do you know that it works.", []),
    ("you know, what happened.", []),    # followed by "what"
    ("place. I mean it was hard.", ["i mean"]),
    ("and kind of +0.4 suggest one.", ["kind of"]),
    ("what kind of car.", []),
])
def test_phrase_fillers(text, expected):
    assert [f["w"] for f in found(text).fillers] == expected


def test_certain_and_likely_split_by_word():
    result = found("[um] So, it was, like, um big, like, really.")
    assert (result.certain, result.likely) == (2, 3)
    assert result.by_word() == {"um": 2, "like": 2, "so": 1}
    assert result.by_word_split()["like"] == {"certain": 0, "likely": 2}


# -- repeats, false starts, openers -------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("I would I would forget.", ["i would"]),
    ("the the cat.", ["the"]),
    ("that that is fine.", []),
    ("we had had enough.", []),
    ("the main purpose, [um] the main purpose of it.", ["the main purpose"]),
    ("I did it. It worked.", []),          # not inside one segment
    ("go go go.", ["go", "go"]),
    ("the main, the main purpose.", ["the main"]),
])
def test_repeats(text, expected):
    assert [r["w"] for r in found(text).repeats] == expected


def test_a_repeat_is_timestamped_from_first_to_second_copy():
    words = toks("I would I would forget.")
    rep = fillers.analyse(words).repeats[0]
    assert (rep["s"], rep["e"]) == (words[0]["s"], words[3]["e"])


def test_cutoffs_are_false_starts_and_openers_skip_fillers():
    result = found("[um] So, spe- speak now. Then we end.")
    assert len(result.false_starts) == 1
    assert [o["w"] for o in result.openers] == ["speak", "then"]


def test_segments_split_on_punctuation_and_long_gaps():
    words = toks("one two. three +1.6 four")
    assert segment_ranges(words) == [(0, 2), (2, 3), (3, 4)]


def test_sentences_split_only_on_punctuation():
    words = toks("one two. three +1.6 four five? six")
    assert sentence_ranges(words) == [(0, 2), (2, 5), (5, 6)]
    assert sentence_ends(words) == {1, 4}


def test_openers_come_from_sentences_not_gap_split_segments():
    # The 2 s silence splits a segment but not the sentence, so "and" is not an opener.
    result = found("We start here +2.0 and carry on. We go next. We end.")
    assert [o["w"] for o in result.openers] == ["we", "we", "we"]


def test_a_long_pause_mid_sentence_is_not_a_boundary_pause():
    words = toks("We start here +2.0 and carry on. +1.5 Next one.")
    t = Transcript(model="turbo", model_version=None, language="en", duration_s=12.0, text="", words=words)
    speech = SpeechMap(probs=np.zeros(0, np.float32), mask=np.zeros(0, bool))
    pauses = measure(t, np.zeros(12 * SR, np.float32), speech)["events"]["pauses"]
    assert [(round(p["d"], 2), p["boundary"]) for p in pauses] == [(2.05, False), (1.55, True)]


# -- pace and pauses -----------------------------------------------------------------------

def word(w, s, e, kind="word"):
    return {"w": w, "s": s, "e": e, "p": 0.9, "kind": kind}


TIMELINE = [word("a", 0.0, 0.4), word("b", 0.5, 0.9), word("c", 1.5, 1.9), word("end.", 2.0, 2.4),
            word("d", 4.9, 5.3), word("[um]", 5.4, 5.8, "filler"), word("e", 6.4, 6.8)]


def test_pauses_pace_articulation_and_continuity_on_a_known_timeline():
    p = pace.measure(TIMELINE, sentence_ends={3}, filler_tokens={5})
    assert p.speaking_span_s == 6.8
    assert p.content_words == 6
    assert p.avg_wpm == round(6 / 6.8 * 60)
    assert [(x["d"], x["boundary"]) for x in p.pauses] == [(0.6, False), (2.5, True), (0.6, False)]
    assert len(p.long_pauses) == 1 and p.longest_pause_s == 2.5
    assert p.articulation_wpm == round(6 / (6.8 - 3.7) * 60)
    assert p.continuity_pct == round(100 * (6.8 - 3.7) / 6.8)


@pytest.mark.parametrize("span, n", [(30, 3), (59, 3), (100, 5), (240, 12), (600, 12)])
def test_pace_chart_segment_count(span, n):
    assert pace.chart_segments(span) == n


def test_pace_consistency_formula():
    assert pace.consistency([130, 130, 130]) == 100
    values = [88, 100, 112]
    assert pace.consistency(values) == round(100 * (1 - (np.std(values) / 100) / 0.5))
    assert pace.consistency([10, 100, 190]) == 0
    assert pace.consistency([130, 130]) is None


def steady(seconds: float, rate: float, start: float = 0.0) -> list[dict]:
    step = 1 / rate
    return [word("w", round(start + k * step, 3), round(start + k * step + step * 0.8, 3))
            for k in range(int(seconds * rate))]


def test_an_even_pace_reads_as_steady():
    p = pace.measure(steady(120, 2), set(), set())
    assert p.speaking_span_s == 119.9 and p.avg_wpm == 120 and len(p.segments) == 5  # floor(119.9 / 20)
    assert p.consistency_pct == 100
    assert p.reading == "Your pace stayed close to 120 wpm throughout."


def test_an_uneven_pace_reads_as_varied_and_marks_the_fastest_segment():
    words = steady(60, 1) + steady(60, 3, start=60)
    p = pace.measure(words, set(), set())
    assert p.consistency_pct < 70
    assert p.fastest_segment >= 3 and p.segments[p.fastest_segment]["wpm"] == 180
    assert p.reading.startswith("Your pace varied from about 60 to 180 wpm") and p.reading.endswith("near the end.")


def test_one_faster_section_is_named():
    words = steady(80, 2) + steady(20, 2.6, start=80) + steady(81, 2, start=100)  # 9 segments of about 20 s
    p = pace.measure(words, set(), set())
    assert p.consistency_pct >= 70
    assert p.reading.endswith("with one faster section near the middle.")


def test_too_little_speech_has_no_consistency():
    p = pace.measure(steady(10, 2), set(), set())
    assert p.consistency_pct is None and p.avg_wpm is not None
    assert p.reading.startswith("There wasn’t enough speech")
    empty = pace.measure([], set(), set())
    assert empty.avg_wpm is None and empty.pauses == []


# -- hesitations ----------------------------------------------------------------------------

def test_subtract_removes_spans_from_regions():
    assert hesitations.subtract([(0, 3), (5, 6)], [(0.5, 1), (0.8, 1.5), (5.5, 7)]) == \
        [(0, 0.5), (1.5, 3), (5, 5.5)]


GAP_WORDS = [word("hello", 0.0, 0.5), word("world", 2.0, 2.5)]


def gap_audio(fill: str) -> np.ndarray:
    t = np.arange(int(3 * SR)) / SR
    y = 0.3 * np.sin(2 * np.pi * 150 * t)
    if fill == "silence":
        y[int(0.5 * SR):int(2.0 * SR)] = 0
    return y.astype(np.float32)


def test_a_voiced_gap_is_a_possible_hesitation_and_silence_is_not():
    voiced = lambda clip: 0.9 if np.abs(clip).max() > 0.01 else 0.0  # noqa: E731
    hit = hesitations.find(gap_audio("tone"), [(0, 2.6)], GAP_WORDS, set(), voiced)
    assert len(hit) == 1 and hit[0]["s"] == pytest.approx(0.58) and hit[0]["e"] == pytest.approx(1.92)
    assert hesitations.find(gap_audio("silence"), [(0, 2.6)], GAP_WORDS, set(), voiced) == []


def test_hesitations_skip_filler_neighbours_and_wrong_lengths():
    always = lambda clip: 0.9  # noqa: E731
    assert hesitations.find(gap_audio("tone"), [(0, 2.6)], GAP_WORDS, {1}, always) == []
    near = [word("a", 0.0, 0.5), word("b", 0.8, 1.0)]  # 0.14 s left between them
    assert hesitations.find(gap_audio("tone"), [(0, 1.0)], near, set(), always) == []
    assert hesitations.find(np.zeros(6 * SR, np.float32), [(0, 6)], [], set(), always) == []  # over 3 s


@pytest.mark.pyin
def test_pyin_finds_the_voiced_tone_and_not_noise():
    hit = hesitations.find(gap_audio("tone"), [(0, 2.6)], GAP_WORDS, set())
    assert len(hit) == 1 and hit[0]["voiced"] > 0.5
    rng = np.random.default_rng(1)
    noise = (0.05 * rng.standard_normal(3 * SR)).astype(np.float32)
    assert hesitations.find(noise, [(0, 2.6)], GAP_WORDS, set()) == []


# -- the measure step ---------------------------------------------------------------------------

def test_measure_labels_every_metric_and_summarises_counts():
    words = toks("[um] So, it was, like, big. I would I would go +0.6 spe- speak now. Acha done.")
    t = Transcript(model="turbo", model_version=None, language="en", duration_s=10.0, text="", words=words)
    speech = SpeechMap(probs=np.zeros(0, np.float32), mask=np.zeros(0, bool))
    out = measure(t, np.zeros(10 * SR, np.float32), speech)
    labels = {k: v["label"] for k, v in out["metrics"].items()}
    assert set(labels.values()) == {"measured", "estimated"}
    assert labels["fillers_likely"] == labels["hesitations"] == "estimated"
    assert labels["fillers_certain"] == labels["avg_wpm"] == "measured"
    total = out["metrics"]["fillers_total"]
    assert (total["value"], total["definite"], total["contextual"]) == (4, 2, 2)
    assert out["metrics"]["repeats"]["value"] == 1 and out["metrics"]["false_starts"]["value"] == 1
    # content words: everything of kind word except the counted fillers
    assert out["content_words"] == sum(1 for w in words if w["kind"] == "word") - 3
    s = summary(out)
    assert s["fillers"] == "4 (2 certain, 2 likely)" and s["hesitations"] == 0
