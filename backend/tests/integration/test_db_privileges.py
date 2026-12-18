"""deploy/db/grants.sql: the application role can run the workflow but cannot alter records,
change the schema, or bypass the audit log, independently of the append-only triggers."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.actor import Role
from app.persistence.db import Database
from tests.integration.conftest import submit_via_service, unique_user

GRANTS = Path(__file__).resolve().parents[3] / "deploy" / "db" / "grants.sql"


@pytest.fixture
async def app_role(db: Database) -> AsyncIterator[str]:
    role = f"test_app_{uuid.uuid4().hex[:8]}"
    sql = GRANTS.read_text(encoding="utf-8").replace("__APP_ROLE__", role)
    statements = [s for s in (part.strip() for part in strip_comments(sql).split(";")) if s]
    async with db.engine.begin() as conn:
        await conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
        for statement in statements:
            await conn.execute(text(statement))
    yield role
    async with db.engine.begin() as conn:
        await conn.execute(text(f'DROP OWNED BY "{role}"'))
        await conn.execute(text(f'DROP ROLE "{role}"'))


def strip_comments(sql: str) -> str:
    return "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))


async def as_role(
    session: AsyncSession, role: str, statement: str, params: dict[str, object]
) -> None:
    await session.execute(text(f'SET LOCAL ROLE "{role}"'))
    await session.execute(text(statement), params if ":id" in statement else {})


ALLOWED = [
    "SELECT count(*) FROM audit_events WHERE workflow_id = :id",
    "UPDATE workflows SET updated_at = now() WHERE id = :id",
    "SELECT nextval('workflow_ticket_seq')",
]
DENIED = [
    "UPDATE audit_events SET action = 'APPROVE_FINAL' WHERE workflow_id = :id",
    "DELETE FROM audit_events WHERE workflow_id = :id",
    "UPDATE decisions SET decision = 'approve' WHERE workflow_id = :id",
    "UPDATE request_revisions SET payload = '{}' WHERE workflow_id = :id",
    "UPDATE step_results SET status = 'verified' WHERE workflow_id = :id",
    "DELETE FROM workflows WHERE id = :id",
    "CREATE TABLE sneaky (id int)",
    "DROP TRIGGER audit_events_no_update_delete ON audit_events",
]


@pytest.mark.parametrize("statement", ALLOWED)
async def test_app_role_can_run_the_workflow(db: Database, app_role: str, statement: str) -> None:
    view = await submit_via_service(db, unique_user(Role.REQUESTER))
    async with db.session() as session, session.begin():
        await as_role(session, app_role, statement, {"id": view.id})


@pytest.mark.parametrize("statement", DENIED)
async def test_app_role_cannot_alter_records_or_schema(
    db: Database, app_role: str, statement: str
) -> None:
    view = await submit_via_service(db, unique_user(Role.REQUESTER))
    async with db.session() as session:
        with pytest.raises(DBAPIError, match="permission denied|must be owner"):
            async with session.begin():
                await as_role(session, app_role, statement, {"id": view.id})
