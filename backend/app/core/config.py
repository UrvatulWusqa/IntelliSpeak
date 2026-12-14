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
    version: str = "0.3.0"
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

    # Module 2: Gemini (spec 7.1). The model names and the two limits below are
    # placeholders: check the free-plan limits for each model in AI Studio and set
    # them in .env. The API key lives only in the backend's environment.
    gemini_api_key: str = ""
    gemini_model_main: str = "gemini-2.5-flash"  # outline and script
    gemini_model_chat: str = "gemini-3.5-flash-lite"  # refine and teleprompter points
    gemini_rpm: int = 10  # per-minute request limit for the whole project
    project_daily_requests: int = 200  # 90% of the lowest requests-per-day limit in use
    # Plays back recorded replies instead of calling Gemini (demo mode, spec 11.1).
    gemini_fake: bool = False
    gemini_fixtures_dir: str = str(Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "gemini")

    # Module 2: per-user daily AI limits (FR2.8.1). They reset at midnight Pacific time.
    user_daily_generations: int = 5
    user_daily_refines: int = 15
    # Briefs the server refused (rule checks or the AI's check, FR2.8.5). They use no generation.
    user_daily_invalid_briefs: int = 5

    # Module 2: one speaking rate for every length figure (spec 6.1).
    speaking_wpm: int = 140
    # Module 2: fail and refund script jobs lost on a restart (spec 6.3). Runs at
    # startup and every minute; off in tests.
    job_sweep_enabled: bool = True

    # Module 2: LibreOffice for .ppt files and slide images (spec 6.7). Empty
    # SOFFICE_PATH looks in the usual install folders. Without LibreOffice,
    # imports take .pptx only and slides show as text.
    soffice_path: str = ""
    libreoffice_enabled: bool = True
    # Module 2: delete uploads never imported after 24 hours, and fail slide renders
    # a restart cut short (spec 6.7). Runs at startup and every hour; off in tests.
    import_cleanup_enabled: bool = True
    # Module 2: slide images in the import script request (spec 7.2), sized for the
    # Gemini free plan: at most this many images per deck, and an estimated input of
    # at most IMPORT_TOKEN_BUDGET tokens (characters / 4 plus TOKENS_PER_IMAGE each).
    import_images_max: int = 20
    import_token_budget: int = 60000
    tokens_per_image: int = 280

    # Module 4: recordings in Cloudflare R2 (spec 5, 9). The object-only key;
    # the admin key is only for scripts/r2_setup.py.
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket: str = "intellispeak-recordings"
    recording_retention_days: int = 14
    # Module 4: where analysis runs (spec 7). modal spawns the deployed function in
    # MODAL_ENVIRONMENT; local leaves runs queued for the local worker.
    analysis_runner: str = "modal"
    modal_environment: str = "dev"
    modal_app_name: str = "intellispeak-analysis"
    # Optional: without them the Modal client uses the machine's `modal setup` profile.
    modal_token_id: str = ""
    modal_token_secret: str = ""
    # Modal runs claimed this calendar month (UTC) before new uploads and retries get
    # analysis_busy (spec 6.1). Unset: 120 in the dev environment, 150 otherwise.
    modal_monthly_run_limit: int | None = None
    # The minute task that re-spawns lost Modal runs and fails or re-queues stuck
    # ones (spec 7.3), for this backend's own environment only. Turn it off on a
    # machine that shouldn't run it. Off in tests.
    watchdog_enabled: bool = True
    # The hourly task that deletes recordings past retention_expires_at (spec 6.14).
    # Safe on several machines at once; turn it off on one that shouldn't run it. Off in tests.
    retention_enabled: bool = True
    # GET /api/health also checks the database and R2 (cached 30 s). Off in tests.
    health_probes_enabled: bool = True

    cloudinary_cloud_name: str = ""
    cloudinary_api_key: str = ""
    cloudinary_api_secret: str = ""

    cors_origins: str = "http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def modal_run_limit(self) -> int:
        if self.modal_monthly_run_limit is not None:
            return self.modal_monthly_run_limit
        return 120 if self.modal_environment == "dev" else 150

    @property
    def run_environment(self) -> str:
        """Stamped on every run this backend dispatches; its watchdog handles only these."""
        return self.modal_environment if self.analysis_runner == "modal" else "local"

    @property
    def r2_endpoint(self) -> str:
        return f"https://{self.r2_account_id}.r2.cloudflarestorage.com"

    @property
    def r2_configured(self) -> bool:
        return bool(self.r2_account_id and self.r2_access_key_id and self.r2_secret_access_key and self.r2_bucket)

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
