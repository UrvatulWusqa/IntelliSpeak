"""record_invalid_brief and the invalid_brief bucket of ai_usage (Module 2 FR2.8.5)."""

import psycopg
import pytest

pytestmark = pytest.mark.db

RECORD = "select public.record_invalid_brief(%s, %s, %s)"
RESERVE = "select public.reserve_ai_quota(%s, %s, %s, %s, %s, %s)"


@pytest.fixture(autouse=True)
def empty_usage(db):
    db.conn.execute("delete from public.ai_usage")


@pytest.fixture
def window(db):
    return db.one("select now() - interval '1 hour'")


def record(db, user, window, limit=5):
    with db.as_role("service_role"):
        return db.one(RECORD, (user, limit, window))


def test_a_refused_brief_is_a_counted_row_with_no_gemini_request(db, window):
    user = db.new_user()
    usage_id = record(db, user, window)
    row = db.one("select user_id::text, kind, bucket, counted, status, gemini_requests from public.ai_usage "
                 "where id = %s", (usage_id,))
    assert row == (user, "invalid_brief", "invalid_brief", True, "ok", 0)


def test_the_limit_and_the_window(db, window):
    user = db.new_user()
    for _ in range(2):
        record(db, user, window, limit=2)
    with pytest.raises(psycopg.errors.RaiseException) as exc:
        record(db, user, window, limit=2)
    assert exc.value.diag.message_primary == "user_quota"
    assert db.one("select count(*) from public.ai_usage") == 2  # the refused one isn't added
    db.conn.execute("update public.ai_usage set created_at = %s - interval '1 minute'", (window,))
    record(db, user, window, limit=2)  # yesterday's don't count
    record(db, db.new_user(), window, limit=2)  # nor does anyone else's


def test_invalid_briefs_leave_generations_and_the_project_guard_alone(db, window):
    user = db.new_user()
    for _ in range(5):
        record(db, user, window)
    with db.as_role("service_role"):
        # A user limit of 1 and a project limit of 1: invalid briefs used neither.
        db.one(RESERVE, (user, "outline", "generation", 1, 1, window))
        rows = dict(db.all("select bucket, used from public.get_ai_usage(%s, %s)", (user, window)))
    assert rows == {"generation": 1, "invalid_brief": 5}


def test_the_invalid_brief_kind_and_bucket_go_together(db):
    user = db.new_user()
    for kind, bucket in (("invalid_brief", "generation"), ("outline", "invalid_brief"), ("invalid_brief", "refine")):
        with pytest.raises(psycopg.errors.CheckViolation):
            db.conn.execute("insert into public.ai_usage (user_id, kind, bucket) values (%s, %s, %s)",
                            (user, kind, bucket))


@pytest.mark.parametrize("role", ["authenticated", "anon"])
def test_the_browser_cannot_record_invalid_briefs(db, role):
    user = db.new_user()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.as_role(role, user):
            db.conn.execute("select public.record_invalid_brief(%s, 999, now())", (user,))
