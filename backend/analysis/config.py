"""Pipeline settings, read from environment variables (spec 7.4: no laptop paths).

On Modal they come from the function's secrets; locally from the repo's .env.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

MODEL_SIZES = ("small", "medium", "turbo", "large")
BACKENDS = ("ct2", "transformers")
DEVICES = ("cuda", "cpu")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class AnalysisSettings:
    crisper_model: str = "medium"
    crisper_backend: str = "ct2"
    device: str = "cuda"
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket: str = "intellispeak-recordings"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AnalysisSettings:
        env = os.environ if env is None else env

        def get(name: str, default: str = "") -> str:
            return (env.get(name) or default).strip()

        settings = cls(
            crisper_model=get("CRISPER_MODEL", "medium").lower(),
            crisper_backend=get("CRISPER_BACKEND", "ct2").lower(),
            device=get("ANALYSIS_DEVICE", "cuda").lower(),
            supabase_url=get("SUPABASE_URL").rstrip("/"),
            supabase_service_role_key=get("SUPABASE_SERVICE_ROLE_KEY"),
            r2_account_id=get("R2_ACCOUNT_ID"),
            r2_access_key_id=get("R2_ACCESS_KEY_ID"),
            r2_secret_access_key=get("R2_SECRET_ACCESS_KEY"),
            r2_bucket=get("R2_BUCKET", "intellispeak-recordings"),
        )
        if settings.crisper_model not in MODEL_SIZES:
            raise ConfigError(f"CRISPER_MODEL must be one of {', '.join(MODEL_SIZES)}")
        if settings.crisper_backend not in BACKENDS:
            raise ConfigError(f"CRISPER_BACKEND must be one of {', '.join(BACKENDS)}")
        if settings.device not in DEVICES:
            raise ConfigError(f"ANALYSIS_DEVICE must be one of {', '.join(DEVICES)}")
        return settings

    @property
    def r2_endpoint(self) -> str:
        return f"https://{self.r2_account_id}.r2.cloudflarestorage.com"

    def require_database(self) -> None:
        if not (self.supabase_url and self.supabase_service_role_key):
            raise ConfigError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required to run jobs")

    def require_storage(self) -> None:
        if not (self.r2_account_id and self.r2_access_key_id and self.r2_secret_access_key and self.r2_bucket):
            raise ConfigError("R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY and R2_BUCKET are required")
