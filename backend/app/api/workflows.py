import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import ActorDep, IdempotencyKey, SessionDep, run_idempotent
from app.policy.findings import Team
from app.workflows.approvals import ApprovalService, ApprovalSummary, DecisionKind
from app.workflows.schemas import AuditEventView, OnboardingRequest, StepResultView, WorkflowView
from app.workflows.service import WorkflowService
from app.workflows.states import Event

router = APIRouter(prefix="/workflows", tags=["workflows"])

_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Not authenticated"},
    403: {"description": "Not permitted"},
    404: {"description": "Workflow not found or not visible"},
    409: {"description": "Invalid transition or version conflict"},
    422: {"description": "Validation error or idempotency key reuse"},
}


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(ge=1)]
    reason: Annotated[str | None, Field(max_length=1000)] = None


class ReviseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(ge=1)]
    request: OnboardingRequest


@router.post("", status_code=201, response_model=WorkflowView, responses=_ERRORS)
async def submit_workflow(
    body: OnboardingRequest,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey,
) -> JSONResponse:
    return await run_idempotent(
        session=session,
        actor=actor,
        key=idempotency_key,
        request=request,
        body=body,
        status_code=201,
        operation=lambda: WorkflowService(
            session,
            max_open_per_requester=request.app.state.settings.max_open_requests_per_requester,
        ).submit(actor, body),
    )


@router.get("", response_model=list[WorkflowView], responses=_ERRORS)
async def list_workflows(
    actor: ActorDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[WorkflowView]:
    return await WorkflowService(session).list_visible(actor, limit=limit, offset=offset)


@router.get("/{workflow_id}", response_model=WorkflowView, responses=_ERRORS)
async def get_workflow(
    workflow_id: uuid.UUID, request: Request, actor: ActorDep, session: SessionDep
) -> WorkflowView:
    view = await WorkflowService(session).get(actor, workflow_id)
    request.state.ticket = view.ticket
    return view


@router.get("/{workflow_id}/audit-events", response_model=list[AuditEventView], responses=_ERRORS)
async def list_audit_events(
    workflow_id: uuid.UUID, actor: ActorDep, session: SessionDep
) -> list[AuditEventView]:
    return await WorkflowService(session).audit_events(actor, workflow_id)


@router.post("/{workflow_id}/cancel", response_model=WorkflowView, responses=_ERRORS)
async def cancel_workflow(
    workflow_id: uuid.UUID,
    body: CancelRequest,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey,
) -> JSONResponse:
    return await run_idempotent(
        session=session,
        actor=actor,
        key=idempotency_key,
        request=request,
        body=body,
        status_code=200,
        operation=lambda: WorkflowService(session).transition(
            actor,
            workflow_id,
            Event.CANCEL,
            expected_version=body.expected_version,
            reason=body.reason,
        ),
        on_forbidden=lambda exc: WorkflowService(session).record_denial(
            actor, workflow_id, Event.CANCEL, exc.message
        ),
    )


@router.post("/{workflow_id}/revisions", response_model=WorkflowView, responses=_ERRORS)
async def revise_workflow(
    workflow_id: uuid.UUID,
    body: ReviseRequest,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey,
) -> JSONResponse:
    return await run_idempotent(
        session=session,
        actor=actor,
        key=idempotency_key,
        request=request,
        body=body,
        status_code=200,
        operation=lambda: WorkflowService(session).revise(
            actor, workflow_id, expected_version=body.expected_version, request=body.request
        ),
        on_forbidden=lambda exc: WorkflowService(session).record_denial(
            actor, workflow_id, Event.REVISE, exc.message
        ),
    )


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(ge=1)]


@router.get("/{workflow_id}/steps", response_model=list[StepResultView], responses=_ERRORS)
async def list_step_results(
    workflow_id: uuid.UUID, actor: ActorDep, session: SessionDep
) -> list[StepResultView]:
    return await WorkflowService(session).step_results(actor, workflow_id)


@router.post("/{workflow_id}/retry", response_model=WorkflowView, responses=_ERRORS)
async def retry_workflow(
    workflow_id: uuid.UUID,
    body: RetryRequest,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey,
) -> JSONResponse:
    """Operator action: resume the stage that failed and left the workflow in ERROR."""
    return await run_idempotent(
        session=session,
        actor=actor,
        key=idempotency_key,
        request=request,
        body=body,
        status_code=200,
        operation=lambda: WorkflowService(session).retry(
            actor, workflow_id, expected_version=body.expected_version
        ),
        on_forbidden=lambda exc: WorkflowService(session).record_denial(
            actor, workflow_id, "RETRY", exc.message
        ),
    )


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(ge=1)]
    team: Team
    decision: DecisionKind
    reason: Annotated[str | None, Field(max_length=2000)] = None


class TriageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(ge=1)]
    decision: Literal["accept", "reject"]
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


@router.get("/{workflow_id}/approvals", response_model=ApprovalSummary, responses=_ERRORS)
async def get_approvals(
    workflow_id: uuid.UUID, actor: ActorDep, session: SessionDep
) -> ApprovalSummary:
    return await ApprovalService(session).summary(actor, workflow_id)


@router.post("/{workflow_id}/decisions", response_model=WorkflowView, responses=_ERRORS)
async def decide(
    workflow_id: uuid.UUID,
    body: DecisionRequest,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey,
) -> JSONResponse:
    """Approve or reject on behalf of one required team. Rejection requires a reason."""
    return await run_idempotent(
        session=session,
        actor=actor,
        key=idempotency_key,
        request=request,
        body=body,
        status_code=200,
        operation=lambda: ApprovalService(session).decide(
            actor,
            workflow_id,
            team=body.team,
            decision=body.decision,
            reason=body.reason,
            expected_version=body.expected_version,
        ),
        on_forbidden=lambda exc: WorkflowService(session).record_denial(
            actor, workflow_id, f"DECISION_{body.team}", exc.message
        ),
    )


@router.post("/{workflow_id}/triage", response_model=WorkflowView, responses=_ERRORS)
async def triage(
    workflow_id: uuid.UUID,
    body: TriageRequest,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    idempotency_key: IdempotencyKey,
) -> JSONResponse:
    """IAM engineering decides what happens to a workflow in NEEDS_REVIEW."""
    event = Event.TRIAGE_ACCEPT if body.decision == "accept" else Event.TRIAGE_REJECT
    return await run_idempotent(
        session=session,
        actor=actor,
        key=idempotency_key,
        request=request,
        body=body,
        status_code=200,
        operation=lambda: WorkflowService(session).transition(
            actor, workflow_id, event, expected_version=body.expected_version, reason=body.reason
        ),
        on_forbidden=lambda exc: WorkflowService(session).record_denial(
            actor, workflow_id, event, exc.message
        ),
    )
