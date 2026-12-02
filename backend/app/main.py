from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth_routes
from app.api.routes import router
from app.core.auth import SupabaseAuthMiddleware
from app.core.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    gateway = auth_routes._gateway
    if gateway is not None and hasattr(gateway, "aclose"):
        await gateway.aclose()
        auth_routes._gateway = None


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
        expose_headers=["Retry-After"],
    )

    app.include_router(router)
    app.include_router(auth_routes.router)
    return app


app = create_app()
