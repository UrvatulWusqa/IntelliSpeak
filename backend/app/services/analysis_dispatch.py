"""Hands a queued analysis run to its runner (Module 4 spec 7).

``modal``: spawns the deployed ``analyze_session`` function in
MODAL_ENVIRONMENT, which claims the run itself. ``local``: nothing to do; the
local worker polls ``claim_next_run``. A failed spawn leaves the run queued;
the watchdog (Phase 8) spawns runs still queued after 2 minutes.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Protocol

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class Dispatcher(Protocol):
    async def dispatch(self, run_id: str) -> bool: ...


class LocalDispatcher:
    async def dispatch(self, run_id: str) -> bool:
        logger.info("run queued for the local worker run=%s", run_id)
        return True


class ModalDispatcher:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._function = None

    def _resolve(self):
        if self._function is None:
            import modal

            client = None
            if self.settings.modal_token_id and self.settings.modal_token_secret:
                client = modal.Client.from_credentials(self.settings.modal_token_id, self.settings.modal_token_secret)
            self._function = modal.Function.from_name(
                self.settings.modal_app_name, "analyze_session",
                environment_name=self.settings.modal_environment, client=client)
        return self._function

    async def dispatch(self, run_id: str) -> bool:
        try:
            call = await self._resolve().spawn.aio(run_id)
        except Exception as exc:  # noqa: BLE001 - the run stays queued for the watchdog
            logger.warning("modal spawn failed run=%s error=%s", run_id, type(exc).__name__)
            return False
        logger.info("modal spawned run=%s call=%s env=%s", run_id, getattr(call, "object_id", "?"),
                    self.settings.modal_environment)
        return True


@lru_cache
def _dispatcher() -> Dispatcher:
    settings = get_settings()
    return ModalDispatcher(settings) if settings.analysis_runner == "modal" else LocalDispatcher()


def get_dispatcher() -> Dispatcher:
    return _dispatcher()
