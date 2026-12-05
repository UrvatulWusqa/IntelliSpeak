"""change_slide_layout, restore_slide_revision and the 20-revision limit (spec 6.5, 6.13)."""

import json

import psycopg
import pytest

pytestmark = pytest.mark.db


def deck(db, user, **cols):
    deck_id = db.new_presentation(user, status="ready", **cols)
    slide = db.new_slide(user, deck_id, 1, title="Sleep", bullets=["One", "Two"], script="The script.",
                         talking_points=["a", "b", "c"], layout="points")
    return deck_id, slide


def change(db, user, slide, layout, data):
    with db.as_user(user):
        return db.one("select public.change_slide_layout(%s, %s, %s::jsonb)", (slide, layout, json.dumps(data)))


def restore(db, user, slide, revision):
    with db.as_role("service_role"):
        return db.one("select public.restore_slide_revision(%s, %s, %s)", (slide, revision, user))


def slide_row(db, slide):
    return db.one("select title, bullets, script, talking_points, layout, layout_data, points_stale "
                  "from public.presentation_slides where id = %s", (slide,))


def raised(fn, kind=psycopg.errors.RaiseException):
    with pytest.raises(kind) as exc:
        fn()
    return exc.value.diag.message_primary


def test_a_layout_change_snapshots_the_slide_first(db):
    user = db.new_user()
    _, slide = deck(db, user)
    revision = change(db, user, slide, "statement", {"quote": "One"})
    assert slide_row(db, slide)[4:6] == ("statement", {"quote": "One"})
    snap, reason = db.one("select snapshot, reason from public.slide_revisions where id = %s", (revision,))
    assert reason == "layout_change"
    assert snap == {"title": "Sleep", "bullets": ["One", "Two"], "script": "The script.",
                    "talking_points": ["a", "b", "c"], "layout": "points", "layout_data": None}


def test_layout_data_is_still_checked(db):
    user = db.new_user()
    _, slide = deck(db, user)
    with pytest.raises(psycopg.errors.CheckViolation):
        change(db, user, slide, "statement", {"quote": "x" * 121})
    assert slide_row(db, slide)[4] == "points"
    assert db.one("select count(*) from public.slide_revisions where slide_id = %s", (slide,)) == 0


def test_no_layout_change_for_someone_else_an_import_or_a_running_job(db):
    user, other = db.new_user(), db.new_user()
    _, slide = deck(db, user)
    assert raised(lambda: change(db, other, slide, "points", {})) == "invalid_state"
    _, imported = deck(db, user, source="import")
    assert raised(lambda: change(db, user, imported, "points", {})) == "invalid_state"
    busy, busy_slide = deck(db, user)
    db.conn.execute("update public.presentations set status = 'generating' where id = %s", (busy,))
    assert raised(lambda: change(db, user, busy_slide, "points", {})) == "invalid_state"


def test_restore_brings_the_snapshot_back_and_can_be_undone(db):
    user = db.new_user()
    _, slide = deck(db, user)
    first = change(db, user, slide, "statement", {"quote": "One"})
    db.conn.execute("update public.presentation_slides set script = 'Edited by hand.', points_stale = true "
                    "where id = %s", (slide,))
    undo = restore(db, user, slide, first)
    assert slide_row(db, slide) == ("Sleep", ["One", "Two"], "The script.", ["a", "b", "c"], "points", None, False)
    assert db.one("select reason, snapshot->>'script' from public.slide_revisions where id = %s", (undo,)) == (
        "restore", "Edited by hand.")
    restore(db, user, slide, undo)
    assert slide_row(db, slide)[2] == "Edited by hand."


def test_restore_refuses_other_users_other_slides_and_running_jobs(db):
    user, other = db.new_user(), db.new_user()
    deck_id, slide = deck(db, user)
    revision = change(db, user, slide, "points", {})
    assert raised(lambda: restore(db, other, slide, revision), psycopg.errors.NoDataFound) == "not_found"
    second = db.new_slide(user, deck_id, 2, title="Other")
    assert raised(lambda: restore(db, user, second, revision), psycopg.errors.NoDataFound) == "not_found"
    db.conn.execute("update public.presentations set status = 'generating' where id = %s", (deck_id,))
    assert raised(lambda: restore(db, user, slide, revision)) == "invalid_state"


def test_only_the_newest_20_revisions_are_kept(db):
    user = db.new_user()
    _, slide = deck(db, user)
    for i in range(25):
        db.conn.execute("insert into public.slide_revisions (slide_id, user_id, snapshot, reason) "
                        "values (%s, %s, %s::jsonb, 'ai_apply')", (slide, user, json.dumps({"n": i})))
    kept = [r[0] for r in db.all("select (snapshot->>'n')::int from public.slide_revisions where slide_id = %s "
                                 "order by 1", (slide,))]
    assert kept == list(range(5, 25))


def test_the_browser_cannot_restore_directly(db):
    user = db.new_user()
    _, slide = deck(db, user)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_user(user):
            db.conn.execute("select public.restore_slide_revision(%s, gen_random_uuid(), %s)", (slide, user))
