"""Service-level lifecycle tests, driving system events directly (no pipeline exists yet)."""

import pytest
from sqlalchemy import func, select

from app.auth.actor import Actor, Role
from app.errors import Forbidden, InvalidTransition, NotFound, ReasonRequired, VersionConflict
from app.persistence import audit
from app.persistence.db import Database
from app.persistence.models import AuditEventRow, RequestRevisionRow
from app.workflows.schemas import OnboardingRequest
from app.workflows.service import WorkflowService
from app.workflows.states import Event, State
from tests.factories import valid_request
from tests.integration.conftest import apply_via_service, submit_via_service, unique_user

SYSTEM = Actor.system("test-worker")


async def _audit_count(db: Database, workflow_id: object) -> int:
    async with db.session() as session:
        return (
            await session.scalar(
                select(func.count()).where(AuditEventRow.workflow_id == workflow_id)
            )
            or 0
        )


async def test_happy_path_to_approved_with_valid_audit_chain(db: Database) -> None:
    requester = unique_user(Role.REQUESTER)
    engineer = unique_user(Role.REVIEWER_IAM_ENGINEERING)
    security = unique_user(Role.REVIEWER_IAM_SECURITY)
    view = await submit_via_service(db, requester)

    steps = [
        (SYSTEM, Event.START_VALIDATION, State.VALIDATING),
        (SYSTEM, Event.VALIDATION_PASSED, State.ANALYZING),
        (SYSTEM, Event.ANALYSIS_SUCCEEDED, State.VERIFYING),
        (SYSTEM, Event.VERIFIED, State.PENDING_APPROVAL),
        (engineer, Event.APPROVE_PARTIAL, State.PENDING_APPROVAL),
        (security, Event.APPROVE_FINAL, State.FINAL_CHECK),
        (SYSTEM, Event.FINAL_CHECK_PASSED, State.APPROVED),
    ]
    for actor, event, expected in steps:
        view = await apply_via_service(db, actor, view, event)
        assert view.state is expected
    assert view.version == len(steps) + 1

    async with db.session() as session:
        result = await audit.verify_chain(session, view.id)
        actions = (
            await session.scalars(
                select(AuditEventRow.action)
                .where(AuditEventRow.workflow_id == view.id)
                .order_by(AuditEventRow.seq)
            )
        ).all()
    assert result.ok and result.event_count == len(steps) + 1
    assert actions == [Event.SUBMIT, *(event for _, event, _ in steps)]


async def test_error_records_failed_stage_and_retry_resumes_it(db: Database) -> None:
    operator = unique_user(Role.OPERATOR)
    requester = unique_user(Role.REQUESTER)
    view = await submit_via_service(db, requester)
    view = await apply_via_service(db, SYSTEM, view, Event.START_VALIDATION)
    view = await apply_via_service(db, SYSTEM, view, Event.DEPENDENCY_FAILED)
    assert (view.state, view.failed_stage) == (State.ERROR, State.VALIDATING)

    with pytest.raises(InvalidTransition):
        await apply_via_service(db, operator, view, Event.RETRY_ANALYSIS)
    with pytest.raises(Forbidden):
        await apply_via_service(db, requester, view, Event.RETRY_VALIDATION)
    with pytest.raises(NotFound):
        await apply_via_service(db, unique_user(Role.REQUESTER), view, Event.RETRY_VALIDATION)

    view = await apply_via_service(db, operator, view, Event.RETRY_VALIDATION)
    assert (view.state, view.failed_stage) == (State.VALIDATING, None)


async def test_triage_requires_reason_and_respects_separation_of_duties(db: Database) -> None:
    requester = unique_user(Role.REQUESTER, Role.REVIEWER_IAM_ENGINEERING)
    engineer = unique_user(Role.REVIEWER_IAM_ENGINEERING)
    view = await submit_via_service(db, requester)
    for event in (Event.START_VALIDATION, Event.VALIDATION_PASSED, Event.ANALYSIS_NEEDS_REVIEW):
        view = await apply_via_service(db, SYSTEM, view, event)
    assert view.state is State.NEEDS_REVIEW

    with pytest.raises(Forbidden, match="SOD-001"):
        await apply_via_service(db, requester, view, Event.TRIAGE_ACCEPT, reason="looks fine")
    with pytest.raises(ReasonRequired):
        await apply_via_service(db, engineer, view, Event.TRIAGE_ACCEPT, reason="   ")

    view = await apply_via_service(
        db, engineer, view, Event.TRIAGE_ACCEPT, reason="Manual plan reviewed"
    )
    assert view.state is State.PENDING_APPROVAL


async def test_users_cannot_trigger_system_events(db: Database) -> None:
    requester = unique_user(Role.REQUESTER, *Role)
    view = await submit_via_service(db, requester)
    with pytest.raises(Forbidden):
        await apply_via_service(db, requester, view, Event.START_VALIDATION)


async def test_stale_worker_result_rejected_after_cancel(db: Database) -> None:
    requester = unique_user(Role.REQUESTER)
    view = await submit_via_service(db, requester)
    validating = await apply_via_service(db, SYSTEM, view, Event.START_VALIDATION)
    await apply_via_service(db, requester, validating, Event.CANCEL)

    with pytest.raises(VersionConflict):
        await apply_via_service(db, SYSTEM, validating, Event.VALIDATION_PASSED)


async def test_failed_transition_changes_nothing(db: Database) -> None:
    view = await submit_via_service(db, unique_user(Role.REQUESTER))
    with pytest.raises(InvalidTransition):
        await apply_via_service(db, SYSTEM, view, Event.VERIFIED)

    async with db.session() as session:
        current = await WorkflowService(session).get(SYSTEM, view.id)
    assert (current.state, current.version) == (State.SUBMITTED, 1)
    assert await _audit_count(db, view.id) == 1


async def test_revise_creates_new_immutable_revision(db: Database) -> None:
    requester = unique_user(Role.REQUESTER)
    view = await submit_via_service(db, requester)
    view = await apply_via_service(db, SYSTEM, view, Event.START_VALIDATION)
    view = await apply_via_service(db, SYSTEM, view, Event.VALIDATION_BLOCKED)

    async with db.session() as session, session.begin():
        view = await WorkflowService(session).revise(
            requester,
            view.id,
            expected_version=view.version,
            request=OnboardingRequest.model_validate(valid_request(client_id="payroll-v2")),
        )
    assert (view.state, view.current_revision) == (State.SUBMITTED, 2)

    async with db.session() as session:
        revisions = (
            await session.scalars(
                select(RequestRevisionRow)
                .where(RequestRevisionRow.workflow_id == view.id)
                .order_by(RequestRevisionRow.revision)
            )
        ).all()
        last_event = (
            await session.scalars(
                select(AuditEventRow)
                .where(AuditEventRow.workflow_id == view.id)
                .order_by(AuditEventRow.seq.desc())
                .limit(1)
            )
        ).one()
    assert [r.payload["client_id"] for r in revisions] == ["payroll-portal", "payroll-v2"]
    assert (last_event.action, last_event.revision) == (Event.REVISE, 2)
