"""start_script_job, save_script, fail_script_job and sweep_stuck_jobs (spec 6.3)."""

import json
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

pytestmark = pytest.mark.db

WINDOW = datetime.now(timezone.utc) - timedelta(hours=1)
BIG = 100_000  # project limit high enough not to matter here


def deck_with_slides(db, user, n=3, **cols):
    deck = db.new_presentation(user, **cols)
    ids = [db.new_slide(user, deck, i, title=f"Slide {i}", bullets=[f"Point {i}"]) for i in range(1, n + 1)]
    return deck, ids


def start(db, deck, user, user_limit=5, kind="script"):
    with db.as_role("service_role"):
        return db.one("select public.start_script_job(%s, %s, %s, %s, %s, %s)",
                      (deck, user, kind, user_limit, BIG, WINDOW))


def raised(fn):
    with pytest.raises(psycopg.errors.RaiseException) as exc:
        fn()
    return exc.value.diag.message_primary


def script_payload(ids, layout="points"):
    return [
        {"id": sid, "bullets": [f"Bullet {i}"], "script": f"This is the spoken script for slide {i}, long enough.",
         "talking_points": ["One", "Two", "Three"], "layout": layout, "layout_data": {}}
        for i, sid in enumerate(ids, 1)
    ]


def save(db, deck, user, payload):
    with db.as_role("service_role"):
        db.conn.execute("select public.save_script(%s, %s, %s::jsonb)", (deck, user, json.dumps(payload)))


def status_of(db, deck):
    return db.one("select status, job_progress, job_label, job_error, job_usage_id is not null "
                  "from public.presentations where id = %s", (deck,))


# -- start_script_job ---------------------------------------------------------

@pytest.mark.parametrize("status", ["outline", "failed", "needs_script"])
def test_start_locks_the_deck_and_reserves_one_generation(db, status):
    user = db.new_user()
    deck, _ = deck_with_slides(db, user, status=status)
    usage = start(db, deck, user)
    assert status_of(db, deck) == ("generating", 5, "Planning timing per slide", None, True)
    assert db.one("select job_usage_id from public.presentations where id = %s", (deck,)) == usage
    assert db.one("select kind, bucket, status, counted from public.ai_usage where id = %s", (usage,)) == (
        "script", "generation", "reserved", True)


def test_a_second_start_is_job_in_progress(db):
    user = db.new_user()
    deck, _ = deck_with_slides(db, user)
    start(db, deck, user)
    assert raised(lambda: start(db, deck, user)) == "job_in_progress"
    assert db.one("select count(*) from public.ai_usage where user_id = %s", (user,)) == 1


def test_start_refuses_a_ready_deck_and_someone_elses(db):
    user, other = db.new_user(), db.new_user()
    ready, _ = deck_with_slides(db, user, status="ready")
    assert raised(lambda: start(db, ready, user)) == "invalid_state"
    mine, _ = deck_with_slides(db, user)
    with pytest.raises(psycopg.errors.NoDataFound):
        start(db, mine, other)


def test_a_quota_refusal_leaves_the_status_untouched(db):
    user = db.new_user()
    deck, _ = deck_with_slides(db, user, status="failed")
    db.conn.execute("update public.presentations set job_error = 'ai_unavailable' where id = %s", (deck,))
    assert raised(lambda: start(db, deck, user, user_limit=0)) == "user_quota"
    assert status_of(db, deck) == ("failed", 0, None, "ai_unavailable", False)
    assert db.one("select count(*) from public.ai_usage where user_id = %s", (user,)) == 0


# -- save_script --------------------------------------------------------------

def test_save_writes_every_slide_snapshots_the_outline_and_marks_ready(db):
    user = db.new_user()
    deck, ids = deck_with_slides(db, user, n=3)
    start(db, deck, user)
    payload = script_payload(ids)
    payload[0].update(layout="title", layout_data={"subtitle": "Classmates · 8 min"})
    save(db, deck, user, payload)

    assert status_of(db, deck) == ("ready", 100, None, None, False)
    rows = db.all("select title, bullets, script, talking_points, layout, layout_data, points_stale, word_count "
                  "from public.presentation_slides where presentation_id = %s order by position", (deck,))
    assert rows[0][:6] == ("Slide 1", ["Bullet 1"], payload[0]["script"], ["One", "Two", "Three"], "title",
                           {"subtitle": "Classmates · 8 min"})
    assert rows[0][6] is False and rows[0][7] == 10
    assert db.one("select est_seconds > 0 from public.presentations where id = %s", (deck,))

    snaps = db.all("select r.snapshot, r.reason from public.slide_revisions as r "
                   "join public.presentation_slides as s on s.id = r.slide_id "
                   "where s.presentation_id = %s order by s.position", (deck,))
    assert len(snaps) == 3
    assert snaps[0] == ({"title": "Slide 1", "bullets": ["Point 1"], "script": "", "talking_points": [],
                         "layout": None, "layout_data": None}, "generation")


def test_save_keeps_the_newest_20_revisions_per_slide(db):
    user = db.new_user()
    deck, ids = deck_with_slides(db, user, n=3)
    for _ in range(22):
        db.conn.execute("insert into public.slide_revisions (slide_id, user_id, snapshot, reason) "
                        "values (%s, %s, '{}'::jsonb, 'ai_apply')", (ids[0], user))
    start(db, deck, user)
    save(db, deck, user, script_payload(ids))
    assert db.one("select count(*) from public.slide_revisions where slide_id = %s", (ids[0],)) == 20
    assert db.one("select count(*) from public.slide_revisions where slide_id = %s and reason = 'generation'",
                  (ids[0],)) == 1


def test_save_refuses_when_not_generating(db):
    user = db.new_user()
    deck, ids = deck_with_slides(db, user, status="failed")
    assert raised(lambda: save(db, deck, user, script_payload(ids))) == "invalid_state"


def test_save_refuses_when_the_slides_changed_and_writes_nothing(db):
    user = db.new_user()
    deck, ids = deck_with_slides(db, user, n=3)
    start(db, deck, user)
    db.new_slide(user, deck, 4, title="Added meanwhile")
    assert raised(lambda: save(db, deck, user, script_payload(ids))) == "slides_changed"
    assert status_of(db, deck)[0] == "generating"
    assert db.one("select count(*) from public.slide_revisions where user_id = %s", (user,)) == 0


def test_a_bad_slide_rolls_back_the_whole_save(db):
    user = db.new_user()
    deck, ids = deck_with_slides(db, user, n=3)
    start(db, deck, user)
    payload = script_payload(ids)
    payload[2]["layout_data"] = {"quote": "not allowed on points"}
    with pytest.raises(psycopg.errors.CheckViolation):
        save(db, deck, user, payload)
    assert status_of(db, deck)[0] == "generating"
    assert db.one("select count(*) from public.presentation_slides where presentation_id = %s and script <> ''",
                  (deck,)) == 0


# -- fail_script_job and sweep_stuck_jobs --------------------------------------

def test_fail_sets_failed_once(db):
    user = db.new_user()
    deck, _ = deck_with_slides(db, user)
    start(db, deck, user)
    with db.as_role("service_role"):
        first = db.one("select public.fail_script_job(%s, %s, 'ai_unavailable', 'The AI didn''t respond.')",
                       (deck, user))
        second = db.one("select public.fail_script_job(%s, %s, 'ai_unavailable', 'x')", (deck, user))
    assert (first, second) == (True, False)
    assert status_of(db, deck) == ("failed", 5, "The AI didn't respond.", "ai_unavailable", False)


def test_sweep_fails_old_jobs_and_refunds_them(db):
    user = db.new_user()
    old, _ = deck_with_slides(db, user)
    fresh, _ = deck_with_slides(db, user)
    old_usage = start(db, old, user)
    fresh_usage = start(db, fresh, user)
    db.conn.execute("update public.presentations set job_started_at = now() - interval '6 minutes' where id = %s",
                    (old,))
    with db.as_role("service_role"):
        swept = db.all("select id, user_id, title from public.sweep_stuck_jobs(5, 'Interrupted')")
    assert [(str(i), str(u)) for i, u, _ in swept if str(i) in (old, fresh)] == [(old, user)]
    assert status_of(db, old) == ("failed", 5, "Interrupted", "interrupted", False)
    assert status_of(db, fresh)[0] == "generating"
    assert db.one("select counted, status from public.ai_usage where id = %s", (old_usage,)) == (False, "error")
    assert db.one("select counted, status from public.ai_usage where id = %s", (fresh_usage,)) == (True, "reserved")


@pytest.mark.parametrize("role", ["authenticated", "anon"])
@pytest.mark.parametrize("sql", [
    "select public.start_script_job(gen_random_uuid(), %(u)s, 'script', 5, 5, now())",
    "select public.save_script(gen_random_uuid(), %(u)s, '[]'::jsonb)",
    "select public.fail_script_job(gen_random_uuid(), %(u)s, 'x', 'x')",
    "select * from public.sweep_stuck_jobs(0, 'x')",
], ids=["start", "save", "fail", "sweep"])
def test_the_browser_cannot_call_them(db, role, sql):
    user = db.new_user()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_role(role, user):
            db.conn.execute(sql, {"u": user})


def test_the_browser_cannot_set_job_usage_id(db):
    user = db.new_user()
    deck, _ = deck_with_slides(db, user)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_user(user):
            db.conn.execute("update public.presentations set job_usage_id = null where id = %s", (deck,))
