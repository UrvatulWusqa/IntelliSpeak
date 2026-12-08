"""The analysis watchdog (Module 4 spec 7.3): a backend task once a minute.

- **Time limit:** a run started more than 15 minutes ago fails with ``timeout``.
- **Stale heartbeat:** a running run with no heartbeat for 2 minutes is put back
  in the queue if it has an attempt left, otherwise failed; a re-queued run is
  handed to the runner straight away.
- **Lost dispatch:** with the Modal runner, a run still queued 2 minutes after
  it last changed is spawned again (``redispatch_queued_runs`` moves it on, so
  each one is spawned at most once per 2 minutes). The local worker polls the
  queue itself, so nothing is spawned for it.

Only runs this backend's environment dispatched (``Settings.run_environment``:
its MODAL_ENVIRONMENT, or ``local``) are touched, so a laptop on Modal dev and
the deployed app on Modal main can share one database without re-sending or
re-queuing each other's runs. ``WATCHDOG_ENABLED=false`` turns it off.

All in the database functions of migrations 20261215000000 and
20261216000000; this loop only calls them and the dispatcher. Logs ids,
counts and actions only.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Protocol

from app.core.config import Settings
from app.services.analysis_dispatch import Dispatcher

logger = logging.getLogger(__name__)

INTERVAL_S = 60
STALE_S = 120
TIMEOUT_S = 900
LOST_DISPATCH_S = 120


class WatchdogStore(Protocol):
    async def watchdog_runs(self, environment: str, stale_s: int, timeout_s: int) -> list[dict[str, str]]: ...
    async def redispatch_queued_runs(self, environment: str, older_s: int, limit: int = 20) -> list[str]: ...


async def tick(store: WatchdogStore, dispatcher: Dispatcher, settings: Settings) -> dict[str, Any]:
    """One pass; returns what it did (for the log and tests)."""
    environment = settings.run_environment
    actions = await store.watchdog_runs(environment, STALE_S, TIMEOUT_S)
    for a in actions:
        logger.warning("watchdog %s run=%s env=%s", a["action"], a["run_id"], environment)
    requeued = [a["run_id"] for a in actions if a["action"] == "requeued"]
    spawned: list[str] = []
    if settings.analysis_runner == "modal":
        for run_id in requeued:
            if await dispatcher.dispatch(run_id):
                spawned.append(run_id)
        for run_id in await store.redispatch_queued_runs(environment, LOST_DISPATCH_S):
            logger.warning("watchdog re-spawning a queued run run=%s", run_id)
            if await dispatcher.dispatch(run_id):
                spawned.append(run_id)
    return {"actions": actions, "spawned": spawned}


async def watchdog_forever(store: WatchdogStore, dispatcher: Dispatcher, settings: Settings,
                           interval_s: float = INTERVAL_S) -> None:
    """Runs ``tick`` every minute until cancelled. A failing pass is logged once until one succeeds."""
    failing = False
    while True:
        try:
            await tick(store, dispatcher, settings)
            if failing:
                logger.info("watchdog recovered")
            failing = False
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep watching; the next pass may work
            if not failing:
                logger.warning("watchdog pass failed error=%s", type(exc).__name__)
            failing = True
        await asyncio.sleep(interval_s)
