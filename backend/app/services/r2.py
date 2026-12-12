"""Cloudflare R2 for recordings (Module 4 spec 5.1, 5.2 and 9).

The bucket is private. The browser only ever gets presigned links: PUT links
valid for 15 minutes and locked to one key and one content type, and (later)
GET links for playback. Presigned links can't limit size, so every upload is
checked afterwards with HEAD and, for audio, a ranged GET of its header.

boto3 is synchronous, so each call runs in the thread pool. Logs never include
presigned URLs (spec 9).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Protocol

from fastapi.concurrency import run_in_threadpool

from app.core.config import Settings, get_settings


class StorageUnavailable(Exception):
    """R2 failed or isn't configured: 503 storage_unavailable."""


class RecordingStorage(Protocol):
    async def presign_put(self, key: str, content_type: str, expires_s: int) -> dict[str, Any]: ...
    async def presign_get(self, key: str, expires_s: int) -> dict[str, Any]: ...
    async def head(self, key: str) -> dict[str, Any] | None: ...
    async def read_range(self, key: str, start: int, end: int) -> bytes: ...
    async def delete(self, keys: list[str]) -> None: ...


class R2Storage:
    def __init__(self, settings: Settings, client: Any | None = None):
        self.bucket = settings.r2_bucket
        self._settings = settings
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            if not self._settings.r2_configured:
                raise StorageUnavailable("R2 is not configured")
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "s3", endpoint_url=self._settings.r2_endpoint, region_name="auto",
                aws_access_key_id=self._settings.r2_access_key_id,
                aws_secret_access_key=self._settings.r2_secret_access_key,
                config=Config(signature_version="s3v4", request_checksum_calculation="when_required",
                              response_checksum_validation="when_required",
                              retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=5, read_timeout=20),
            )
        return self._client

    async def _call(self, fn, *args, **kwargs):
        try:
            return await run_in_threadpool(fn, *args, **kwargs)
        except StorageUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - botocore raises many types
            raise StorageUnavailable(type(exc).__name__) from exc

    async def presign_put(self, key: str, content_type: str, expires_s: int) -> dict[str, Any]:
        def sign() -> str:
            return self.client.generate_presigned_url(
                "put_object", Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type},
                ExpiresIn=expires_s, HttpMethod="PUT")

        url = await self._call(sign)
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_s)
        return {"url": url, "method": "PUT", "headers": {"Content-Type": content_type}, "expires_at": expires_at}

    async def presign_get(self, key: str, expires_s: int) -> dict[str, Any]:
        """A viewing link for playback (spec 5.1): GET only, for one key."""
        def sign() -> str:
            return self.client.generate_presigned_url(
                "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=expires_s, HttpMethod="GET")

        url = await self._call(sign)
        return {"url": url, "expires_at": datetime.now(timezone.utc) + timedelta(seconds=expires_s)}

    async def ping(self) -> None:
        """HEAD of the bucket, for the health check; raises when unreachable."""
        await self._call(lambda: self.client.head_bucket(Bucket=self.bucket))

    async def head(self, key: str) -> dict[str, Any] | None:
        def head() -> dict[str, Any] | None:
            from botocore.exceptions import ClientError

            try:
                reply = self.client.head_object(Bucket=self.bucket, Key=key)
            except ClientError as exc:
                if str(exc.response.get("Error", {}).get("Code")) in ("404", "NoSuchKey", "NotFound"):
                    return None
                raise
            return {"size": int(reply["ContentLength"]), "content_type": reply.get("ContentType", "")}

        return await self._call(head)

    async def read_range(self, key: str, start: int, end: int) -> bytes:
        def read() -> bytes:
            return self.client.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={start}-{end}")["Body"].read()

        return await self._call(read)

    async def delete(self, keys: list[str]) -> None:
        keys = [k for k in keys if k]
        if not keys:
            return

        def delete() -> None:
            reply = self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": [{"Key": k} for k in keys],
                                                                         "Quiet": True})
            if reply.get("Errors"):
                raise StorageUnavailable(f"{len(reply['Errors'])} objects not deleted")

        await self._call(delete)


@lru_cache
def _storage() -> R2Storage:
    return R2Storage(get_settings())


def get_storage() -> RecordingStorage:
    return _storage()
