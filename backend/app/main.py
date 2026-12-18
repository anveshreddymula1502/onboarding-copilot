"""Application factory. Run locally with ``docker compose up backend`` (see README)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response

from app.api import admin, health, me, ops_metrics, workflows
from app.api.ratelimit import RateLimiter
from app.auth.tokens import HttpJwksSource, JwksSource, KeySet, TokenVerifier
from app.config import Settings, get_settings
from app.errors import install_error_handlers
from app.observability.correlation import correlation_middleware
from app.observability.logging import configure_logging
from app.persistence.db import Database

log = structlog.get_logger(__name__)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def create_app(
    settings: Settings | None = None, *, jwks_source: JwksSource | None = None
) -> FastAPI:
    """``jwks_source`` overrides fetching keys from ``AUTH_JWKS_URL`` (used by tests)."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    db = Database(settings.database_url.get_secret_value())
    token_verifier = TokenVerifier(
        KeySet(
            jwks_source or HttpJwksSource(settings.auth_jwks_url),
            cache_seconds=settings.auth_jwks_cache_seconds,
        ),
        issuer=settings.auth_issuer,
        audience=settings.auth_audience,
        algorithms=settings.auth_algorithms,
        roles_claim=settings.auth_roles_claim,
        leeway_seconds=settings.auth_leeway_seconds,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        log.info(
            "startup",
            app_env=settings.app_env,
            auth_issuer=settings.auth_issuer,
            auth_audience=settings.auth_audience,
        )
        yield
        await db.dispose()

    app = FastAPI(
        title="IAM Onboarding API",
        version="0.1.0",
        description="Prototype. Not approved for production use.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.token_verifier = token_verifier
    app.state.rate_limiter = RateLimiter(settings.rate_limit_mutations_per_minute)
    install_error_handlers(app)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response: Response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    app.middleware("http")(correlation_middleware)
    app.include_router(health.router)
    app.include_router(ops_metrics.router)
    app.include_router(workflows.router, prefix="/api/v1")
    app.include_router(me.router, prefix="/api/v1")
    app.include_router(admin.router, prefix="/api/v1")
    # Route templates for metric labels; anything else is counted as "unmatched".
    app.state.known_routes = {
        path.replace("{workflow_id}", "{id}") for path in app.openapi()["paths"]
    } | {"/metrics", "/docs", "/openapi.json"}
    return app
