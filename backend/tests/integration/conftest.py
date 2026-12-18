"""Integration fixtures: a real PostgreSQL test database, migrated once per session.

Tests do not clean up rows (audit tables are append-only); they use unique IDs, subjects,
and idempotency keys instead.
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth.actor import Actor, Role
from app.config import Settings
from app.main import create_app
from app.persistence.db import Database
from app.workflows.schemas import OnboardingRequest, WorkflowView
from app.workflows.service import WorkflowService
from app.workflows.states import Event
from tests.auth_helpers import TEST_AUDIENCE, TEST_ISSUER, StaticJwksSource
from tests.factories import valid_request

BACKEND_DIR = Path(__file__).resolve().parents[2]
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://onboarding:onboarding_local_only@127.0.0.1:5432/onboarding_test",
)


async def _reset_schema(url: str) -> None:
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logging"] = False
    return cfg


@pytest.fixture(scope="session")
def database_url() -> str:
    """Fresh schema; migrations applied, rolled back, and re-applied to prove both directions."""
    asyncio.run(_reset_schema(TEST_DATABASE_URL))
    cfg = alembic_config(TEST_DATABASE_URL)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return TEST_DATABASE_URL


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(
        app_env="test",
        database_url=database_url,
        auth_issuer=TEST_ISSUER,
        auth_audience=TEST_AUDIENCE,
        auth_jwks_url="https://unused.invalid/jwks",  # replaced by jwks_source
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture
def jwks_source() -> StaticJwksSource:
    return StaticJwksSource()


@pytest.fixture
async def app(settings: Settings, jwks_source: StaticJwksSource) -> AsyncIterator[FastAPI]:
    application = create_app(settings, jwks_source=jwks_source)
    yield application
    await application.state.db.dispose()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def db(database_url: str) -> AsyncIterator[Database]:
    database = Database(database_url)
    yield database
    await database.dispose()


def unique_user(*roles: Role) -> Actor:
    return Actor(subject=f"dev:user-{uuid.uuid4().hex[:12]}", roles=frozenset(roles))


async def submit_via_service(db: Database, actor: Actor) -> WorkflowView:
    async with db.session() as session, session.begin():
        return await WorkflowService(session).submit(
            actor, OnboardingRequest.model_validate(valid_request())
        )


async def get_via_service(db: Database, workflow_id: uuid.UUID) -> WorkflowView:
    async with db.session() as session:
        return await WorkflowService(session).get(Actor.system("test"), workflow_id)


async def apply_via_service(
    db: Database, actor: Actor, view: WorkflowView, event: Event, **kwargs: object
) -> WorkflowView:
    async with db.session() as session, session.begin():
        return await WorkflowService(session).transition(
            actor,
            view.id,
            event,
            expected_version=view.version,
            **kwargs,  # type: ignore[arg-type]
        )
