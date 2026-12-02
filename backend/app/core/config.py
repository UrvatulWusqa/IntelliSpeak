"""Application settings, loaded from the repo-root .env (or the environment)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT_DIR / ".env", Path(__file__).resolve().parents[2] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "IntelliSpeak API"
    version: str = "0.2.0"
    environment: str = "development"

    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_secret: str = ""
    supabase_jwt_audience: str = "authenticated"

    # FR1.7: lock an email after this many consecutive failed sign-ins.
    login_max_attempts: int = 5
    login_lock_minutes: int = 15
    # Read the client IP from X-Forwarded-For. Turn on only behind a trusted proxy.
    trust_proxy_headers: bool = False

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    cloudinary_cloud_name: str = ""
    cloudinary_api_key: str = ""
    cloudinary_api_secret: str = ""

    cors_origins: str = "http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def supabase_base_url(self) -> str:
        return self.supabase_url.rstrip("/")

    @property
    def supabase_issuer(self) -> str:
        return f"{self.supabase_base_url}/auth/v1" if self.supabase_url else ""

    @property
    def supabase_jwks_url(self) -> str:
        return f"{self.supabase_issuer}/.well-known/jwks.json" if self.supabase_url else ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
