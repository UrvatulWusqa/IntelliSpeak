from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import get_settings
from app.api import auth_routes
from app.services import health as health_checks
from app.services.content import converter
from app.services.r2 import get_storage

router = APIRouter(prefix="/api")


@router.get("/health", tags=["system"])
async def health() -> dict:
    """Public health check, no token needed (spec 7.4): liveness, LibreOffice, and
    whether the database and R2 answer (cached 30 s), the analysis runner and,
    for the local runner, the GPU. ``status`` is "degraded" when the database or
    R2 doesn't answer; the reply is 200 either way."""
    settings = get_settings()
    body = {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.version,
        "environment": settings.environment,
        "time": datetime.now(timezone.utc).isoformat(),
        "libreoffice": converter.status(),
    }
    if settings.health_probes_enabled:
        database = auth_routes.get_gateway().ping if settings.supabase_url and settings.supabase_service_role_key else None
        storage = get_storage().ping if settings.r2_configured else None
        checks = await health_checks.report(settings, database, storage)
        body.update({k: checks[k] for k in ("database", "storage", "analysis")})
        if checks["degraded"]:
            body["status"] = "degraded"
    return body


@router.get("/me", tags=["auth"])
def me(user: AuthenticatedUser = Depends(get_current_user)) -> dict:
    """Returns the caller's identity from their verified Supabase token."""
    return {"id": user.id, "email": user.email, "role": user.role}
