"""Human approval decisions (docs/policy-catalogue.md, separation of duties).

Required teams come from the deterministic validation result of the current revision,
never from AI output. Rules:
- only a reviewer of the team decides for that team, once per revision;
- the requester never decides on their own request (SOD-001, via the state machine);
- one person decides for at most one team per revision (SOD-002);
- any rejection ends the revision (SOD-003); a rejection needs a reason;
- the last required approval moves the workflow to FINAL_CHECK, which re-validates
  before APPROVED;
- decisions belong to a revision, so a new revision needs fresh decisions (SOD-004).
"""

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.actor import Actor, Role
from app.errors import DecisionNotAllowed, Forbidden, InvalidTransition
from app.persistence.models import DecisionRow, StepResultRow
from app.policy.findings import ApprovalRequirement, Team
from app.workflows.schemas import WorkflowView
from app.workflows.service import WorkflowService
from app.workflows.states import Event, State

TEAM_ROLES: dict[Team, Role] = {
    Team.IAM_ENGINEERING: Role.REVIEWER_IAM_ENGINEERING,
    Team.IAM_SECURITY: Role.REVIEWER_IAM_SECURITY,
    Team.CUSTOMER_IDENTITY: Role.REVIEWER_CUSTOMER_IDENTITY,
}


class DecisionKind(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class DecisionView(BaseModel):
    team: Team
    decision: DecisionKind
    reason: str | None
    actor_sub: str
    decided_at: datetime


class ApprovalSummary(BaseModel):
    revision: int
    state: State
    required: list[ApprovalRequirement]
    decisions: list[DecisionView]
    pending_teams: list[Team]
    teams_you_can_decide: list[Team]


class ApprovalService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._workflows = WorkflowService(session)

    async def summary(self, actor: Actor, workflow_id: uuid.UUID) -> ApprovalSummary:
        view = await self._workflows.get(actor, workflow_id)
        return await self._summary(actor, view)

    async def decide(
        self,
        actor: Actor,
        workflow_id: uuid.UUID,
        *,
        team: Team,
        decision: DecisionKind,
        reason: str | None,
        expected_version: int,
    ) -> WorkflowView:
        view = await self._workflows.get(actor, workflow_id)
        if view.state is not State.PENDING_APPROVAL:
            raise InvalidTransition(
                f"Decisions are only accepted in PENDING_APPROVAL (state is {view.state})",
                details={"state": view.state},
            )
        if TEAM_ROLES[team] not in actor.roles:
            raise Forbidden(f"You are not a reviewer for {team}")
        summary = await self._summary(actor, view)
        if team not in {r.team for r in summary.required}:
            raise DecisionNotAllowed(f"{team} is not a required approver for this request")
        if team not in summary.pending_teams:
            raise DecisionNotAllowed(f"{team} has already decided on this revision")
        if any(d.actor_sub == actor.subject for d in summary.decisions):
            raise Forbidden("You have already decided for another team on this revision (SOD-002)")

        if decision is DecisionKind.REJECT:
            event = Event.REJECT
        elif summary.pending_teams == [team]:
            event = Event.APPROVE_FINAL
        else:
            event = Event.APPROVE_PARTIAL
        # The transition locks the workflow and checks expected_version, so concurrent
        # decisions on the same version cannot both succeed.
        updated = await self._workflows.transition(
            actor,
            workflow_id,
            event,
            expected_version=expected_version,
            reason=reason,
            details={"team": team, "decision": decision},
        )
        self._session.add(
            DecisionRow(
                id=uuid.uuid4(),
                workflow_id=workflow_id,
                revision=view.current_revision,
                team=team,
                decision=decision,
                reason=reason,
                actor_sub=actor.subject,
                decided_at=datetime.now(UTC),
            )
        )
        await self._session.flush()
        return updated

    async def _summary(self, actor: Actor, view: WorkflowView) -> ApprovalSummary:
        required = await self._required(view)
        rows = (
            await self._session.scalars(
                select(DecisionRow)
                .where(
                    DecisionRow.workflow_id == view.id,
                    DecisionRow.revision == view.current_revision,
                )
                .order_by(DecisionRow.decided_at)
            )
        ).all()
        decisions = [
            DecisionView(
                team=Team(r.team),
                decision=DecisionKind(r.decision),
                reason=r.reason,
                actor_sub=r.actor_sub,
                decided_at=r.decided_at,
            )
            for r in rows
        ]
        decided = {d.team for d in decisions}
        pending = [r.team for r in required if r.team not in decided]
        can_decide = []
        if (
            view.state is State.PENDING_APPROVAL
            and actor.subject != view.requester_sub
            and not any(d.actor_sub == actor.subject for d in decisions)
        ):
            can_decide = [t for t in pending if TEAM_ROLES[t] in actor.roles]
        return ApprovalSummary(
            revision=view.current_revision,
            state=view.state,
            required=required,
            decisions=decisions,
            pending_teams=pending,
            teams_you_can_decide=can_decide,
        )

    async def _required(self, view: WorkflowView) -> list[ApprovalRequirement]:
        """Required approvers from the latest passed validation of the current revision."""
        output = await self._session.scalar(
            select(StepResultRow.output)
            .where(
                StepResultRow.workflow_id == view.id,
                StepResultRow.revision == view.current_revision,
                StepResultRow.step == "validation",
                StepResultRow.status == "passed",
            )
            .order_by(StepResultRow.finished_at.desc())
            .limit(1)
        )
        if output is None:
            return []
        return [ApprovalRequirement.model_validate(r) for r in output["required_approvals"]]
