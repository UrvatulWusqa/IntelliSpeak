"""commit_import, save_slide_images and the imported-deck slide rules (spec 6.7)."""

import json
from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest

pytestmark = pytest.mark.db

WINDOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
SLIDES = [
    {"position": 1, "title": "Why sleep matters", "bullets": ["Teens need 8 hours", "Most get less"],
     "notes": "Open with a question."},
    {"position": 2, "title": "Results", "bullets": [], "notes": ""},
]


def new_import(db, user, status="analyzed"):
    return str(db.one(
        "insert into public.presentation_imports (user_id, storage_path, original_name, status, extracted) "
        "values (%s, %s, 'deck.pptx', %s, '[]') returning id",
        (user, f"{user}/{uuid4()}.pptx", status),
    ))


def commit(db, user, import_id, mode="notes", slides=SLIDES, duration=None, user_limit=5, render="pending"):
    pid = str(uuid4())
    with db.as_role("service_role"):
        usage = db.one(
            "select public.commit_import(%s, %s, %s, 'My deck', %s, %s, %s, %s, %s::jsonb, %s, 100, %s)",
            (import_id, user, pid, mode, duration, f"{user}/{pid}/original.pptx", render, json.dumps(slides),
             user_limit, WINDOW),
        )
    return pid, usage


def raised(fn, kind=psycopg.errors.RaiseException):
    with pytest.raises(kind) as exc:
        fn()
    return exc.value.diag.message_primary


def deck(db, pid):
    return db.one("select status, source, render_status, duration_min, slide_count, job_usage_id "
                  "from public.presentations where id = %s", (pid,))


def test_notes_mode_makes_a_ready_deck_with_scripts_from_the_notes(db):
    user = db.new_user()
    imp = new_import(db, user)
    pid, usage = commit(db, user, imp, "notes")
    assert usage is None
    assert deck(db, pid)[:5] == ("ready", "import", "pending", None, 2)
    rows = db.all("select position, title, bullets, speaker_notes, script, layout from public.presentation_slides "
                  "where presentation_id = %s order by position", (pid,))
    assert rows[0] == (1, "Why sleep matters", ["Teens need 8 hours", "Most get less"], "Open with a question.",
                       "Open with a question.", None)
    assert rows[1] == (2, "Results", [], None, "", None)
    assert db.one("select status, presentation_id::text from public.presentation_imports where id = %s",
                  (imp,)) == ("committed", pid)


def test_notes_mode_without_notes_and_none_mode_need_a_script(db):
    user = db.new_user()
    no_notes = [{**s, "notes": ""} for s in SLIDES]
    pid, _ = commit(db, user, new_import(db, user), "notes", no_notes)
    assert deck(db, pid)[0] == "needs_script"
    pid, _ = commit(db, user, new_import(db, user), "none")
    assert deck(db, pid)[0] == "needs_script"
    assert db.one("select count(*) from public.presentation_slides where presentation_id = %s and script <> ''",
                  (pid,)) == 0


def test_ai_mode_reserves_a_generation_and_locks_the_job(db):
    user = db.new_user()
    pid, usage = commit(db, user, new_import(db, user), "ai", duration=6)
    status, _, _, duration, _, job_usage = deck(db, pid)
    assert (status, duration, job_usage) == ("generating", 6, usage)
    assert db.one("select kind, bucket, status from public.ai_usage where id = %s", (usage,)) == \
        ("import_script", "generation", "reserved")


def test_ai_usage_records_how_many_slide_images_were_sent(db):
    user = db.new_user()
    _, usage = commit(db, user, new_import(db, user), "ai", duration=6)
    assert db.one("select images_sent from public.ai_usage where id = %s", (usage,)) == 0
    with db.as_role("service_role"):
        db.conn.execute("update public.ai_usage set images_sent = 20, input_tokens = 9100 where id = %s", (usage,))
    assert db.one("select images_sent from public.ai_usage where id = %s", (usage,)) == 20
    with pytest.raises(psycopg.errors.CheckViolation):
        db.conn.execute("update public.ai_usage set images_sent = 21 where id = %s", (usage,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_user(user):
            db.one("select images_sent from public.ai_usage where id = %s", (usage,))


def test_a_quota_refusal_leaves_nothing_behind(db):
    user = db.new_user()
    imp = new_import(db, user)
    assert raised(lambda: commit(db, user, imp, "ai", duration=6, user_limit=0)) == "user_quota"
    assert db.one("select count(*) from public.presentations where user_id = %s", (user,)) == 0
    assert db.one("select status from public.presentation_imports where id = %s", (imp,)) == "analyzed"


@pytest.mark.parametrize("status", ["committed", "rejected", "abandoned"])
def test_only_an_analyzed_import_can_be_committed(db, status):
    user = db.new_user()
    assert raised(lambda: commit(db, user, new_import(db, user, status))) == "invalid_state"


def test_someone_elses_import_is_not_found(db):
    user, other = db.new_user(), db.new_user()
    assert raised(lambda: commit(db, user, new_import(db, other)), psycopg.errors.NoDataFound) == "not_found"


def test_the_browser_cannot_commit(db):
    user = db.new_user()
    imp = new_import(db, user)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_user(user):
            db.one("select public.commit_import(%s, %s, %s, 't', 'none', null, 'x', 'pending', '[]', 5, 100, now())",
                   (imp, user, str(uuid4())))


def images(db, user, pid, items):
    with db.as_role("service_role"):
        return db.one("select public.save_slide_images(%s, %s, %s::jsonb)", (pid, user, json.dumps(items)))


def test_slide_images_are_saved_by_position_only_while_rendering(db):
    user = db.new_user()
    pid, _ = commit(db, user, new_import(db, user), "none")
    assert images(db, user, pid, [{"position": 2, "path": f"{user}/{pid}/2.png"}]) is False   # still pending

    db.one("update public.presentations set render_status = 'rendering' where id = %s returning id", (pid,))
    assert images(db, user, pid, [{"position": 2, "path": f"{user}/{pid}/2.png"}]) is True
    assert db.all("select position, image_path from public.presentation_slides where presentation_id = %s "
                  "order by position", (pid,)) == [(1, None), (2, f"{user}/{pid}/2.png")]
    assert deck(db, pid)[2] == "done"
    assert images(db, user, pid, []) is False   # done: a late render changes nothing


def test_imported_decks_keep_their_slides_but_ai_decks_do_not(db):
    user = db.new_user()
    pid, _ = commit(db, user, new_import(db, user), "none")
    slide = db.one("select id from public.presentation_slides where presentation_id = %s and position = 1", (pid,))
    with db.as_user(user):
        assert db.one("delete from public.presentation_slides where id = %s returning id", (slide,)) is None
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_user(user):
            db.one("insert into public.presentation_slides (presentation_id, user_id, position, title) "
                   "values (%s, %s, 3, 'Extra')", (pid, user))
    with db.as_user(user):   # editing text is still fine
        assert db.one("update public.presentation_slides set script = 'Hello' where id = %s returning id",
                      (slide,)) is not None

    ai = db.new_presentation(user)
    ai_slide = db.new_slide(user, ai, 1, title="One")
    with db.as_user(user):
        db.one("insert into public.presentation_slides (presentation_id, user_id, position, title) "
               "values (%s, %s, 2, 'Two') returning id", (ai, user))
        assert db.one("delete from public.presentation_slides where id = %s returning id", (ai_slide,)) is not None


def test_deleting_an_imported_deck_still_deletes_its_slides(db):
    user = db.new_user()
    pid, _ = commit(db, user, new_import(db, user), "none")
    with db.as_user(user):
        db.one("delete from public.presentations where id = %s returning id", (pid,))
    assert db.one("select count(*) from public.presentation_slides where presentation_id = %s", (pid,)) == 0
