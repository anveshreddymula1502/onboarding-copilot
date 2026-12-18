import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.auth.actor import Role
from app.config import Settings
from app.main import create_app
from app.persistence import audit
from app.persistence.db import Database
from app.workflows.service import WorkflowService
from app.workflows.states import State
from tests.integration.conftest import submit_via_service, unique_user


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'APPROVE_FINAL' WHERE workflow_id = :id",
        "DELETE FROM audit_events WHERE workflow_id = :id",
        "TRUNCATE audit_events",
        "UPDATE request_revisions SET payload = '{}' WHERE workflow_id = :id",
        "DELETE FROM request_revisions WHERE workflow_id = :id",
    ],
)
async def test_immutable_tables_reject_modification(db: Database, statement: str) -> None:
    view = await submit_via_service(db, unique_user(Role.REQUESTER))
    async with db.session() as session:
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(text(statement), {"id": view.id})


async def test_hash_chain_detects_tampering(db: Database) -> None:
    view = await submit_via_service(db, unique_user(Role.REQUESTER))
    async with db.session() as session, session.begin():
        # Bypass the append-only trigger as a superuser would, to simulate tampering.
        await session.execute(text("SET LOCAL session_replication_role = replica"))
        await session.execute(
            text("UPDATE audit_events SET actor_sub = 'dev:mallory' WHERE workflow_id = :id"),
            {"id": view.id},
        )
    async with db.session() as session:
        result = await audit.verify_chain(session, view.id)
    assert not result.ok and result.first_bad_seq == 1


async def test_state_survives_application_restart(settings: Settings) -> None:
    requester = unique_user(Role.REQUESTER)

    first = create_app(settings)
    view = await submit_via_service(first.state.db, requester)
    await first.state.db.dispose()

    second = create_app(settings)
    try:
        async with second.state.db.session() as session:
            reloaded = await WorkflowService(session).get(requester, view.id)
            chain = await audit.verify_chain(session, view.id)
    finally:
        await second.state.db.dispose()
    assert reloaded == view
    assert reloaded.state is State.SUBMITTED
    assert chain.ok
