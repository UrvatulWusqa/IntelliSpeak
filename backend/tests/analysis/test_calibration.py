"""Score calibration tools (analysis.dev.calibration, analysis.dev.calibration_grid)."""

import math

import pytest

from analysis.dev import calibration as cal
from analysis.dev import calibration_grid as grid
from analysis.score import Rates, load_config

CFG = load_config()


def test_before_puts_back_speech_v2_where_the_scoring_file_changed():
    before = cal.with_overrides(CFG, cal.BEFORE)
    assert before["version"] == "speech-v2" and CFG["version"] == "speech-v2.1"
    for section, values in cal.BEFORE.items():
        if section == "version":
            continue
        for key, value in values.items():
            assert key in CFG[section] and CFG[section][key] != value and before[section][key] == value
    assert before["weights"] == CFG["weights"] and before["recommendations"] == CFG["recommendations"]
    assert CFG["pace"]["band_full"] == [120, 160]  # the approved variant, not the narrower band


def result(score, vocal=80, recs=()):
    return {"score": score, "subscores": {"pace": 90, "fluency": 90, "pausing": 90, "vocal_variety": vocal},
            "recommendations": list(recs), "strengths": 2}


def test_compare_reports_ranks_tau_targets_and_advice_changes():
    before = {"a": result(95), "b": result(90, recs=["replace_fillers"]), "c": result(80), "d": result(70)}
    after = {"a": result(88), "b": result(70, vocal=40, recs=["vary_voice"]), "c": result(66), "d": result(50)}
    out = cal.compare(before, after)
    assert [r["talk"] for r in out["rows"]] == ["a", "b", "c", "d"]
    assert out["summary"]["tau"] == 1 and out["summary"]["median"] == 68 and out["summary"]["best"] == 88
    assert out["met"] == {"median": True, "best": True, "tau": True}
    b = out["rows"][1]
    assert b["gained"] == ["vary_voice"] and b["lost"] == ["replace_fillers"]
    md = cal.markdown(out, "speech-v2", "speech-v2.1")
    assert "median talk 85 → 68 (target 60–70, met)" in md
    assert "| b | 90 → **70** | 2 → 2 | 90 → 90 | 90 → 90 | 90 → 90 | 80 → 40 | +vary_voice, −replace_fillers |" in md


def test_compare_marks_a_missed_target():
    before = {"a": result(99), "b": result(90), "c": result(85)}
    after = {"a": result(80), "b": result(75), "c": result(72)}
    assert cal.compare(before, after)["met"] == {"median": False, "best": False, "tau": True}


def test_the_grid_holds_the_scoring_files_values():
    assert len(grid.combos()) == math.prod(len(v) for v in grid.GRID.values())
    assert grid.current_values(CFG) in grid.combos()
    applied = grid.apply(CFG, {"pace.band_full": [130, 160]})
    assert applied["pace"]["band_full"] == [130, 160] and CFG["pace"]["band_full"] == [120, 160]


def talk(**kw):
    base = dict(minutes=3.0, wpm=140, consistency=75, definite_pm=1.0, half_pm=1.0, boundary_pm=3.0,
                long_mid_pm=0.0, continuity=75, pitch_st=6.0, loudness_db=9.0)
    return Rates(**{**base, **kw})


def test_search_keeps_the_order_and_counts_who_crosses_the_voice_line():
    rates = {"lively": talk(pitch_st=9.0), "steady": talk(definite_pm=4.0, pitch_st=5.0),
             "flat": talk(definite_pm=6.0, pitch_st=3.5), "halting": talk(definite_pm=9.0, wpm=100)}
    speech_v2 = {f"{s}.{k}": v for s, vals in cal.BEFORE.items() if s != "version" for k, v in vals.items()}
    same = grid.search(rates, CFG, {k: [v] for k, v in speech_v2.items()})
    assert len(same) == 1 and same[0]["tau"] == 1 and same[0]["voice_changes"] == []
    harsh = grid.search(rates, CFG, {**{k: [v] for k, v in speech_v2.items()}, "vocal_variety.pitch_ramp": [[4, 8]]})
    assert "steady" in harsh[0]["voice_changes"]


def test_the_tools_need_the_stored_metrics_first(tmp_path, capsys):
    missing = tmp_path / "none.json"
    assert cal.main(["--metrics", str(missing)]) == 1
    assert grid.main(["--metrics", str(missing)]) == 1
    assert "calibration measure" in capsys.readouterr().err
    with pytest.raises(FileNotFoundError):
        cal.load_metrics(missing)
