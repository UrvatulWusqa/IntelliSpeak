"""Weight sensitivity (analysis.dev.weights): weight sets, ranking, tau-b and the results section."""

import pytest

from analysis.dev import weights as w
from analysis.score import load_config

BASE = {"pace": 30.0, "fluency": 35.0, "pausing": 15.0, "vocal_variety": 20.0}


def test_one_weight_moves_and_the_rest_keep_their_proportions():
    up = w.shifted(BASE, "fluency", 10)
    assert up["fluency"] == 45 and sum(up.values()) == pytest.approx(100)
    assert up["pace"] / up["pausing"] == pytest.approx(30 / 15)
    down = w.shifted(BASE, "pausing", -10)
    assert down["pausing"] == 5 and sum(down.values()) == pytest.approx(100)
    assert down["pace"] == pytest.approx(30 * 95 / 85)


def test_the_ten_weight_sets():
    sets = w.weight_sets(BASE)
    assert [name for name, _ in sets][:4] == ["current", "equal", "pace +10", "pace −10"]
    assert len(sets) == 10 and all(sum(ws.values()) == pytest.approx(100) for _, ws in sets)
    assert w.label(dict(sets[1][1])) == "25/25/25/25"


def test_ranks_share_ties_and_one_is_best():
    assert w.ranks([90, 70, 70, 50]) == [1, 2, 2, 4]


def test_kendall_tau_b():
    assert w.kendall_tau_b([1, 2, 3, 4], [10, 20, 30, 40]) == 1
    assert w.kendall_tau_b([1, 2, 3, 4], [4, 3, 2, 1]) == -1
    assert w.kendall_tau_b([1, 2, 3, 4], [1, 3, 2, 4]) == pytest.approx(4 / 6)
    # tau-b with a tie in one ranking: (C - D) / sqrt((C + D + Tx)(C + D + Ty))
    assert w.kendall_tau_b([1, 2, 3], [1, 1, 3]) == pytest.approx(2 / (3 * 2) ** 0.5)


def test_a_talk_weak_in_one_area_climbs_when_that_area_counts_less():
    cfg = load_config()
    talks = [w.Talk("steady", {"pace": 80, "fluency": 80, "pausing": 80, "vocal_variety": 80}),
             w.Talk("fluent", {"pace": 75, "fluency": 95, "pausing": 70, "vocal_variety": 60}),
             w.Talk("hesitant", {"pace": 100, "fluency": 20, "pausing": 100, "vocal_variety": 100}),
             w.Talk("plain", {"pace": 70, "fluency": 70, "pausing": 70, "vocal_variety": 70})]
    result = w.analyse(talks, cfg)
    current = result["sets"][0]
    assert current["name"] == "current" and current["tau"] == 1 and current["moves"] == []
    down = next(s for s in result["sets"] if s["name"] == "fluency −10")
    assert down["scores"][2] > current["scores"][2]
    moves = {m["talk"]: m for s in result["sets"] for m in s["moves"]}
    assert "hesitant" in moves and "fluency" in moves["hesitant"]["why"]


def test_the_section_is_replaced_in_place_and_kept_by_study_compare():
    doc = "# Results\n\nintro\n\n## Weight sensitivity\n\nold\n\n## Per clip\n\nrows\n"
    new = w.replace_section(doc, "## Weight sensitivity\n\nnew\n")
    assert "old" not in new and "new" in new and new.index("new") < new.index("## Per clip")
    assert w.extract_section(new) == "## Weight sensitivity\n\nnew\n\n"
    assert w.replace_section("# Results\n", "## Weight sensitivity\n\nx\n").endswith("## Weight sensitivity\n\nx\n")
    assert w.extract_section("# Results\n") is None
