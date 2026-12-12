"""Scoring, observations, summary and recommendations (spec 6.10 to 6.13; tests in 10.1)."""

import re

import numpy as np
import pytest

from analysis import feedback, result, score
from analysis.feedback import Context
from analysis.quality import Quality
from analysis.score import Rates, ramp
from analysis.transcript import Transcript

CFG = score.load_config()


def rates(**kw) -> Rates:
    base = dict(minutes=5.0, wpm=140, consistency=80, definite_pm=0.0, half_pm=0.0, boundary_pm=4.0,
                long_mid_pm=0.0, continuity=80, pitch_st=6.0, loudness_db=10.0)
    return Rates(**{**base, **kw})


# -- ramp and subscores ---------------------------------------------------------------

def test_ramp_rises_falls_and_clamps():
    assert ramp(5, 0, 10) == 0.5 and ramp(-1, 0, 10) == 0 and ramp(11, 0, 10) == 1
    assert ramp(2, 8, 1) == pytest.approx(6 / 7) and ramp(9, 8, 1) == 0 and ramp(0.5, 8, 1) == 1
    assert ramp(3, 3, 3) == 1 and ramp(2, 3, 3) == 0


# speech-v2.1: full marks from 120 to 160 wpm, 0 at 90 and 200 (speech-v2: 110 to 160, 0 at 80 and 210).
@pytest.mark.parametrize("wpm, band", [(120, 100), (160, 100), (140, 100), (105, 50), (110, 200 / 3), (90, 0),
                                       (60, 0), (180, 50), (200, 0), (230, 0)])
def test_pace_band(wpm, band):
    assert score.pace(rates(wpm=wpm, consistency=80), CFG) == round(0.75 * band + 25)


# speech-v2.1: consistency gives full marks from 80% (was 70%), none at 50% or below (was 40%).
@pytest.mark.parametrize("consistency, part", [(50, 0), (65, 50), (80, 100), (95, 100), (20, 0)])
def test_pace_consistency_part(consistency, part):
    assert score.pace(rates(consistency=consistency), CFG) == round(75 + 0.25 * part)


def test_pace_without_consistency_uses_the_band_alone():
    assert score.pace(rates(wpm=105, consistency=None), CFG) == 50
    assert score.pace(rates(wpm=None), CFG) is None


# speech-v2.1: full marks at 0.5 events a minute or fewer (speech-v2: 1), 0 at 12 or more.
@pytest.mark.parametrize("definite, half, expected", [(0.5, 0, 100), (0, 0, 100), (1, 0, round(100 * 11 / 11.5)),
                                                      (12, 0, 0), (14, 0, 0), (6.25, 0, 50), (0, 12.5, 50),
                                                      (2, 0, round(100 * 10 / 11.5)), (3, 3, round(100 * 7.5 / 11.5)),
                                                      (6, 0, round(100 * 6 / 11.5))])
def test_fluency(definite, half, expected):
    assert score.fluency(rates(definite_pm=definite, half_pm=half), CFG) == expected


# speech-v2.1: full marks need 4 boundary pauses a minute; with 1 or fewer, 40 off (speech-v2: 2, 30 off).
@pytest.mark.parametrize("kw, expected", [
    ({}, 100),
    ({"boundary_pm": 1}, 60),
    ({"boundary_pm": 0.5}, 60),
    ({"boundary_pm": 2.5}, 80),
    ({"long_mid_pm": 1.5}, 50),
    ({"long_mid_pm": 0.9}, 75),
    ({"continuity": 96}, 80),
    ({"continuity": 95}, 100),
    ({"long_mid_pm": 2, "boundary_pm": 0, "continuity": 99}, 0),
])
def test_pausing(kw, expected):
    assert score.pausing(rates(**kw), CFG) == expected


# speech-v2.1: pitch 3 -> 8 semitones (was 2 -> 6), loudness 5 -> 12 dB (was 4 -> 10).
@pytest.mark.parametrize("st, db, expected", [(8, 12, 100), (3, 5, 0), (5.5, 8.5, 50), (10, 2, 80), (1, 14, 20),
                                              (5.5, None, 40)])
def test_vocal_variety(st, db, expected):
    assert score.vocal_variety(rates(pitch_st=st, loudness_db=db), CFG) == expected


def test_vocal_variety_needs_pitch():
    assert score.vocal_variety(rates(pitch_st=None), CFG) is None


def test_the_weighted_total_and_missing_subscores():
    subs = {"pace": 100, "fluency": 80, "pausing": 60, "vocal_variety": 40}
    assert score.total(subs, CFG) == round(0.30 * 100 + 0.35 * 80 + 0.15 * 60 + 0.20 * 40)
    without_voice = {**subs, "vocal_variety": None}
    assert score.total(without_voice, CFG) == round((0.30 * 100 + 0.35 * 80 + 0.15 * 60) / 0.80)
    assert score.total(dict.fromkeys(subs), CFG) is None


def test_the_settings_file_has_the_version_and_weights_that_sum_to_one():
    assert CFG["version"] == "speech-v2.1"
    assert sum(CFG["weights"].values()) == pytest.approx(1.0)


# -- crafted measures -------------------------------------------------------------------

def make_measures(*, wpm=140, consistency=80, span=300.0, pauses=(), fillers=(), repeats=(), false_starts=(),
                  segments=None, fastest=None, openers=(), definite=None, reading="") -> dict:
    fillers = [dict(f) for f in fillers]
    definite = sum(1 for f in fillers if f["certain"]) if definite is None else definite
    contextual = len(fillers) - definite if fillers else 0
    minutes = span / 60
    pauses = [dict(p) for p in pauses]
    continuity = round(100 * (span - sum(p["d"] for p in pauses)) / span)
    metric = lambda v, label="measured", **kw: {"value": v, "label": label, **kw}  # noqa: E731
    return {
        "speaking_span_s": span,
        "metrics": {
            "avg_wpm": metric(wpm), "pace_consistency": metric(consistency),
            "fillers_total": metric(len(fillers), definite=definite, contextual=contextual,
                                    per_min=round(len(fillers) / minutes, 2), per_word=None),
            "fillers_certain": metric(definite), "fillers_likely": metric(contextual, "estimated"),
            "repeats": metric(len(repeats)), "false_starts": metric(len(false_starts)),
            "pauses": metric(len(pauses)), "long_pauses": metric(sum(p["d"] > 2 for p in pauses)),
            "longest_pause": metric(max((p["d"] for p in pauses), default=0.0)),
            "articulation_rate": metric(None), "speech_continuity": metric(continuity),
            "hesitations": metric(0, "estimated"),
        },
        "fillers_by_word": {}, "fillers_by_word_split": {},
        "pace_segments": segments or [], "pace_fastest_segment": fastest, "pace_reading": reading,
        "events": {"fillers": fillers, "repeats": list(repeats), "false_starts": list(false_starts),
                   "pauses": pauses, "hesitations": []},
        "openers": [{"w": w, "s": float(i * 10)} for i, w in enumerate(openers)],
    }


def pause(s, d, boundary):
    return {"s": s, "e": round(s + d, 2), "d": d, "boundary": boundary}


def filler(s, w="um", certain=True):
    return {"w": w, "s": s, "e": s + 0.3, "certain": certain, "group": "definite" if certain else "like"}


def seg(k, wpm, words=40):
    return {"s": k * 20.0, "e": (k + 1) * 20.0, "wpm": wpm, "words": words}


def voice_windows(pitch=(), loud=()):
    return {"metrics": {}, "windows": {
        "pitch": [{"s": s, "e": s + 45, "range_st": st} for s, st in pitch],
        "loudness": [{"s": s, "e": s + 20, "rel_db": db} for s, db in loud]}}


WORDS = [{"w": w, "s": 10.0 + i * 0.3, "e": 10.2 + i * 0.3, "p": 0.9, "kind": "word"}
         for i, w in enumerate("Our second priority is growth.".split())]


def types(measures, voice=None, words=()):
    return [o["type"] for o in feedback.find_observations(measures, voice, list(words), CFG)]


# -- observations --------------------------------------------------------------------------

def test_strong_pause_quotes_the_next_words():
    found = feedback.find_observations(make_measures(pauses=[pause(8.5, 1.5, True)]), None, WORDS, CFG)
    assert [(o["type"], o["positive"], o["severity"]) for o in found] == [("strong_pause", True, 1)]
    assert found[0]["text"] == "Strong pause before you said “Our second priority is…”"
    for p in (pause(8, 0.8, True), pause(8, 3.5, True), pause(8, 1.5, False)):
        assert types(make_measures(pauses=[p]), words=WORDS) == []


def test_hesitation_pause():
    found = feedback.find_observations(make_measures(pauses=[pause(20, 2.6, False)]), None, [], CFG)
    assert found[0]["type"] == "hesitation_pause" and found[0]["text"] == "2.6-second pause in the middle of a sentence"
    assert types(make_measures(pauses=[pause(20, 1.9, False)])) == []


def test_fast_and_slow_sections():
    m = make_measures(wpm=130, segments=[seg(0, 180), seg(1, 165), seg(2, 92), seg(3, 101), seg(4, 60, words=5)])
    found = feedback.find_observations(m, None, [], CFG)
    assert [(o["type"], o["text"]) for o in found] == [
        ("fast_section", "Pace rose to about 180 wpm during this part"), ("slow_section", "Pace dropped to about 92 wpm here")]


def test_touching_fast_sections_merge():
    found = feedback.find_observations(make_measures(wpm=130, segments=[seg(0, 175), seg(1, 190)]), None, [], CFG)
    assert len(found) == 1 and (found[0]["t"], found[0]["t_end"]) == (0, 40) and "190 wpm" in found[0]["text"]


def test_filler_clusters():
    four = [filler(10), filler(15), filler(20), filler(30, "like", False)]
    found = feedback.find_observations(make_measures(fillers=four), None, [], CFG)
    assert [(o["type"], o["severity"]) for o in found] == [("filler_cluster", 2)]
    assert found[0]["text"] == "4 filler words in 30 seconds. You said “um” ×3, “like”"
    five = feedback.find_observations(make_measures(fillers=[filler(10 + k * 4) for k in range(5)]), None, [], CFG)
    assert five[0]["severity"] == 3
    assert types(make_measures(fillers=[filler(10), filler(30), filler(50)])) == []


def test_repeated_openers():
    found = feedback.find_observations(make_measures(openers=["so", "so", "so", "and"]), None, [], CFG)
    assert [o["text"] for o in found] == ["You said “So” to start three sentences in a row"]
    assert types(make_measures(openers=["so", "so", "and", "so"])) == []


def test_repetition():
    m = make_measures(repeats=[{"w": "we", "s": 40.0, "e": 40.5, "n": 1}],
                      false_starts=[{"w": "th-", "s": 48.0, "e": 48.2}])
    found = feedback.find_observations(m, None, [], CFG)
    assert [o["text"] for o in found] == ["Several restarts here. You said “we we”, “th-”"]
    apart = make_measures(repeats=[{"w": "we", "s": 40.0, "e": 40.5, "n": 1}],
                          false_starts=[{"w": "th-", "s": 60.0, "e": 60.2}])
    assert types(apart) == []


def test_monotone_and_quiet_windows():
    v = voice_windows(pitch=[(0, 1.5), (15, 1.8), (30, 2.5), (60, None)], loud=[(0, -11), (10, -9)])
    found = feedback.find_observations(make_measures(), v, [], CFG)
    assert [(o["type"], o["t"], o["t_end"]) for o in found] == [("monotone_stretch", 0, 60), ("quiet_section", 0, 20)]
    assert found[0]["text"] == "Your voice stayed flat for about 60 seconds"


def test_selection_keeps_eight_with_one_positive_sorted_by_time():
    pauses = [pause(10 + k * 20, 2.5 + k * 0.1, False) for k in range(10)] + [pause(5, 1.3, True)]
    shown = feedback.observations(make_measures(pauses=pauses), None, WORDS, CFG)
    assert len(shown) == 8
    assert sum(o["positive"] for o in shown) == 1
    assert [o["t"] for o in shown] == sorted(o["t"] for o in shown)
    assert all("_effect" not in o for o in shown)
    # the strongest negatives stay: the shortest mid-sentence pauses are the ones dropped
    kept = sorted(o["t_end"] - o["t"] for o in shown if not o["positive"])
    assert kept[0] == pytest.approx(2.5 + 0.3)


# -- summary and strengths ----------------------------------------------------------------------

def test_summary_starts_with_the_weakest_subscore():
    m = make_measures(wpm=132, reading="Your pace stayed close to 132 wpm, with one faster section near the middle.")
    subs = {"pace": 95, "fluency": 100, "pausing": 90, "vocal_variety": 40}
    text = feedback.summary(subs, m, rates(), CFG)
    first, second = text.split(". ", 1)
    assert first == "Your voice stayed fairly flat"
    assert second == "You paused well between ideas, and your pace was mostly steady at 132 wpm, " \
                     "with one faster section near the middle."


def test_summary_wording_for_weak_areas():
    m = make_measures(wpm=175, fillers=[filler(k * 10.0) for k in range(30)])
    subs = {"pace": 40, "fluency": 10, "pausing": 50, "vocal_variety": 90}
    text = feedback.summary(subs, m, rates(boundary_pm=0.5), CFG)
    assert text.startswith("Filler words came up often, about 6 a minute.")
    assert "You spoke quickly, at about 175 wpm, and you rarely paused between ideas." in text


def test_strengths_are_the_two_best_subscores_of_70_or_more():
    m = make_measures(wpm=135)
    assert feedback.strengths({"pace": 90, "fluency": 100, "pausing": 75, "vocal_variety": 50}, m, CFG) == [
        "No filler words", "A comfortable pace of about 135 wpm"]
    assert feedback.strengths({"pace": 60, "fluency": 69, "pausing": None, "vocal_variety": 10}, m, CFG) == []


# -- recommendations ---------------------------------------------------------------------------------

ALL_WEAK = {"pace": 50, "fluency": 40, "pausing": 30, "vocal_variety": 20}


def triggers(measures, subs, r, found=()):
    return [c[0] for c in feedback._candidates(measures, subs, r, list(found), CFG)]


def test_each_trigger_fires_on_its_case_only():
    calm = make_measures()
    good = {"pace": 100, "fluency": 100, "pausing": 100, "vocal_variety": 100}
    assert triggers(calm, good, rates()) == []
    assert triggers(make_measures(wpm=170), good, rates()) == ["slow_pace"]
    assert triggers(make_measures(wpm=105), good, rates()) == ["raise_pace"]
    assert triggers(make_measures(wpm=115), good, rates()) == []  # speech-v2: only below 110
    assert triggers(make_measures(consistency=50), good, rates()) == ["even_pace"]
    last_fast = make_measures(segments=[seg(0, 130), seg(1, 130), seg(2, 150)], fastest=2)
    assert triggers(last_fast, good, rates()) == ["slow_close"]
    assert triggers(calm, {**good, "fluency": 60}, rates()) == ["replace_fillers"]
    opener = [{"type": "repeated_opener", "text": "You said “So” to start three sentences in a row"}]
    assert triggers(calm, good, rates(), opener) == ["vary_openers"]
    assert triggers(calm, good, rates(boundary_pm=0.8)) == ["pause_after_ideas"]
    assert triggers(calm, good, rates(long_mid_pm=0.6)) == ["prepare_transitions"]
    assert triggers(calm, good, rates(long_mid_pm=0.4)) == []  # speech-v2: from 0.6 a minute
    assert triggers(calm, {**good, "vocal_variety": 50}, rates(pitch_st=3.0)) == ["vary_voice"]
    # a section above max(170, average x 1.2) that isn't the last one
    middle_fast = make_measures(segments=[seg(0, 130), seg(1, 180), seg(2, 130)], fastest=1)
    assert triggers(middle_fast, good, rates()) == ["slow_sections"]
    # 169 is above average x 1.2 (168) but not above 170: no trigger
    assert triggers(make_measures(segments=[seg(0, 130), seg(1, 169), seg(2, 130)], fastest=1), good, rates()) == []
    # too few words in the segment to count, as for the observation
    assert triggers(make_measures(segments=[seg(0, 130), seg(1, 190, words=5), seg(2, 130)], fastest=1), good,
                    rates()) == []


def test_slow_sections_text_names_the_fastest_pace():
    m = make_measures(segments=[seg(0, 130), seg(1, 180), seg(2, 190), seg(3, 130)], fastest=2)
    key, area, title, short, long = feedback._texts("slow_sections", m, rates(), [], CFG)
    assert (area, title) == ("steady_pace", "Slow down in faster sections")
    assert long.startswith("Two parts of your talk reached about 190 wpm, against your average of 140.")


def obs(kind, severity, effect=0.5, t=10.0, positive=False):
    return {"t": t, "t_end": t + 5, "type": kind, "severity": severity, "positive": positive,
            "text": "", "metric": "", "_effect": effect}


def test_a_severity_2_observation_gives_a_recommendation_when_no_trigger_fires():
    calm = make_measures()
    good = {"pace": 100, "fluency": 100, "pausing": 100, "vocal_variety": 100}
    assert feedback.recommendations(calm, good, rates(), [], cfg=CFG) == []
    assert feedback.recommendations(calm, good, rates(), [obs("repetition", 1), obs("strong_pause", 1, positive=True)],
                                    cfg=CFG) == []
    recs = feedback.recommendations(calm, good, rates(), [obs("monotone_stretch", 2, 0.9), obs("filler_cluster", 3, 0.1)],
                                    cfg=CFG)
    assert [r["trigger"] for r in recs] == ["replace_fillers"]  # the top one: severity first
    recs = feedback.recommendations(calm, good, rates(), [obs("monotone_stretch", 2, 0.2), obs("hesitation_pause", 2, 0.8)],
                                    cfg=CFG)
    assert [(r["trigger"], r["area"]) for r in recs] == [("prepare_transitions", "pausing")]
    assert len(recs[0]["exercises"]) == 2


def test_the_fallback_is_not_used_when_a_trigger_fired():
    m = make_measures(wpm=170)
    good = {"pace": 90, "fluency": 100, "pausing": 100, "vocal_variety": 100}
    recs = feedback.recommendations(m, good, rates(), [obs("filler_cluster", 3)], cfg=CFG)
    assert [r["trigger"] for r in recs] == ["slow_pace"]


def test_every_text_fits_its_length_limit():
    m = make_measures(wpm=170, consistency=50, segments=[seg(0, 130), seg(1, 130), seg(2, 210)], fastest=2,
                      pauses=[pause(20, 2.5, False)], fillers=[filler(5)])
    opener = [{"type": "repeated_opener", "text": "You said “Basically” to start four sentences in a row"}]
    cands = feedback._candidates(m, ALL_WEAK, rates(boundary_pm=0.5, long_mid_pm=0.7, pitch_st=2.5), opener, CFG)
    assert len(cands) == 9  # all but raise_pace (pace can't be both fast and slow)
    count = lambda text: len(re.findall(r"[\w’'-]+", text))  # noqa: E731
    for key, _, title, short, long in cands:
        assert count(short) <= 15, (key, short)
        assert count(long) <= 35, (key, long)


def test_one_recommendation_per_area_ranked_by_weighted_gap():
    m = make_measures(wpm=170, pauses=[pause(20, 2.5, False)])
    recs = feedback.recommendations(m, ALL_WEAK, rates(boundary_pm=0.5, long_mid_pm=0.7, pitch_st=2.5), [],
                                    cfg=CFG)
    # gaps x weights: fluency 60*.35=21, pace 50*.30=15, pausing 70*.15=10.5, vocal 80*.20=16
    assert [r["area"] for r in recs] == ["filler_words", "vocal_variety", "steady_pace"]
    assert [r["trigger"] for r in recs] == ["replace_fillers", "vary_voice", "slow_pace"]


def test_concise_cues_choose_the_short_text():
    m = make_measures(wpm=170)
    short = feedback.recommendations(m, ALL_WEAK, rates(), [], Context(concise_cues=True), CFG)[0]
    long = feedback.recommendations(m, ALL_WEAK, rates(), [], Context(concise_cues=False), CFG)[0]
    assert short["text"] == short["text_short"] != long["text"] == long["text_long"]


PAUSING_CATALOG = tuple(
    {"id": i, "focus_area": "pausing", "skill_levels": levels, "sort_order": n}
    for n, (i, levels) in enumerate([
        ("pause-after-a-question", ["beginner", "intermediate"]), ("the-power-pause", ["beginner", "intermediate"]),
        ("breathe-at-full-stops", ["beginner", "intermediate", "advanced"]),
        ("silent-slide-change", ["beginner", "intermediate", "advanced"]),
        ("comfortable-silence", ["intermediate", "advanced"]), ("pause-for-emphasis", ["intermediate", "advanced"]),
    ], start=1))


@pytest.mark.parametrize("level, expected", [
    ("beginner", ["the-power-pause", "pause-after-a-question"]),
    ("intermediate", ["the-power-pause", "pause-for-emphasis"]),
    ("advanced", ["pause-for-emphasis", "breathe-at-full-stops"]),
])
def test_exercises_match_the_users_level(level, expected):
    ctx = Context(skill_level=level, catalog=PAUSING_CATALOG)
    assert feedback.exercises_for("pause_after_ideas", "pausing", ctx, CFG) == expected


def test_without_the_catalogue_the_preferred_exercises_are_used():
    assert feedback.exercises_for("pause_after_ideas", "pausing", Context(), CFG) == [
        "the-power-pause", "pause-for-emphasis"]


# -- the result ------------------------------------------------------------------------------------

def test_the_result_follows_the_contract_and_feeds_module_2():
    from app.services.content.coaching import snapshot_from_results

    words = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.3, "p": 0.9, "kind": "word"}
             for i, w in enumerate(("We grew fast this year. " * 40).split())]
    t = Transcript(model="turbo", model_version=None, language="en", duration_s=70.0, text="", words=words)
    from analysis.measure import measure
    from analysis.vad import SpeechMap
    m = measure(t, np.zeros(70 * 16000, np.float32), SpeechMap(np.zeros(0, np.float32), np.zeros(0, bool)))
    q = Quality(confidence="high", warnings=[], error=None, speech_ratio=0.9, speech_s=60.0, snr_db=30.0,
                loudness_dbfs=-20.0, clipping_ratio=0.0)
    r = result.build(t, q, m, None)
    for key in ("schema", "scoring_version", "status", "unavailable_reason", "duration_s", "speaking_span_s",
                "quality", "metrics", "fillers_by_word", "pace_segments", "subscores", "score", "summary",
                "strengths", "observations", "recommendations"):
        assert key in r, key
    assert (r["schema"], r["status"], r["scoring_version"]) == ("speech-result-1", "ok", "speech-v2.1")
    assert r["subscores"]["vocal_variety"] is None and r["score"] is not None
    assert r["quality"]["confidence"] == "high"
    assert {"pitch_variation", "pitch_range", "loudness_variation"}.isdisjoint(r["metrics"])  # no voice given
    snap = snapshot_from_results([{"session_id": "s1", "module": "speech", "score": r["score"], "metrics": r,
                                   "created_at": "2026-12-09"}])
    assert snap.scores == {"speech": float(r["score"])}
    assert snap.metrics["wpm"] == r["wpm"] and snap.metrics["pause_ratio"] == r["pause_ratio"]
    assert "filler_per_min" in snap.metrics
