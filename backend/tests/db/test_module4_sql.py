"""Module 4 migration: session media columns, analysis_module_runs, transcripts
and the job functions (spec sections 4 and 7)."""

import json

import psycopg
import pytest

pytestmark = pytest.mark.db

RUN_COLS = "id, status, attempts, runner, error_code"


def upload_session(db, user, media_status="audio_ready", **cols):
    values = {"user_id": user, "title": "Team update", "session_type": "upload",
              "recording_consent": True, "media_status": media_status, **cols}
    names = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    return str(db.one(f"insert into public.sessions ({names}) values ({marks}) returning id",
                      list(values.values())))


def new_run(db, session, user, module="speech", environment="local", **cols):
    values = {"session_id": session, "user_id": user, "module": module, "environment": environment, **cols}
    names = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    return str(db.one(f"insert into public.analysis_module_runs ({names}) values ({marks}) returning id",
                      list(values.values())))


def claim_next(db, runner="local", modules=("speech",)):
    with db.as_role("service_role"):
        return db.all(f"select {RUN_COLS} from public.claim_next_run(%s, %s)", (runner, list(modules)))


def claim(db, run, runner="modal"):
    with db.as_role("service_role"):
        return db.all(f"select {RUN_COLS} from public.claim_run(%s, %s)", (run, runner))


def end(db, run, status="done", error=None, retryable=True, metrics=None):
    with db.as_role("service_role"):
        return db.one("select public.end_run(%s, %s, %s, %s::jsonb, %s)",
                      (run, status, error, json.dumps(metrics or {}), retryable))


def session_state(db, session):
    return db.one("select status, progress, progress_label, report_completed_at is not null "
                  "from public.sessions where id = %s", (session,))


def notifications(db, user):
    return db.all("select kind, link from public.notifications where user_id = %s order by created_at", (user,))


def run_state(db, run):
    return db.one("select status, attempts, error_code, finished_at is not null from public.analysis_module_runs "
                  "where id = %s", (run,))


# -- sessions -----------------------------------------------------------------

def test_duration_is_numeric_and_uploads_are_capped_at_ten_minutes(db):
    assert db.one("select format_type(atttypid, atttypmod) from pg_attribute "
                  "where attrelid = 'public.sessions'::regclass and attname = 'duration_seconds'") == "numeric(7,2)"
    user = db.new_user()
    session = upload_session(db, user, duration_seconds=599.75)
    assert float(db.one("select duration_seconds from public.sessions where id = %s", (session,))) == 599.75
    with pytest.raises(psycopg.errors.CheckViolation):
        upload_session(db, user, duration_seconds=600.5)
    # Only uploads have the cap.
    db.one("insert into public.sessions (user_id, session_type, duration_seconds) values (%s, 'recording', 900) "
           "returning id", (user,))


def test_recording_keys_must_sit_under_the_owner_and_session(db):
    user, other = db.new_user(), db.new_user()
    session = upload_session(db, user)
    db.conn.execute("update public.sessions set audio_key = %s, video_key = %s where id = %s",
                    (f"{user}/{session}/audio.wav", f"{user}/{session}/video.webm", session))
    for key in (f"{other}/{session}/audio.wav", f"{user}/someone-else/audio.wav", "audio.wav"):
        with pytest.raises(psycopg.errors.CheckViolation):
            db.conn.execute("update public.sessions set audio_key = %s where id = %s", (key, session))


def test_media_status_is_checked(db):
    user = db.new_user()
    with pytest.raises(psycopg.errors.CheckViolation):
        upload_session(db, user, media_status="uploaded")


def test_the_browser_can_no_longer_create_sessions_but_can_still_rename_them(db):
    user = db.new_user()
    session = upload_session(db, user)
    with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.conn.execute("insert into public.sessions (user_id, title, session_type) values (%s, 'x', 'upload')",
                        (user,))
    with db.as_user(user):
        db.conn.execute("update public.sessions set title = 'Renamed' where id = %s", (session,))
    with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.conn.execute("update public.sessions set media_status = 'ready' where id = %s", (session,))
    assert db.one("select title from public.sessions where id = %s", (session,)) == "Renamed"
    assert db.one("select count(*) from pg_policies where tablename = 'sessions' "
                  "and policyname = 'sessions_insert_own'") == 0


def test_analysis_results_has_a_scoring_version(db):
    user = db.new_user()
    session = upload_session(db, user)
    db.conn.execute("insert into public.analysis_results (session_id, user_id, module, status, score, metrics, "
                    "scoring_version) values (%s, %s, 'speech', 'completed', 72, '{}', 'speech-1')", (session, user))
    assert db.one("select scoring_version from public.analysis_results where session_id = %s",
                  (session,)) == "speech-1"


# -- access -------------------------------------------------------------------

def test_owners_read_their_runs_and_transcripts_and_nobody_else_does(db):
    user, other = db.new_user(), db.new_user()
    session = upload_session(db, user)
    new_run(db, session, user)
    db.conn.execute("insert into public.transcripts (session_id, user_id, model, text, words) "
                    "values (%s, %s, 'crisperwhisper-medium', 'hello', %s::jsonb)",
                    (session, user, json.dumps([{"w": "hello", "s": 0.1, "e": 0.4, "p": 0.98, "kind": "word"}])))
    with db.as_user(user):
        assert db.one("select count(*) from public.analysis_module_runs") == 1
        assert db.one("select count(*) from public.transcripts") == 1
    with db.as_user(other):
        assert db.one("select count(*) from public.analysis_module_runs") == 0
        assert db.one("select count(*) from public.transcripts") == 0
    with db.as_role("anon"), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.one("select count(*) from public.transcripts")


@pytest.mark.parametrize("sql", [
    "insert into public.analysis_module_runs (session_id, user_id, module) values (%(s)s, %(u)s, 'content')",
    "update public.analysis_module_runs set status = 'done'",
    "insert into public.transcripts (session_id, user_id, model) values (%(s)s, %(u)s, 'x')",
    "delete from public.transcripts",
])
def test_the_browser_cannot_write_runs_or_transcripts(db, sql):
    user = db.new_user()
    session = upload_session(db, user)
    new_run(db, session, user)
    with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.conn.execute(sql, {"s": session, "u": user})


@pytest.mark.parametrize("call", [
    "select * from public.claim_next_run('local', array['speech'])",
    "select * from public.claim_run(%(r)s, 'modal')",
    "select public.heartbeat_run(%(r)s)",
    "select public.set_run_progress(%(r)s, 50, 'x')",
    "select public.end_run(%(r)s, 'done')",
    "select public.finish_session_if_complete(%(s)s)",
])
def test_the_browser_cannot_call_the_job_functions(db, call):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.conn.execute(call, {"r": run, "s": session})


def test_deleting_a_session_deletes_its_runs_and_transcript(db):
    user = db.new_user()
    session = upload_session(db, user)
    new_run(db, session, user)
    db.conn.execute("insert into public.transcripts (session_id, user_id, model) values (%s, %s, 'm')",
                    (session, user))
    db.conn.execute("delete from public.sessions where id = %s", (session,))
    assert db.one("select count(*) from public.analysis_module_runs where session_id = %s", (session,)) == 0
    assert db.one("select count(*) from public.transcripts where session_id = %s", (session,)) == 0


def test_runs_and_transcripts_are_checked(db):
    user = db.new_user()
    session = upload_session(db, user)
    with pytest.raises(psycopg.errors.CheckViolation):
        new_run(db, session, user, module="overall")
    with pytest.raises(psycopg.errors.CheckViolation):
        new_run(db, session, user, error_code="gpu_on_fire")
    new_run(db, session, user)
    with pytest.raises(psycopg.errors.UniqueViolation):
        new_run(db, session, user)
    with pytest.raises(psycopg.errors.CheckViolation):
        db.conn.execute("insert into public.transcripts (session_id, user_id, model, words) "
                        "values (%s, %s, 'm', '{}'::jsonb)", (session, user))


# -- claiming -----------------------------------------------------------------

def test_claim_next_takes_the_oldest_queued_run_whose_audio_has_arrived(db):
    db.conn.execute("update public.analysis_module_runs set status = 'skipped' where status = 'queued'")
    user = db.new_user()
    waiting = upload_session(db, user, media_status="pending")
    new_run(db, waiting, user)
    first_session, second_session = upload_session(db, user), upload_session(db, user, media_status="ready")
    first = new_run(db, first_session, user)
    new_run(db, second_session, user)
    new_run(db, first_session, user, module="content")

    rows = claim_next(db)
    assert [(str(r[0]),) + tuple(r[1:]) for r in rows] == [(first, "running", 1, "local", None)]
    assert db.one("select claimed_at is not null and started_at is not null and heartbeat_at is not null "
                  "from public.analysis_module_runs where id = %s", (first,))
    assert session_state(db, first_session)[0] == "processing"
    # The waiting session's run is never offered; the second one is next, then nothing.
    assert len(claim_next(db)) == 1
    assert claim_next(db) == []


def test_two_workers_never_claim_the_same_run(db, pg_dsn):
    db.conn.execute("update public.analysis_module_runs set status = 'skipped' where status = 'queued'")
    user = db.new_user()
    runs = {new_run(db, upload_session(db, user), user) for _ in range(2)}
    with psycopg.connect(pg_dsn, autocommit=True) as second:
        with db.conn.transaction():
            db.conn.execute("set local role service_role")
            mine = db.one("select id from public.claim_next_run('local', array['speech'])")
            # The first claim is still uncommitted and locked; the second worker skips it.
            with second.transaction():
                second.execute("set local role service_role")
                theirs = second.execute("select id from public.claim_next_run('local', array['speech'])").fetchone()[0]
                none_left = second.execute("select id from public.claim_next_run('local', array['speech'])").fetchone()
    assert {str(mine), str(theirs)} == runs
    assert none_left is None


def test_claim_run_takes_one_queued_run_once(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    rows = claim(db, run)
    assert [(str(r[0]),) + tuple(r[1:]) for r in rows] == [(run, "running", 1, "modal", None)]
    assert claim(db, run) == []


def test_claim_run_waits_for_the_audio(db):
    user = db.new_user()
    session = upload_session(db, user, media_status="pending")
    run = new_run(db, session, user)
    assert claim(db, run) == []
    db.conn.execute("update public.sessions set media_status = 'audio_ready' where id = %s", (session,))
    assert len(claim(db, run)) == 1


def test_an_unknown_runner_is_refused(db):
    user = db.new_user()
    run = new_run(db, upload_session(db, user), user)
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        claim(db, run, runner="laptop")
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        claim_next(db, runner="laptop")


# -- heartbeat and progress -----------------------------------------------------

def test_heartbeat_is_true_only_while_running(db):
    user = db.new_user()
    run = new_run(db, upload_session(db, user), user)

    def beat():
        with db.as_role("service_role"):
            return db.one("select public.heartbeat_run(%s)", (run,))

    assert beat() is False
    claim(db, run)
    assert beat() is True
    end(db, run)
    assert beat() is False


def test_progress_is_written_only_while_the_run_is_running(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)

    def progress(value, label):
        with db.as_role("service_role"):
            return db.one("select public.set_run_progress(%s, %s, %s)", (run, value, label))

    assert progress(30, "Transcribing") is False
    claim(db, run)
    assert progress(30, "Transcribing") is True
    assert session_state(db, session)[1:3] == (30, "Transcribing")
    assert progress(250, "x" * 300) is True
    assert session_state(db, session)[1] == 100
    assert len(session_state(db, session)[2]) == 120
    end(db, run)
    assert progress(10, "Late") is False


# -- ending runs and sessions -----------------------------------------------------

def test_one_done_module_makes_the_report_ready_with_one_notification(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run)
    assert end(db, run, metrics={"transcribe": 4200}) == "done"
    assert run_state(db, run) == ("done", 1, None, True)
    assert db.one("select metrics_ms from public.analysis_module_runs where id = %s", (run,)) == {"transcribe": 4200}
    assert session_state(db, session) == ("report_ready", 100, "Report ready", True)
    assert notifications(db, user) == [("report_ready", f"/reports/{session}")]
    # Ending again, or finishing again, changes nothing.
    assert end(db, run) == "done"
    with db.as_role("service_role"):
        assert db.one("select public.finish_session_if_complete(%s)", (session,)) == "report_ready"
    assert len(notifications(db, user)) == 1


def save_result(db, session, user, module="speech", status="completed", score=72):
    db.conn.execute("insert into public.analysis_results (session_id, user_id, module, status, score, metrics) "
                    "values (%s, %s, %s, %s, %s, '{}')", (session, user, module, status, score))


def overall(db, session):
    value = db.one("select overall_score from public.sessions where id = %s", (session,))
    return None if value is None else float(value)


def test_the_overall_score_is_the_speech_score_until_module_8(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run)
    save_result(db, session, user, score=81)
    assert end(db, run) == "done"
    assert overall(db, session) == 81


def test_an_overall_result_wins_over_the_speech_score(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run)
    save_result(db, session, user, score=81)
    save_result(db, session, user, module="overall", score=77)
    end(db, run)
    assert overall(db, session) == 77


def test_a_failed_or_unscored_session_has_no_overall_score(db):
    user = db.new_user()
    failed = upload_session(db, user)
    run = new_run(db, failed, user)
    claim(db, run)
    save_result(db, failed, user, status="failed", score=None)
    end(db, run, "failed", "no_speech", retryable=False)
    assert session_state(db, failed)[0] == "failed" and overall(db, failed) is None

    unscored = upload_session(db, user)
    run = new_run(db, unscored, user)
    claim(db, run)
    end(db, run)
    assert session_state(db, unscored)[0] == "report_ready" and overall(db, unscored) is None


def test_a_retryable_failure_is_queued_again_once_then_fails(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run)
    assert end(db, run, "failed", "transcription_failed") == "queued"
    assert run_state(db, run) == ("queued", 1, "transcription_failed", False)
    assert session_state(db, session)[:3] == ("processing", 5, "Waiting to start")
    assert notifications(db, user) == []

    assert len(claim(db, run)) == 1
    assert run_state(db, run)[:3] == ("running", 2, None)
    assert end(db, run, "failed", "transcription_failed") == "failed"
    assert run_state(db, run) == ("failed", 2, "transcription_failed", True)
    assert session_state(db, session) == ("failed", 100, "Analysis failed", False)
    assert notifications(db, user) == [("analysis_failed", f"/reports/{session}")]


@pytest.mark.parametrize("error", ["no_speech", "audio_too_quiet"])
def test_errors_a_retry_cannot_fix_fail_at_once(db, error):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run)
    assert end(db, run, "failed", error, retryable=False) == "failed"
    assert run_state(db, run) == ("failed", 1, error, True)
    assert session_state(db, session)[0] == "failed"


def test_an_unknown_error_code_is_stored_as_internal_error(db):
    user = db.new_user()
    run = new_run(db, upload_session(db, user), user)
    claim(db, run)
    end(db, run, "failed", "Traceback: something private", retryable=False)
    assert run_state(db, run)[2] == "internal_error"


def test_the_session_waits_for_every_module(db):
    user = db.new_user()
    session = upload_session(db, user)
    speech = new_run(db, session, user)
    content = new_run(db, session, user, module="content")
    new_run(db, session, user, module="facial", status="skipped")
    claim(db, speech)
    end(db, speech)
    assert session_state(db, session)[0] == "processing"
    assert notifications(db, user) == []
    claim(db, content)
    end(db, content, "failed", "model_unavailable", retryable=False)
    assert session_state(db, session) == ("partial_results", 100, "Partial results", True)
    assert notifications(db, user) == [("report_ready", f"/reports/{session}")]


def test_skipped_modules_do_not_stop_a_full_report(db):
    user = db.new_user()
    session = upload_session(db, user)
    speech = new_run(db, session, user)
    new_run(db, session, user, module="body_language", status="skipped")
    claim(db, speech)
    end(db, speech)
    assert session_state(db, session)[0] == "report_ready"


def test_a_run_taken_back_by_the_watchdog_is_left_alone(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run)
    db.conn.execute("update public.analysis_module_runs set status = 'queued' where id = %s", (run,))
    assert end(db, run) == "queued"
    assert run_state(db, run)[0] == "queued"
    assert session_state(db, session)[0] == "processing"


def test_end_run_checks_its_arguments(db):
    user = db.new_user()
    run = new_run(db, upload_session(db, user), user)
    claim(db, run)
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        end(db, run, "skipped")
    with pytest.raises(psycopg.errors.NoDataFound):
        end(db, "00000000-0000-0000-0000-000000000000")
    end(db, run, metrics=[1, 2])  # not an object: stored as {}
    assert db.one("select metrics_ms from public.analysis_module_runs where id = %s", (run,)) == {}


# -- retry (Phase 7) ------------------------------------------------------------------

def retry(db, session, user, environment="local"):
    with db.as_role("service_role"):
        return [str(r[0]) for r in db.all("select * from public.retry_session_runs(%s, %s, %s)",
                                          (session, user, environment))]


def failed_session(db, user, error="no_speech", media_status="ready"):
    session = upload_session(db, user, media_status="audio_ready")
    run = new_run(db, session, user)
    claim(db, run)
    save_result(db, session, user, status="failed", score=None)
    end(db, run, "failed", error, retryable=False)
    db.conn.execute("update public.sessions set media_status = %s where id = %s", (media_status, session))
    return session, run


def test_retry_requeues_a_failed_run_and_reopens_the_session(db):
    user = db.new_user()
    session, run = failed_session(db, user)
    assert retry(db, session, user) == [run]
    assert run_state(db, run) == ("queued", 0, None, False)
    assert session_state(db, session) == ("processing", 5, "Waiting to start", False)
    assert db.one("select count(*) from public.analysis_results where session_id = %s", (session,)) == 0
    # it runs again normally and can finish
    assert len(claim(db, run)) == 1
    save_result(db, session, user, score=66)
    assert end(db, run) == "done"
    assert session_state(db, session)[0] == "report_ready" and overall(db, session) == 66
    assert [n[0] for n in notifications(db, user)] == ["analysis_failed", "report_ready"]


def test_retry_needs_the_audio_a_finished_session_and_the_owner(db):
    user, other = db.new_user(), db.new_user()
    deleted, _ = failed_session(db, user, media_status="deleted")
    assert retry(db, deleted, user) == []
    session, run = failed_session(db, user)
    assert retry(db, session, other) == []
    assert retry(db, session, user) == [run]
    assert retry(db, session, user) == []  # now processing, nothing to retry
    done = upload_session(db, user)
    done_run = new_run(db, done, user)
    claim(db, done_run)
    end(db, done_run)
    assert retry(db, done, user) == []


def test_only_the_service_role_can_retry(db):
    user = db.new_user()
    session, _ = failed_session(db, user)
    with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.conn.execute("select public.retry_session_runs(%s, %s, 'dev')", (session, user))


# -- Phase 8: usage, watchdog, redispatch, release (spec 6.1, 7.1, 7.3) ----------------------

def usage(db, runner):
    with db.as_role("service_role"):
        return db.one("select public.analysis_usage_count(%s)", (runner,))


def backdate_updated(db, runs, minutes=3):
    """The updated_at trigger would overwrite a plain update, so skip triggers for this one."""
    db.conn.execute("set session_replication_role = replica")
    try:
        db.all("update public.analysis_module_runs set updated_at = now() - make_interval(mins => %s) "
               "where id = any(%s::uuid[]) returning id", (minutes, list(runs)))
    finally:
        db.conn.execute("set session_replication_role = origin")


def watchdog(db, stale=120, timeout=900, environment="local", mine=None):
    """Actions on this test's runs (``mine``; other tests' runs share the database)."""
    with db.as_role("service_role"):
        rows = db.all("select run_id, action from public.watchdog_runs(%s, %s, %s)", (environment, stale, timeout))
    return sorted((str(r[0]), r[1]) for r in rows if mine is None or str(r[0]) in mine)


def test_every_claim_counts_toward_the_month_and_deleting_does_not_lower_it(db):
    user = db.new_user()
    base_modal, base_local = usage(db, "modal"), usage(db, "local")  # other tests' claims share the database
    s1, s2 = upload_session(db, user), upload_session(db, user)
    r1, r2 = new_run(db, s1, user), new_run(db, s2, user)
    claim(db, r1, "modal")
    end(db, r1, "failed", "internal_error")  # back in the queue
    claim(db, r1, "modal")                   # the retry is a second GPU job
    claim(db, r2, "local")
    assert (usage(db, "modal") - base_modal, usage(db, "local") - base_local) == (2, 1)
    assert claim(db, r2, "modal") == []      # already claimed: not counted again
    assert usage(db, "modal") - base_modal == 2
    db.one("delete from public.sessions where id = %s returning id", (s1,))
    assert usage(db, "modal") - base_modal == 2
    # claims from before this month don't count
    db.one("update public.analysis_claims set claimed_at = date_trunc('month', now()) - interval '1 day' "
           "where run_id = %s returning id", (r1,))
    assert usage(db, "modal") - base_modal == 0


def test_usage_is_server_only(db):
    user = db.new_user()
    with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.all("select * from public.analysis_claims")
    with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.one("select public.analysis_usage_count('modal')")
    for fn in ("public.watchdog_runs('dev')", "public.redispatch_queued_runs('dev')",
               "public.release_run('00000000-0000-4000-8000-000000000000')"):
        with db.as_user(user), pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.all(f"select * from {fn}")


def test_watchdog_requeues_a_silent_run_then_fails_it(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run, "modal")
    assert watchdog(db, mine={run}) == []  # heartbeat is fresh
    db.one("update public.analysis_module_runs set heartbeat_at = now() - interval '3 minutes' where id = %s "
           "returning id", (run,))
    assert watchdog(db, mine={run}) == [(run, "requeued")]
    assert run_state(db, run) == ("queued", 1, None, False)
    assert session_state(db, session)[:3] == ("processing", 5, "Waiting to start")
    claim(db, run, "modal")
    db.one("update public.analysis_module_runs set heartbeat_at = now() - interval '3 minutes' where id = %s "
           "returning id", (run,))
    assert watchdog(db, mine={run}) == [(run, "failed")]
    assert run_state(db, run) == ("failed", 2, "internal_error", True)
    assert session_state(db, session)[0] == "failed"
    assert [n[0] for n in notifications(db, user)] == ["analysis_failed"]


def test_watchdog_fails_a_run_past_the_time_limit_with_timeout(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run, "modal")
    db.one("update public.analysis_module_runs set started_at = now() - interval '16 minutes' where id = %s "
           "returning id", (run,))  # still heartbeating, but too long
    assert watchdog(db, mine={run}) == [(run, "timed_out")]
    assert run_state(db, run) == ("failed", 1, "timeout", True)
    assert session_state(db, session)[0] == "failed"
    assert watchdog(db, mine={run}) == []


def test_redispatch_hands_out_old_queued_runs_once_per_period(db):
    user = db.new_user()
    ready, waiting = upload_session(db, user), upload_session(db, user, media_status="pending")
    old, fresh, no_audio = new_run(db, ready, user), new_run(db, upload_session(db, user), user), new_run(db, waiting, user)
    backdate_updated(db, [old, no_audio])
    mine = {old, fresh, no_audio}  # other tests' runs share the database

    def due():
        with db.as_role("service_role"):
            return [str(r[0]) for r in db.all("select * from public.redispatch_queued_runs('local', 120, 500)")
                    if str(r[0]) in mine]

    assert due() == [old]  # not the fresh one, nor the one whose audio hasn't arrived
    assert due() == []     # handed out: not again until another period passes


def test_release_puts_a_run_back_without_using_an_attempt(db):
    user = db.new_user()
    session = upload_session(db, user)
    run = new_run(db, session, user)
    claim(db, run, "local")
    with db.as_role("service_role"):
        assert db.one("select public.release_run(%s)", (run,)) is True
        assert db.one("select public.release_run(%s)", (run,)) is False  # no longer running
    assert run_state(db, run) == ("queued", 0, None, False)
    assert session_state(db, session)[:3] == ("processing", 5, "Waiting to start")


# -- each environment's watchdog handles its own runs ---------------------------------------

def silent(db, run, minutes=3):
    db.one("update public.analysis_module_runs set heartbeat_at = now() - make_interval(mins => %s) where id = %s "
           "returning id", (minutes, run))


def test_a_dev_watchdog_leaves_main_runs_alone(db):
    user = db.new_user()
    dev_run = new_run(db, upload_session(db, user), user, environment="dev")
    main_run = new_run(db, upload_session(db, user), user, environment="main")
    mine = {dev_run, main_run}
    for run in mine:
        claim(db, run, "modal")
        silent(db, run)
    assert watchdog(db, environment="dev", mine=mine) == [(dev_run, "requeued")]
    assert run_state(db, main_run)[0] == "running"  # still main's to deal with
    assert watchdog(db, environment="main", mine=mine) == [(main_run, "requeued")]
    # timeouts too
    for run in mine:
        claim(db, run, "modal")
    db.one("update public.analysis_module_runs set started_at = now() - interval '16 minutes' "
           "where id = any(%s::uuid[]) returning id", (list(mine),))
    assert watchdog(db, environment="dev", mine=mine) == [(dev_run, "timed_out")]
    assert run_state(db, main_run)[0] == "running"


def test_a_dev_watchdog_never_re_sends_a_main_run(db):
    user = db.new_user()
    dev_run = new_run(db, upload_session(db, user), user, environment="dev")
    main_run = new_run(db, upload_session(db, user), user, environment="main")
    backdate_updated(db, [dev_run, main_run])

    def due(environment):
        with db.as_role("service_role"):
            return [str(r[0]) for r in db.all("select * from public.redispatch_queued_runs(%s, 120, 500)",
                                              (environment,)) if str(r[0]) in (dev_run, main_run)]

    assert due("dev") == [dev_run]
    assert due("main") == [main_run]


def test_the_local_worker_takes_only_runs_queued_for_it(db):
    user = db.new_user()
    modal_run = new_run(db, upload_session(db, user), user, environment="dev")
    local_run = new_run(db, upload_session(db, user), user, environment="local")
    taken = []
    while (row := claim_next(db)):  # other tests may have left local runs queued
        taken.append(str(row[0][0]))
        if taken[-1] == local_run:
            break
    assert local_run in taken and modal_run not in taken
    assert run_state(db, modal_run)[0] == "queued"
    assert len(claim(db, modal_run, "modal")) == 1  # Modal still claims it by id


def test_retry_stamps_the_retrying_environment(db):
    user = db.new_user()
    session, run = failed_session(db, user)
    assert retry(db, session, user, environment="main") == [run]
    assert db.one("select environment from public.analysis_module_runs where id = %s", (run,)) == "main"


def test_every_run_names_a_valid_environment(db):
    user = db.new_user()
    session = upload_session(db, user)
    with pytest.raises(psycopg.errors.NotNullViolation):
        db.one("insert into public.analysis_module_runs (session_id, user_id, module) values (%s, %s, 'speech') "
               "returning id", (session, user))
    with pytest.raises(psycopg.errors.CheckViolation):
        new_run(db, session, user, environment="Main Env")
