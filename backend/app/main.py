from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.api.admin import router as admin_router
from app.api.agent import router as agent_router
from app.api.auth import router as auth_router
from app.api.customer import router as customer_router
from app.api.owner import router as owner_router
from app.api.plans import router as plans_router
from app.api.shops import router as shops_router
from app.core.config import Settings, get_settings
from app.core.rate_limit import limiter


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    resolved_settings = settings or get_settings()
    is_production = resolved_settings.is_production

    application = FastAPI(
        title=resolved_settings.app_name,
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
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

    application.include_router(auth_router)
    application.include_router(plans_router)
    application.include_router(shops_router)
    application.include_router(customer_router)
    application.include_router(owner_router)
    application.include_router(admin_router)
    application.include_router(agent_router)

    @application.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return application


app = create_app()
