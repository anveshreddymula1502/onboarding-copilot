"""Application factory. Run locally with ``docker compose up backend`` (see README)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from app.api import admin, health, me, workflows
from app.auth.tokens import HttpJwksSource, JwksSource, KeySet, TokenVerifier
from app.config import Settings, get_settings
from app.errors import install_error_handlers
from app.observability.correlation import correlation_middleware
from app.observability.logging import configure_logging
from app.persistence.db import Database

log = structlog.get_logger(__name__)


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
    install_error_handlers(app)
    app.middleware("http")(correlation_middleware)
    app.include_router(health.router)
    app.include_router(workflows.router, prefix="/api/v1")
    app.include_router(me.router, prefix="/api/v1")
    app.include_router(admin.router, prefix="/api/v1")
    return app
