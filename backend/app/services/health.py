"""What GET /api/health reports beyond liveness (Module 4 spec 7.4): the
database, R2, the analysis runner and, for the local runner, the GPU.

Each probe has a short timeout and the answer is cached for 30 seconds, so the
public endpoint can't be used to load the database or the bucket. Reports
reachability and timings only, never keys, URLs or error text.
"""

from __future__ import annotations

import asyncio
import time
from functools import lru_cache
from typing import Any, Awaitable, Callable

from app.core.config import Settings

CACHE_S = 30.0
PROBE_TIMEOUT_S = 3.0

_cache: dict[str, Any] = {"at": 0.0, "value": None}
_lock = asyncio.Lock()


async def _timed(probe: Callable[[], Awaitable[Any]]) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        await asyncio.wait_for(probe(), PROBE_TIMEOUT_S)
        ok = True
    except Exception:  # noqa: BLE001 - reported as not reachable; details stay out of a public reply
        ok = False
    return {"ok": ok, "ms": round((time.perf_counter() - started) * 1000)}


@lru_cache(maxsize=1)
def gpu_status() -> dict[str, Any]:
    """CUDA as PyTorch sees it in this process (checked once). For the local runner only."""
    try:
        import torch  # noqa: PLC0415 - optional, heavy
    except ImportError:
        return {"available": False, "name": None, "reason": "torch_not_installed"}
    if not torch.cuda.is_available():
        return {"available": False, "name": None, "reason": "cuda_unavailable"}
    return {"available": True, "name": torch.cuda.get_device_name(0), "reason": None}


async def report(settings: Settings, database: Callable[[], Awaitable[Any]] | None,
                 storage: Callable[[], Awaitable[Any]] | None, now: float | None = None) -> dict[str, Any]:
    """{database, storage, analysis, degraded}; ``None`` probes are reported as not configured."""
    now = time.monotonic() if now is None else now
    async with _lock:
        if _cache["value"] is not None and now - _cache["at"] < CACHE_S:
            return _cache["value"]
        db, r2 = await asyncio.gather(
            _timed(database) if database else asyncio.sleep(0, {"ok": False, "ms": None, "configured": False}),
            _timed(storage) if storage else asyncio.sleep(0, {"ok": False, "ms": None, "configured": False}))
        analysis: dict[str, Any] = {"runner": settings.analysis_runner}
        if settings.analysis_runner == "modal":
            analysis["environment"] = settings.modal_environment
        else:
            analysis["gpu"] = gpu_status()
        value = {"database": db, "storage": r2, "analysis": analysis,
                 "degraded": not (db["ok"] and r2["ok"])}
        _cache.update(at=now, value=value)
        return value


def clear_cache() -> None:
    _cache.update(at=0.0, value=None)
