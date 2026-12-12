"""Module 4 Phase 8: the analysis watchdog, the health probes and their gateway calls (spec 7.3, 7.4)."""

import asyncio
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.config import Settings
from app.services import analysis_watchdog, health
from app.services.supabase_gateway import SupabaseGateway, SupabaseUnavailable


def run(coro):
    return asyncio.run(coro)


# -- watchdog ---------------------------------------------------------------------------

class WatchdogStore:
    def __init__(self, actions=(), queued=(), error=None):
        self.actions, self.queued, self.error = list(actions), list(queued), error
        self.calls = []

    async def watchdog_runs(self, environment, stale_s, timeout_s):
        self.calls.append(("watchdog", environment, stale_s, timeout_s))
        if self.error:
            raise self.error
        return self.actions

    async def redispatch_queued_runs(self, environment, older_s, limit=20):
        self.calls.append(("redispatch", environment, older_s))
        return self.queued


class Dispatcher:
    def __init__(self, ok=True):
        self.ok, self.runs = ok, []

    async def dispatch(self, run_id):
        self.runs.append(run_id)
        return self.ok


ACTIONS = [{"run_id": "r1", "action": "requeued"}, {"run_id": "r2", "action": "failed"},
           {"run_id": "r3", "action": "timed_out"}]


def test_with_modal_requeued_and_lost_runs_are_spawned_again():
    store, dispatcher = WatchdogStore(ACTIONS, queued=["r9"]), Dispatcher()
    out = run(analysis_watchdog.tick(store, dispatcher, Settings(analysis_runner="modal", modal_environment="dev")))
    assert store.calls == [("watchdog", "dev", 120, 900), ("redispatch", "dev", 120)]
    assert dispatcher.runs == ["r1", "r9"] and out["spawned"] == ["r1", "r9"]
    assert out["actions"] == ACTIONS


def test_a_spawn_that_fails_is_not_counted():
    out = run(analysis_watchdog.tick(WatchdogStore(ACTIONS), Dispatcher(ok=False), Settings(analysis_runner="modal")))
    assert out["spawned"] == []


def test_the_local_worker_polls_by_itself_so_nothing_is_spawned():
    store, dispatcher = WatchdogStore(ACTIONS, queued=["r9"]), Dispatcher()
    out = run(analysis_watchdog.tick(store, dispatcher, Settings(analysis_runner="local")))
    assert store.calls == [("watchdog", "local", 120, 900)] and dispatcher.runs == [] and out["spawned"] == []


def test_a_failing_watchdog_logs_once_until_it_recovers(caplog, monkeypatch):
    store = WatchdogStore(error=SupabaseUnavailable("down"))
    passes = []

    async def sleep(_):
        passes.append(1)
        if len(passes) == 3:
            store.error = None
        if len(passes) == 4:
            raise asyncio.CancelledError

    monkeypatch.setattr(analysis_watchdog.asyncio, "sleep", sleep)
    with caplog.at_level(logging.INFO, logger=analysis_watchdog.__name__), pytest.raises(asyncio.CancelledError):
        run(analysis_watchdog.watchdog_forever(store, Dispatcher(), Settings(analysis_runner="local")))
    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["watchdog pass failed error=SupabaseUnavailable", "watchdog recovered"]


# -- health service -----------------------------------------------------------------------

@pytest.fixture(autouse=True)
def fresh_health_cache():
    health.clear_cache()
    yield
    health.clear_cache()


def probe(calls, ok=True, delay=0.0):
    async def check():
        calls.append(1)
        if delay:
            await asyncio.sleep(delay)
        if not ok:
            raise SupabaseUnavailable("down")
    return check


def test_health_reports_both_probes_and_the_modal_environment():
    db, r2 = [], []
    out = run(health.report(Settings(analysis_runner="modal", modal_environment="main"), probe(db), probe(r2), now=100))
    assert out["database"]["ok"] and out["storage"]["ok"] and out["degraded"] is False
    assert isinstance(out["database"]["ms"], int)
    assert out["analysis"] == {"runner": "modal", "environment": "main"}


def test_a_failing_or_slow_probe_is_degraded(monkeypatch):
    monkeypatch.setattr(health, "PROBE_TIMEOUT_S", 0.05)
    out = run(health.report(Settings(), probe([], ok=False), probe([], delay=1), now=100))
    assert out["database"]["ok"] is False and out["storage"]["ok"] is False and out["degraded"] is True


def test_an_unconfigured_service_is_reported_as_such():
    out = run(health.report(Settings(), None, probe([]), now=100))
    assert out["database"] == {"ok": False, "ms": None, "configured": False} and out["degraded"] is True


def test_the_answer_is_cached_for_30_seconds():
    db = []
    run(health.report(Settings(), probe(db), probe([]), now=100))
    run(health.report(Settings(), probe(db), probe([]), now=129))
    assert len(db) == 1
    run(health.report(Settings(), probe(db), probe([]), now=131))
    assert len(db) == 2


def test_the_local_runner_reports_the_gpu(monkeypatch):
    monkeypatch.setattr(health, "gpu_status", lambda: {"available": False, "name": None, "reason": "torch_not_installed"})
    out = run(health.report(Settings(analysis_runner="local"), probe([]), probe([]), now=100))
    assert out["analysis"] == {"runner": "local",
                               "gpu": {"available": False, "name": None, "reason": "torch_not_installed"}}


def test_the_health_route_adds_the_probes_and_says_degraded(monkeypatch):
    monkeypatch.setenv("HEALTH_PROBES_ENABLED", "true")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sb_secret_test")
    config.get_settings.cache_clear()
    from app.api import auth_routes
    from app.main import create_app

    class Gateway:
        async def ping(self):
            raise SupabaseUnavailable("down")

    class Storage:
        async def ping(self):
            return None

    monkeypatch.setattr(auth_routes, "get_gateway", lambda: Gateway())
    monkeypatch.setattr("app.api.routes.get_storage", lambda: Storage())  # never the real bucket
    monkeypatch.setenv("R2_ACCOUNT_ID", "acct")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret")
    try:
        body = TestClient(create_app()).get("/api/health").json()
    finally:
        config.get_settings.cache_clear()
    assert body["status"] == "degraded" and body["database"]["ok"] is False and body["storage"]["ok"] is True
    assert {"database", "storage", "analysis"} <= set(body)
    assert "sb_secret" not in json.dumps(body)


def test_the_health_route_stays_minimal_without_probes():
    config.get_settings.cache_clear()
    from app.main import create_app

    body = TestClient(create_app()).get("/api/health").json()
    assert body["status"] == "ok" and "database" not in body


# -- gateway calls ------------------------------------------------------------------------

SETTINGS = Settings(supabase_url="https://example.supabase.co/", supabase_anon_key="sb_publishable_x",
                    supabase_service_role_key="sb_secret_y")


def gateway(reply):
    seen = []

    def handler(request):
        seen.append(request)
        return reply(request) if callable(reply) else reply

    return SupabaseGateway(SETTINGS, client=httpx.AsyncClient(transport=httpx.MockTransport(handler))), seen


def body(request):
    return json.loads(request.content)


def test_usage_count_calls_the_job_function():
    gw, seen = gateway(httpx.Response(200, json=12))
    assert run(gw.analysis_usage_count("modal")) == 12
    assert seen[0].url.path == "/rest/v1/rpc/analysis_usage_count" and body(seen[0]) == {"p_runner": "modal"}
    assert seen[0].headers["apikey"] == "sb_secret_y"


def test_watchdog_runs_returns_run_ids_and_actions():
    gw, seen = gateway(httpx.Response(200, json=[{"run_id": "r1", "action": "requeued"}]))
    assert run(gw.watchdog_runs("dev", 120, 900)) == [{"run_id": "r1", "action": "requeued"}]
    assert body(seen[0]) == {"p_environment": "dev", "p_stale_s": 120, "p_timeout_s": 900}


@pytest.mark.parametrize("rows", [["r1", "r2"], [{"redispatch_queued_runs": "r1"}, {"redispatch_queued_runs": "r2"}]])
def test_redispatch_reads_either_reply_shape(rows):
    gw, seen = gateway(httpx.Response(200, json=rows))
    assert run(gw.redispatch_queued_runs("main", 120)) == ["r1", "r2"]
    assert body(seen[0]) == {"p_environment": "main", "p_older_s": 120, "p_limit": 20}


def test_ping_reads_one_row_and_raises_when_down():
    gw, seen = gateway(httpx.Response(200, json=[]))
    run(gw.ping())
    assert seen[0].url.path == "/rest/v1/sessions" and seen[0].url.params["limit"] == "1"
    gw, _ = gateway(httpx.Response(503, json={}))
    with pytest.raises(SupabaseUnavailable):
        run(gw.ping())


def test_a_failing_rpc_is_unavailable():
    gw, _ = gateway(httpx.Response(500, json={"code": "XX000"}))
    with pytest.raises(SupabaseUnavailable):
        run(gw.watchdog_runs("dev", 120, 900))


def test_a_dev_watchdog_asks_only_for_dev_runs_and_main_only_for_main():
    """The database functions filter by environment (tests/db); here, each backend asks for its own."""
    for env in ("dev", "main"):
        store, dispatcher = WatchdogStore([{"run_id": f"{env}-run", "action": "requeued"}], queued=[f"{env}-lost"]), Dispatcher()
        out = run(analysis_watchdog.tick(store, dispatcher, Settings(analysis_runner="modal", modal_environment=env)))
        assert {c[1] for c in store.calls} == {env}
        assert dispatcher.runs == [f"{env}-run", f"{env}-lost"] and out["spawned"] == dispatcher.runs


def test_watchdog_enabled_turns_the_task_off(monkeypatch):
    monkeypatch.setenv("WATCHDOG_ENABLED", "false")
    assert Settings().watchdog_enabled is False
    monkeypatch.setenv("WATCHDOG_ENABLED", "true")
    assert Settings().watchdog_enabled is True


def test_the_lifespan_starts_the_watchdog_only_when_enabled(monkeypatch):
    from app import main

    started = []

    async def fake_watchdog(*args):
        started.append(args[2].run_environment)
        await asyncio.sleep(3600)

    monkeypatch.setattr(main, "watchdog_forever", fake_watchdog)
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sb_secret_test")
    monkeypatch.setenv("MODAL_ENVIRONMENT", "main")
    for enabled, expected in (("false", []), ("true", ["main"])):
        monkeypatch.setenv("WATCHDOG_ENABLED", enabled)
        config.get_settings.cache_clear()
        started.clear()
        try:
            with TestClient(main.create_app()):
                pass
        finally:
            config.get_settings.cache_clear()
        assert started == expected
