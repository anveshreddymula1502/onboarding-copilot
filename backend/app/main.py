"""Application factory. Run locally with ``docker compose up backend`` (see README)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from app.api import health, workflows
from app.config import Settings, get_settings
from app.errors import install_error_handlers
from app.observability.correlation import correlation_middleware
from app.observability.logging import configure_logging
from app.persistence.db import Database

log = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    db = Database(settings.database_url.get_secret_value())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        log.info(
            "startup",
            app_env=settings.app_env,
            dev_identity_enabled=settings.dev_identity_enabled,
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
    install_error_handlers(app)
    app.middleware("http")(correlation_middleware)
    app.include_router(health.router)
    app.include_router(workflows.router, prefix="/api/v1")
    return app
