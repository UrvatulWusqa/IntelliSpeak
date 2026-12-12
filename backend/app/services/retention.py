"""Recording retention (Module 4 spec 6.14, FR4.7.2): a backend task at start-up
and then every hour.

Finds upload sessions whose ``retention_expires_at`` has passed and whose media
isn't deleted yet, deletes both R2 objects (audio and video), then sets
``media_status = deleted``. The transcript, results and report are kept, and the
report's player says the recording was deleted (410 ``recording_deleted``).

- **Order:** R2 first, then the row. If R2 fails, the row stays as it was and the
  next pass tries again; a session is never marked deleted while its files exist.
- **Safe to run twice:** deleting a missing object is not an error, and the update
  only matches rows not yet deleted, so a laptop and the deployed backend can both
  run it. ``RETENTION_ENABLED=false`` turns it off on a machine.
- **Backup:** the bucket's lifecycle rule deletes any object older than 15 days.

Logs session ids and counts only.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Protocol

from app.services.r2 import StorageUnavailable

logger = logging.getLogger(__name__)

INTERVAL_S = 3600
BATCH = 50


class RetentionStore(Protocol):
    async def expired_recordings(self, now: datetime, limit: int) -> list[dict[str, Any]]: ...
    async def mark_media_deleted(self, session_id: str) -> bool: ...


class RetentionStorage(Protocol):
    async def delete(self, keys: list[str]) -> None: ...


async def sweep(store: RetentionStore, storage: RetentionStorage, now: datetime | None = None,
                batch: int = BATCH) -> dict[str, int]:
    """One pass over every expired recording; returns counts (for the log and tests)."""
    now = now or datetime.now(timezone.utc)
    deleted = failed = 0
    seen: set[str] = set()
    while True:
        rows = [r for r in await store.expired_recordings(now, batch) if r["id"] not in seen]
        if not rows:
            break
        for row in rows:
            seen.add(row["id"])
            try:
                await storage.delete([row.get("audio_key") or "", row.get("video_key") or ""])
            except StorageUnavailable as exc:
                failed += 1
                logger.warning("retention: R2 delete failed session=%s error=%s", row["id"], exc)
                continue
            if await store.mark_media_deleted(row["id"]):
                deleted += 1
                logger.info("retention: recording deleted session=%s", row["id"])
    if deleted or failed:
        logger.info("retention pass deleted=%d failed=%d", deleted, failed)
    return {"deleted": deleted, "failed": failed}


async def retention_forever(store: RetentionStore, storage: RetentionStorage, interval_s: float = INTERVAL_S) -> None:
    """At start-up, then every hour, until cancelled. A failing pass is logged and retried next hour."""
    while True:
        try:
            await sweep(store, storage)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep going; the next pass may work
            logger.warning("retention pass failed error=%s", type(exc).__name__)
        await asyncio.sleep(interval_s)
