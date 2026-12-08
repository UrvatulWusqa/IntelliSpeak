import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth_routes, content_routes, recording_routes
from app.api.errors import register_error_handlers
from app.api.routes import router
from app.core.auth import SupabaseAuthMiddleware
from app.core.config import get_settings
from app.services.analysis_dispatch import get_dispatcher
from app.services.analysis_watchdog import watchdog_forever
from app.services.content import converter, importer
from app.services.content.script_job import sweep_forever
from app.services.r2 import get_storage
from app.services.retention import retention_forever
from app.services.llm.gemini_gateway import close_llm_gateway

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    await converter.init_converter(settings.soffice_path, settings.libreoffice_enabled)
    configured = bool(settings.supabase_url and settings.supabase_service_role_key)
    tasks = []
    if settings.job_sweep_enabled and configured:
        tasks.append(asyncio.create_task(sweep_forever(content_routes.get_content_store())))
    elif settings.job_sweep_enabled:
        logger.warning("Supabase is not configured, so stuck script jobs won't be swept")
    if settings.import_cleanup_enabled and configured:
        tasks.append(asyncio.create_task(importer.housekeeping_forever(content_routes.get_content_store())))
    if settings.retention_enabled and configured and settings.r2_configured:
        tasks.append(asyncio.create_task(retention_forever(recording_routes.get_recording_store(), get_storage())))
    elif settings.retention_enabled and configured:
        logger.warning("R2 is not configured, so expired recordings won't be deleted")
    if settings.watchdog_enabled and configured:
        tasks.append(asyncio.create_task(watchdog_forever(recording_routes.get_recording_store(), get_dispatcher(),
                                                          settings)))
    yield
    for task in tasks:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    gateway = auth_routes._gateway
    if gateway is not None and hasattr(gateway, "aclose"):
        await gateway.aclose()
        auth_routes._gateway = None
    await close_llm_gateway()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version=settings.version, lifespan=lifespan)

    # Starlette runs the middleware added last first, so CORS wraps auth and
    # 401 responses still carry CORS headers for the browser.
    app.add_middleware(SupabaseAuthMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Retry-After", "Content-Disposition"],
    )

    register_error_handlers(app)
    app.include_router(router)
    app.include_router(auth_routes.router)
    app.include_router(content_routes.router)
    app.include_router(recording_routes.router)
    app.include_router(recording_routes.usage_router)
    return app


app = create_app()
