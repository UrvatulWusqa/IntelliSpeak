"""Supabase and R2 access for a runner (spec 7).

Calls the job functions from the Module 4 migration over PostgREST with the
service key, the same way the backend's SupabaseGateway does, and reads the
audio from R2 with the object-only key. Synchronous: a runner does one run at
a time, with the heartbeat in its own thread.
"""

from __future__ import annotations

from typing import Any

import httpx

from analysis.config import AnalysisSettings
from analysis.feedback import AREA_SUBSCORE, Context


class JobStoreError(RuntimeError):
    """Supabase or R2 failed; the run is worth retrying."""


def service_headers(service_key: str) -> dict[str, str]:
    """New ``sb_secret_`` keys go in ``apikey`` only; legacy JWT keys also as a bearer token."""
    headers = {"apikey": service_key, "Content-Type": "application/json"}
    if not service_key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {service_key}"
    return headers


class JobClient:
    def __init__(self, base_url: str, service_key: str, client: httpx.Client | None = None):
        self.base = base_url.rstrip("/")
        self.headers = service_headers(service_key)
        self.client = client or httpx.Client(timeout=httpx.Timeout(15.0))

    @classmethod
    def from_settings(cls, settings: AnalysisSettings) -> JobClient:
        settings.require_database()
        return cls(settings.supabase_url, settings.supabase_service_role_key)

    def close(self) -> None:
        self.client.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {**self.headers, **kwargs.pop("headers", {})}
        try:
            response = self.client.request(method, f"{self.base}{path}", headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise JobStoreError(f"{method} {path.split('?')[0]}: {type(exc).__name__}") from exc
        if response.status_code >= 400:
            # The body can echo row values; keep only the status and PostgREST's error code.
            code = ""
            try:
                code = str(response.json().get("code", ""))
            except ValueError:
                pass
            raise JobStoreError(f"{method} {path.split('?')[0]} returned {response.status_code} {code}".strip())
        return response

    def _rpc(self, fn: str, payload: dict[str, Any]) -> Any:
        response = self._request("POST", f"/rest/v1/rpc/{fn}", json=payload)
        return response.json() if response.content else None

    # -- job functions ------------------------------------------------------

    def claim_run(self, run_id: str, runner: str) -> dict[str, Any] | None:
        rows = self._rpc("claim_run", {"p_id": run_id, "p_runner": runner})
        return rows[0] if rows else None

    def claim_next_run(self, runner: str, modules: list[str]) -> dict[str, Any] | None:
        rows = self._rpc("claim_next_run", {"p_runner": runner, "p_modules": modules})
        return rows[0] if rows else None

    def heartbeat(self, run_id: str) -> bool:
        return bool(self._rpc("heartbeat_run", {"p_id": run_id}))

    def set_progress(self, run_id: str, progress: int, label: str) -> bool:
        return bool(self._rpc("set_run_progress", {"p_id": run_id, "p_progress": progress, "p_label": label}))

    def end_run(self, run_id: str, status: str, *, error: str | None = None,
                metrics: dict[str, int] | None = None, retryable: bool = True) -> str:
        return self._rpc("end_run", {"p_id": run_id, "p_status": status, "p_error": error,
                                     "p_metrics": metrics or {}, "p_retryable": retryable})

    def release_run(self, run_id: str) -> bool:
        """Puts a running run back in the queue without using an attempt (worker shutdown)."""
        return bool(self._rpc("release_run", {"p_id": run_id}))

    # -- rows ---------------------------------------------------------------

    def session_media(self, session_id: str) -> dict[str, Any]:
        response = self._request(
            "GET", "/rest/v1/sessions",
            params={"id": f"eq.{session_id}", "select": "id,user_id,audio_key,media_status"})
        rows = response.json()
        if not rows:
            raise JobStoreError("session not found")
        return rows[0]

    def coaching_context(self, user_id: str) -> Context:
        """The user's level and concise-cues setting, and the exercise catalogue for
        the speech focus areas (spec 6.12). Defaults when they can't be read: the
        recommendations still work, only their exercises may not match the level."""
        try:
            profile = self._request("GET", "/rest/v1/profiles", params={
                "id": f"eq.{user_id}", "select": "skill_level,concise_cues"}).json()
            catalog = self._request("GET", "/rest/v1/exercise_catalog", params={
                "focus_area": f"in.({','.join(AREA_SUBSCORE)})", "active": "is.true",
                "select": "id,focus_area,skill_levels,sort_order", "order": "sort_order"}).json()
        except (JobStoreError, ValueError):
            return Context()
        row = profile[0] if profile else {}
        return Context(skill_level=row.get("skill_level") or "beginner",
                       concise_cues=row.get("concise_cues") is not False,
                       catalog=tuple(catalog) if catalog else None)

    def save_transcript(self, row: dict[str, Any]) -> None:
        self._request("POST", "/rest/v1/transcripts", params={"on_conflict": "session_id"}, json=row,
                      headers={"Prefer": "resolution=merge-duplicates,return=minimal"})

    def save_result(self, row: dict[str, Any]) -> None:
        self._request("POST", "/rest/v1/analysis_results", params={"on_conflict": "session_id,module"}, json=row,
                      headers={"Prefer": "resolution=merge-duplicates,return=minimal"})


class AudioStore:
    """Reads recordings from the R2 bucket (S3 API) with the object-only key."""

    def __init__(self, settings: AnalysisSettings, client: Any | None = None):
        self.bucket = settings.r2_bucket
        if client is None:
            settings.require_storage()
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "s3", endpoint_url=settings.r2_endpoint, region_name="auto",
                aws_access_key_id=settings.r2_access_key_id,
                aws_secret_access_key=settings.r2_secret_access_key,
                config=Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=10, read_timeout=60))
        self.client = client

    def download(self, key: str) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:  # noqa: BLE001 - botocore raises many types
            raise JobStoreError(f"audio download failed: {type(exc).__name__}") from exc
