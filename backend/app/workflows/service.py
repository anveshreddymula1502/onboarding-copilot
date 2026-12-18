"""Workflow service: the only code that changes workflow state.

Every change locks the workflow row, checks authorization, the expected version and the
state machine, then writes the new state and its audit event in the caller's transaction.
"""

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.actor import REVIEWER_ROLES, Actor, Role
from app.errors import (
    Forbidden,
    InvalidTransition,
    NotFound,
    ReasonRequired,
    TooManyOpenRequests,
    VersionConflict,
)
from app.observability import metrics
from app.orchestration import jobs
from app.orchestration.jobs import JobStage
from app.persistence import audit
from app.persistence.audit import canonical_json
from app.persistence.models import AuditEventRow, RequestRevisionRow, StepResultRow, WorkflowRow
from app.workflows.schemas import (
    AuditEventView,
    OnboardingRequest,
    StepResultView,
    WorkflowView,
    format_ticket,
)
from app.workflows.states import EVENTS, RETRY_EVENTS, Event, State, authorize, next_state

VIEW_ALL_ROLES: frozenset[Role] = REVIEWER_ROLES | {Role.OPERATOR, Role.AUDITOR, Role.ADMIN}

# Events that move a workflow into a stage the worker must run. The job is enqueued in the
# same transaction as the transition (transactional outbox). SUBMIT enqueues in submit().
_JOB_AFTER_EVENT: dict[Event, JobStage] = {
    Event.REVISE: JobStage.VALIDATION,
    Event.RETRY_VALIDATION: JobStage.VALIDATION,
    Event.VALIDATION_PASSED: JobStage.ANALYSIS,
    Event.RETRY_ANALYSIS: JobStage.ANALYSIS,
    Event.ANALYSIS_SUCCEEDED: JobStage.VERIFICATION,
    Event.RETRY_VERIFICATION: JobStage.VERIFICATION,
    Event.APPROVE_FINAL: JobStage.FINAL_CHECK,
    Event.RETRY_FINAL_CHECK: JobStage.FINAL_CHECK,
}


def _request_sha256(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode()).hexdigest()


class WorkflowService:
    def __init__(self, session: AsyncSession, *, max_open_per_requester: int = 0) -> None:
        self._session = session
        self._max_open = max_open_per_requester

    async def submit(self, actor: Actor, request: OnboardingRequest) -> WorkflowView:
        authorize(actor, Event.SUBMIT, requester_sub=actor.subject)
        if self._max_open:
            open_count = await self._session.scalar(
                select(func.count()).where(
                    WorkflowRow.requester_sub == actor.subject,
                    WorkflowRow.state.not_in([State.APPROVED, State.CANCELLED]),
                )
            )
            if (open_count or 0) >= self._max_open:
                metrics.RATE_LIMITED.labels("open_requests").inc()
                raise TooManyOpenRequests(
                    f"You have {open_count} open requests (limit {self._max_open}). "
                    "Cancel or complete some before submitting more."
                )
        now = datetime.now(UTC)
        ticket_number = await self._session.scalar(select(func.nextval("workflow_ticket_seq")))
        workflow = WorkflowRow(
            id=uuid.uuid4(),
            ticket_number=ticket_number,
            state=State.SUBMITTED,
            version=1,
            requester_sub=actor.subject,
            current_revision=1,
            failed_stage=None,
            created_at=now,
            updated_at=now,
        )
        self._session.add(workflow)
        await self._session.flush()
        payload = await self._add_revision(actor, workflow, request, now)
        await audit.append_event(
            self._session,
            workflow_id=workflow.id,
            actor=actor,
            action=Event.SUBMIT,
            from_state=None,
            to_state=State.SUBMITTED,
            revision=1,
            details={"request_sha256": _request_sha256(payload)},
        )
        metrics.TRANSITIONS.labels(Event.SUBMIT, State.SUBMITTED).inc()
        await jobs.enqueue(
            self._session, workflow_id=workflow.id, stage=JobStage.VALIDATION, expected_version=1
        )
        return self._view(workflow, request)

    async def retry(
        self, actor: Actor, workflow_id: uuid.UUID, *, expected_version: int
    ) -> WorkflowView:
        """Resume the stage that failed (operator action from ERROR)."""
        workflow = await self._load_visible(actor, workflow_id)
        failed_stage = State(workflow.failed_stage) if workflow.failed_stage else None
        event = RETRY_EVENTS.get(failed_stage) if failed_stage else None
        if event is None:
            raise InvalidTransition(
                f"Workflow in state {workflow.state} has no failed stage to retry",
                details={"state": workflow.state},
            )
        return await self.transition(actor, workflow_id, event, expected_version=expected_version)

    async def transition(
        self,
        actor: Actor,
        workflow_id: uuid.UUID,
        event: Event,
        *,
        expected_version: int,
        reason: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> WorkflowView:
        """Apply any event except SUBMIT and REVISE, which carry a request payload."""
        if event in (Event.SUBMIT, Event.REVISE):
            raise ValueError(f"Use the dedicated method for {event}")
        workflow = await self._apply(actor, workflow_id, event, expected_version, reason, details)
        return self._view(workflow, await self._current_request(workflow))

    async def revise(
        self,
        actor: Actor,
        workflow_id: uuid.UUID,
        *,
        expected_version: int,
        request: OnboardingRequest,
    ) -> WorkflowView:
        workflow = await self._apply(
            actor,
            workflow_id,
            Event.REVISE,
            expected_version,
            reason=None,
            details=None,
            new_request=request,
        )
        return self._view(workflow, request)

    async def record_denial(
        self, actor: Actor, workflow_id: uuid.UUID, event: str, message: str
    ) -> None:
        """Audit a forbidden attempt on a workflow the actor can see (state is unchanged)."""
        workflow = await self._load_visible(actor, workflow_id, for_update=True)
        await audit.append_event(
            self._session,
            workflow_id=workflow.id,
            actor=actor,
            action=f"DENIED_{event}",
            from_state=workflow.state,
            to_state=workflow.state,
            revision=workflow.current_revision,
            details={"reason": message},
        )

    async def record_step(
        self,
        actor: Actor,
        workflow_id: uuid.UUID,
        *,
        revision: int,
        step: str,
        status: str,
        output: dict[str, Any],
        versions: dict[str, Any],
        started_at: datetime,
    ) -> uuid.UUID:
        if not actor.is_system:
            raise Forbidden("Only the system records step results")
        row = StepResultRow(
            id=uuid.uuid4(),
            workflow_id=workflow_id,
            revision=revision,
            step=step,
            status=status,
            output=output,
            versions=versions,
            started_at=started_at,
            finished_at=datetime.now(UTC),
        )
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def record_discarded_result(
        self, actor: Actor, workflow_id: uuid.UUID, details: dict[str, Any]
    ) -> None:
        """Audit a step result dropped because the workflow moved on (e.g. was cancelled)."""
        workflow = await self._load_visible(actor, workflow_id, for_update=True)
        await audit.append_event(
            self._session,
            workflow_id=workflow.id,
            actor=actor,
            action="STALE_RESULT_DISCARDED",
            from_state=workflow.state,
            to_state=workflow.state,
            revision=workflow.current_revision,
            details=details,
        )

    async def step_results(self, actor: Actor, workflow_id: uuid.UUID) -> list[StepResultView]:
        await self._load_visible(actor, workflow_id)
        rows = (
            await self._session.scalars(
                select(StepResultRow)
                .where(StepResultRow.workflow_id == workflow_id)
                .order_by(StepResultRow.started_at, StepResultRow.id)
            )
        ).all()
        return [StepResultView.model_validate(r, from_attributes=True) for r in rows]

    async def get(self, actor: Actor, workflow_id: uuid.UUID) -> WorkflowView:
        workflow = await self._load_visible(actor, workflow_id)
        return self._view(workflow, await self._current_request(workflow))

    async def list_visible(self, actor: Actor, *, limit: int, offset: int) -> list[WorkflowView]:
        query = select(WorkflowRow).order_by(WorkflowRow.created_at.desc(), WorkflowRow.id)
        if not actor.roles & VIEW_ALL_ROLES:
            query = query.where(WorkflowRow.requester_sub == actor.subject)
        workflows = (await self._session.scalars(query.limit(limit).offset(offset))).all()
        if not workflows:
            return []
        revisions = {
            (r.workflow_id, r.revision): r
            for r in (
                await self._session.scalars(
                    select(RequestRevisionRow).where(
                        RequestRevisionRow.workflow_id.in_([w.id for w in workflows])
                    )
                )
            ).all()
        }
        return [
            self._view(
                w,
                OnboardingRequest.model_validate(revisions[(w.id, w.current_revision)].payload),
            )
            for w in workflows
        ]

    async def audit_events(self, actor: Actor, workflow_id: uuid.UUID) -> list[AuditEventView]:
        await self._load_visible(actor, workflow_id)
        rows = (
            await self._session.scalars(
                select(AuditEventRow)
                .where(AuditEventRow.workflow_id == workflow_id)
                .order_by(AuditEventRow.seq)
            )
        ).all()
        return [AuditEventView.model_validate(r, from_attributes=True) for r in rows]

    async def _apply(
        self,
        actor: Actor,
        workflow_id: uuid.UUID,
        event: Event,
        expected_version: int,
        reason: str | None,
        details: dict[str, Any] | None,
        new_request: OnboardingRequest | None = None,
    ) -> WorkflowRow:
        workflow = await self._load_visible(actor, workflow_id, for_update=True)
        authorize(actor, event, requester_sub=workflow.requester_sub)
        if workflow.version != expected_version:
            raise VersionConflict(
                "Workflow has changed since it was read",
                details={"expected_version": expected_version, "current_version": workflow.version},
            )
        from_state = State(workflow.state)
        failed_stage = State(workflow.failed_stage) if workflow.failed_stage else None
        target = next_state(from_state, event, failed_stage=failed_stage)
        if EVENTS[event].reason_required and not (reason and reason.strip()):
            raise ReasonRequired(f"A reason is required for {event}")

        now = datetime.now(UTC)
        audit_details: dict[str, Any] = dict(details or {})
        if reason:
            audit_details["reason"] = reason
        if new_request is not None:
            workflow.current_revision += 1
            payload = await self._add_revision(actor, workflow, new_request, now)
            audit_details["request_sha256"] = _request_sha256(payload)

        workflow.state = target
        workflow.version += 1
        workflow.updated_at = now
        if target is State.ERROR:
            workflow.failed_stage = from_state
        elif from_state is State.ERROR:
            workflow.failed_stage = None
        await self._session.flush()

        await audit.append_event(
            self._session,
            workflow_id=workflow.id,
            actor=actor,
            action=event,
            from_state=from_state,
            to_state=target,
            revision=workflow.current_revision,
            details=audit_details,
        )
        metrics.TRANSITIONS.labels(event, target).inc()
        if stage := _JOB_AFTER_EVENT.get(event):
            await jobs.enqueue(
                self._session,
                workflow_id=workflow.id,
                stage=stage,
                expected_version=workflow.version,
            )
        return workflow

    async def _load_visible(
        self, actor: Actor, workflow_id: uuid.UUID, *, for_update: bool = False
    ) -> WorkflowRow:
        query = select(WorkflowRow).where(WorkflowRow.id == workflow_id)
        if for_update:
            query = query.with_for_update()
        workflow = (await self._session.scalars(query)).one_or_none()
        # Workflows the actor may not see are reported as missing to avoid enumeration.
        if workflow is None or not self._can_view(actor, workflow):
            raise NotFound("Workflow not found")
        return workflow

    @staticmethod
    def _can_view(actor: Actor, workflow: WorkflowRow) -> bool:
        return (
            actor.is_system
            or actor.subject == workflow.requester_sub
            or bool(actor.roles & VIEW_ALL_ROLES)
        )

    async def _add_revision(
        self, actor: Actor, workflow: WorkflowRow, request: OnboardingRequest, now: datetime
    ) -> dict[str, Any]:
        payload = request.model_dump(mode="json")
        self._session.add(
            RequestRevisionRow(
                workflow_id=workflow.id,
                revision=workflow.current_revision,
                payload=payload,
                submitted_by=actor.subject,
                submitted_at=now,
            )
        )
        await self._session.flush()
        return payload

    async def _current_request(self, workflow: WorkflowRow) -> OnboardingRequest:
        revision = await self._session.get(
            RequestRevisionRow, (workflow.id, workflow.current_revision)
        )
        if revision is None:
            raise RuntimeError(f"Workflow {workflow.id} has no current revision")
        return OnboardingRequest.model_validate(revision.payload)

    @staticmethod
    def _view(workflow: WorkflowRow, request: OnboardingRequest) -> WorkflowView:
        return WorkflowView(
            id=workflow.id,
            ticket=format_ticket(workflow.ticket_number),
            state=State(workflow.state),
            version=workflow.version,
            requester_sub=workflow.requester_sub,
            current_revision=workflow.current_revision,
            failed_stage=State(workflow.failed_stage) if workflow.failed_stage else None,
            created_at=workflow.created_at,
            updated_at=workflow.updated_at,
            request=request,
        )
