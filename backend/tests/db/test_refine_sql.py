"""save_refine_exchange, apply_refine_proposal and save_points (spec 6.4, 6.6)."""

import json
from datetime import datetime, timezone

import psycopg
import pytest

pytestmark = pytest.mark.db

SCRIPT = "Think about bed. One video turns into ten. That is why mornings feel hard."


def deck(db, user, **cols):
    deck_id = db.new_presentation(user, status="ready", **cols)
    slide = db.new_slide(user, deck_id, 1, title="Sleep", bullets=["One", "Two"], script=SCRIPT,
                         talking_points=["a", "b", "c"], layout="points")
    return deck_id, slide


def exchange(db, user, slide, proposal=None, selection=None, at=None):
    at = at or datetime.now(timezone.utc)
    with db.as_role("service_role"):
        return db.one(
            "select public.save_refine_exchange(%s, %s, %s::jsonb, %s::jsonb, %s)",
            (slide, user, json.dumps({"content": "Make it shorter", "selection": selection}),
             json.dumps({"content": "Here you go.", "proposal": proposal}), at),
        )


def apply(db, user, message):
    with db.as_role("service_role"):
        return db.one("select public.apply_refine_proposal(%s, %s)", (message, user))


def slide_row(db, slide):
    return db.one("select title, bullets, script, points_stale from public.presentation_slides where id = %s", (slide,))


def state(db, message):
    return db.one("select proposal_state from public.refine_messages where id = %s", (message,))


def raised(fn, kind=psycopg.errors.RaiseException):
    with pytest.raises(kind) as exc:
        fn()
    return exc.value.diag.message_primary


@pytest.mark.parametrize("text, needle, expected", [
    ("abcab", "ab", None), ("xaby", "ab", 2), ("aaa", "aa", None), ("abc", "", None), ("abc", "zz", None),
    ("héllo wörld", "wörld", 7),
])
def test_unique_position(db, text, needle, expected):
    assert db.one("select public.unique_position(%s, %s)", (text, needle)) == expected


def test_an_exchange_saves_both_messages_in_order(db):
    user = db.new_user()
    _, slide = deck(db, user)
    rows = exchange(db, user, slide, {"field": "title", "before": "Sleep", "after": "Sleep and focus"},
                    selection={"start": 0, "end": 5, "text": "Think"})
    assert [r["role"] for r in rows] == ["user", "assistant"]
    assert rows[0]["selection"] == {"start": 0, "end": 5, "text": "Think"}
    assert rows[1]["proposal_state"] == "pending"
    assert rows[0]["created_at"] < rows[1]["created_at"]


def test_a_new_proposal_closes_older_pending_ones(db):
    user = db.new_user()
    _, slide = deck(db, user)
    first = exchange(db, user, slide, {"field": "title", "before": "Sleep", "after": "A"})[1]["id"]
    exchange(db, user, slide)  # a question: older proposal stays open
    assert state(db, first) == "pending"
    second = exchange(db, user, slide, {"field": "title", "before": "Sleep", "after": "B"})[1]["id"]
    assert (state(db, first), state(db, second)) == ("discarded", "pending")


def test_no_exchange_on_someone_elses_slide(db):
    user, other = db.new_user(), db.new_user()
    _, slide = deck(db, user)
    assert raised(lambda: exchange(db, other, slide), psycopg.errors.NoDataFound) == "not_found"


def test_apply_a_script_change_saves_a_revision_and_marks_points_stale(db):
    user = db.new_user()
    _, slide = deck(db, user)
    message = exchange(db, user, slide, {"field": "script", "before": "One video turns into ten.",
                                         "after": "One clip becomes ten."})[1]["id"]
    out = apply(db, user, message)
    assert out["result"] == "applied" and out["slide_id"] == str(slide)
    assert slide_row(db, slide) == ("Sleep", ["One", "Two"],
                                    "Think about bed. One clip becomes ten. That is why mornings feel hard.", True)
    assert db.one("select reason, snapshot->>'script' from public.slide_revisions where id = %s",
                  (out["revision_id"],)) == ("ai_apply", SCRIPT)
    assert state(db, message) == "applied"
    assert apply(db, user, message)["result"] == "invalid_state"


def test_apply_title_and_bullets(db):
    user = db.new_user()
    _, slide = deck(db, user)
    title = exchange(db, user, slide, {"field": "title", "before": "Sleep", "after": "Sleep and focus"})[1]["id"]
    assert apply(db, user, title)["result"] == "applied"
    bullets = exchange(db, user, slide, {"field": "bullets", "before": "One\nTwo", "after": " Uno\n\nDos \nTres"})[1]["id"]
    assert apply(db, user, bullets)["result"] == "applied"
    assert slide_row(db, slide) == ("Sleep and focus", ["Uno", "Dos", "Tres"], SCRIPT, False)


def test_apply_after_the_text_changed_is_stale(db):
    user = db.new_user()
    _, slide = deck(db, user)
    message = exchange(db, user, slide, {"field": "script", "before": "One video turns into ten.",
                                         "after": "One clip becomes ten."})[1]["id"]
    db.conn.execute("update public.presentation_slides set script = 'Rewritten by hand.' where id = %s", (slide,))
    assert apply(db, user, message) == {"result": "stale"}
    assert state(db, message) == "stale"
    assert db.one("select count(*) from public.slide_revisions where slide_id = %s", (slide,)) == 0


def test_apply_when_the_passage_now_appears_twice_is_stale(db):
    user = db.new_user()
    _, slide = deck(db, user)
    message = exchange(db, user, slide, {"field": "script", "before": "Think about bed.", "after": "Picture bed."})[1]["id"]
    db.conn.execute("update public.presentation_slides set script = script || ' Think about bed.' where id = %s", (slide,))
    assert apply(db, user, message)["result"] == "stale"


def test_apply_refuses_other_users_and_running_jobs(db):
    user, other = db.new_user(), db.new_user()
    deck_id, slide = deck(db, user)
    message = exchange(db, user, slide, {"field": "title", "before": "Sleep", "after": "New"})[1]["id"]
    assert apply(db, other, message)["result"] == "not_found"
    db.conn.execute("update public.presentations set status = 'generating' where id = %s", (deck_id,))
    assert apply(db, user, message)["result"] == "invalid_state"
    assert state(db, message) == "pending"


def save_points(db, user, slide, points, script):
    with db.as_role("service_role"):
        return db.one("select public.save_points(%s, %s, %s, %s)", (slide, user, points, script))


def test_save_points_keeps_the_old_ones_as_a_revision(db):
    user = db.new_user()
    _, slide = deck(db, user)
    db.conn.execute("update public.presentation_slides set points_stale = true where id = %s", (slide,))
    revision = save_points(db, user, slide, ["x", "y", "z"], SCRIPT)
    assert db.one("select talking_points, points_stale from public.presentation_slides where id = %s",
                  (slide,)) == (["x", "y", "z"], False)
    assert db.one("select reason, snapshot->'talking_points' from public.slide_revisions where id = %s",
                  (revision,)) == ("ai_apply", ["a", "b", "c"])


def test_points_from_an_older_script_stay_stale(db):
    user = db.new_user()
    _, slide = deck(db, user)
    save_points(db, user, slide, ["x", "y", "z"], "An older script.")
    assert db.one("select points_stale from public.presentation_slides where id = %s", (slide,)) is True


def test_save_points_refusals(db):
    user, other = db.new_user(), db.new_user()
    deck_id, slide = deck(db, user)
    assert raised(lambda: save_points(db, other, slide, ["x", "y", "z"], SCRIPT), psycopg.errors.NoDataFound) == "not_found"
    db.conn.execute("update public.presentations set status = 'generating' where id = %s", (deck_id,))
    assert raised(lambda: save_points(db, user, slide, ["x", "y", "z"], SCRIPT)) == "invalid_state"


def test_the_browser_cannot_call_the_refine_functions(db):
    user = db.new_user()
    _, slide = deck(db, user)
    with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.one("select public.apply_refine_proposal(gen_random_uuid(), %s)", (user,))
