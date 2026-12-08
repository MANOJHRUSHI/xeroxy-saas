import asyncio
from contextlib import asynccontextmanager
import logging
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy.orm import Session, sessionmaker

from app.api.admin import router as admin_router
from app.api.agent import router as agent_router
from app.api.auth import router as auth_router
from app.api.customer import router as customer_router
from app.api.owner import router as owner_router
from app.api.plans import router as plans_router
from app.api.public import router as public_router
from app.api.shops import router as shops_router
from app.core.config import Settings, get_settings
from app.core.rate_limit import limiter
from app.db.session import SessionLocal, create_db_engine
from app.scripts.cleanup_files import run_cleanup_with_lock
from app.services.storage_service import get_storage_backend

logger = logging.getLogger(__name__)


async def _background_cleanup_loop(
    *,
    interval_seconds: int,
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> None:
    """Periodically run expired-file cleanup in a worker thread without blocking asyncio."""
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await asyncio.to_thread(
                run_cleanup_with_lock,
                session_factory,
                storage=get_storage_backend(settings),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Scheduled file cleanup failed: %s", exc)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    resolved_settings = settings or get_settings()
    is_production = resolved_settings.is_production

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        active_settings = getattr(application.state, "explicit_settings", None) or get_settings()
        if active_settings.is_production and active_settings.storage_backend == "local":
            logger.warning(
                "APP_ENV=production with STORAGE_BACKEND=local: uploaded files and QR codes "
                "are stored on local disk and will not persist across restarts. "
                "Set STORAGE_BACKEND=supabase for persistent storage."
            )

        cleanup_task: Optional[asyncio.Task[None]] = None
        custom_engine = None
        if active_settings.is_cleanup_enabled:
            override_factory = getattr(application.state, "cleanup_session_factory", None)
            if override_factory is not None:
                session_factory = override_factory
            elif getattr(application.state, "explicit_settings", None) is not None:
                custom_engine = create_db_engine(active_settings.database_url)
                session_factory = sessionmaker(
                    bind=custom_engine,
                    autocommit=False,
                    autoflush=False,
                    expire_on_commit=False,
                )
            else:
                session_factory = SessionLocal

            cleanup_task = asyncio.create_task(
                _background_cleanup_loop(
                    interval_seconds=active_settings.cleanup_interval_minutes * 60,
                    session_factory=session_factory,
                    settings=active_settings,
                )
            )
            application.state.cleanup_task = cleanup_task
            logger.info(
                "Started automatic file cleanup task (every %d minute(s)).",
                active_settings.cleanup_interval_minutes,
            )

        try:
            yield
        finally:
            if cleanup_task is not None:
                cleanup_task.cancel()
                await asyncio.gather(cleanup_task, return_exceptions=True)
            if custom_engine is not None:
                custom_engine.dispose()

    application = FastAPI(
        title=resolved_settings.app_name,
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
        lifespan=lifespan,
    )

    application.state.limiter = limiter
    application.state.explicit_settings = settings
    application.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def public_routes_cors_middleware(request: Request, call_next):
        if not request.url.path.startswith("/public/"):
            return await call_next(request)
        if request.method == "OPTIONS":
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type, X-Status-Token",
                    "Access-Control-Max-Age": "600",
                },
            )
        response = await call_next(request)
        response.headers["Access-Control-Allow-Origin"] = "*"
        if "access-control-allow-credentials" in response.headers:
            del response.headers["access-control-allow-credentials"]
        return response

    @application.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        return response

    application.include_router(auth_router)
    application.include_router(plans_router)
    application.include_router(shops_router)
    application.include_router(public_router)
    application.include_router(customer_router)
    application.include_router(owner_router)
    application.include_router(admin_router)
    application.include_router(agent_router)

    @application.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return application


app = create_app()
