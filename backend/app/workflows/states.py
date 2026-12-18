"""Workflow state machine: the single source of truth for legal transitions.

Pure module (no I/O). See docs/architecture.md §3 and §4.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from app.auth.actor import REVIEWER_ROLES, Actor, Role
from app.errors import Forbidden, InvalidTransition


class State(StrEnum):
    SUBMITTED = "SUBMITTED"
    VALIDATING = "VALIDATING"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    ANALYZING = "ANALYZING"
    VERIFYING = "VERIFYING"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    FINAL_CHECK = "FINAL_CHECK"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    ERROR = "ERROR"
    CANCELLED = "CANCELLED"


TERMINAL_STATES: frozenset[State] = frozenset({State.APPROVED, State.CANCELLED})


class Event(StrEnum):
    SUBMIT = "SUBMIT"
    START_VALIDATION = "START_VALIDATION"
    VALIDATION_PASSED = "VALIDATION_PASSED"
    VALIDATION_BLOCKED = "VALIDATION_BLOCKED"
    ANALYSIS_SUCCEEDED = "ANALYSIS_SUCCEEDED"
    ANALYSIS_NEEDS_REVIEW = "ANALYSIS_NEEDS_REVIEW"
    VERIFIED = "VERIFIED"
    VERIFICATION_FINDINGS = "VERIFICATION_FINDINGS"
    TRIAGE_ACCEPT = "TRIAGE_ACCEPT"
    TRIAGE_REJECT = "TRIAGE_REJECT"
    APPROVE_PARTIAL = "APPROVE_PARTIAL"
    APPROVE_FINAL = "APPROVE_FINAL"
    REJECT = "REJECT"
    FINAL_CHECK_PASSED = "FINAL_CHECK_PASSED"
    FINAL_CHECK_BLOCKED = "FINAL_CHECK_BLOCKED"
    DEPENDENCY_FAILED = "DEPENDENCY_FAILED"
    RETRY_VALIDATION = "RETRY_VALIDATION"
    RETRY_ANALYSIS = "RETRY_ANALYSIS"
    RETRY_VERIFICATION = "RETRY_VERIFICATION"
    RETRY_FINAL_CHECK = "RETRY_FINAL_CHECK"
    REVISE = "REVISE"
    CANCEL = "CANCEL"


class Ownership(StrEnum):
    ANY = "ANY"
    OWNER_ONLY = "OWNER_ONLY"
    NOT_OWNER = "NOT_OWNER"  # separation of duties (SOD-001)


@dataclass(frozen=True)
class EventSpec:
    roles: frozenset[Role] = field(default_factory=frozenset)
    system: bool = False
    ownership: Ownership = Ownership.ANY
    reason_required: bool = False


_REQUESTING_ROLES = frozenset({Role.REQUESTER}) | REVIEWER_ROLES
_SYSTEM = EventSpec(system=True)

# Per-team matching of approvals to required teams (SOD-002) is enforced by the
# approval service in Phase 5; here any reviewer role may attempt a decision.
EVENTS: dict[Event, EventSpec] = {
    Event.SUBMIT: EventSpec(roles=_REQUESTING_ROLES),
    Event.START_VALIDATION: _SYSTEM,
    Event.VALIDATION_PASSED: _SYSTEM,
    Event.VALIDATION_BLOCKED: _SYSTEM,
    Event.ANALYSIS_SUCCEEDED: _SYSTEM,
    Event.ANALYSIS_NEEDS_REVIEW: _SYSTEM,
    Event.VERIFIED: _SYSTEM,
    Event.VERIFICATION_FINDINGS: _SYSTEM,
    Event.TRIAGE_ACCEPT: EventSpec(
        roles=frozenset({Role.REVIEWER_IAM_ENGINEERING}),
        ownership=Ownership.NOT_OWNER,
        reason_required=True,
    ),
    Event.TRIAGE_REJECT: EventSpec(
        roles=frozenset({Role.REVIEWER_IAM_ENGINEERING}),
        ownership=Ownership.NOT_OWNER,
        reason_required=True,
    ),
    Event.APPROVE_PARTIAL: EventSpec(roles=REVIEWER_ROLES, ownership=Ownership.NOT_OWNER),
    Event.APPROVE_FINAL: EventSpec(roles=REVIEWER_ROLES, ownership=Ownership.NOT_OWNER),
    Event.REJECT: EventSpec(
        roles=REVIEWER_ROLES, ownership=Ownership.NOT_OWNER, reason_required=True
    ),
    Event.FINAL_CHECK_PASSED: _SYSTEM,
    Event.FINAL_CHECK_BLOCKED: _SYSTEM,
    Event.DEPENDENCY_FAILED: _SYSTEM,
    Event.RETRY_VALIDATION: EventSpec(roles=frozenset({Role.OPERATOR})),
    Event.RETRY_ANALYSIS: EventSpec(roles=frozenset({Role.OPERATOR})),
    Event.RETRY_VERIFICATION: EventSpec(roles=frozenset({Role.OPERATOR})),
    Event.RETRY_FINAL_CHECK: EventSpec(roles=frozenset({Role.OPERATOR})),
    Event.REVISE: EventSpec(roles=_REQUESTING_ROLES, ownership=Ownership.OWNER_ONLY),
    Event.CANCEL: EventSpec(roles=_REQUESTING_ROLES, ownership=Ownership.OWNER_ONLY),
}

# Stage that failed -> the only retry event allowed out of ERROR.
RETRY_EVENTS: dict[State, Event] = {
    State.VALIDATING: Event.RETRY_VALIDATION,
    State.ANALYZING: Event.RETRY_ANALYSIS,
    State.VERIFYING: Event.RETRY_VERIFICATION,
    State.FINAL_CHECK: Event.RETRY_FINAL_CHECK,
}

TRANSITIONS: dict[tuple[State, Event], State] = {
    (State.SUBMITTED, Event.START_VALIDATION): State.VALIDATING,
    (State.VALIDATING, Event.VALIDATION_PASSED): State.ANALYZING,
    (State.VALIDATING, Event.VALIDATION_BLOCKED): State.VALIDATION_FAILED,
    (State.VALIDATING, Event.DEPENDENCY_FAILED): State.ERROR,
    (State.ANALYZING, Event.ANALYSIS_SUCCEEDED): State.VERIFYING,
    (State.ANALYZING, Event.ANALYSIS_NEEDS_REVIEW): State.NEEDS_REVIEW,
    (State.ANALYZING, Event.DEPENDENCY_FAILED): State.ERROR,
    (State.VERIFYING, Event.VERIFIED): State.PENDING_APPROVAL,
    (State.VERIFYING, Event.VERIFICATION_FINDINGS): State.NEEDS_REVIEW,
    (State.VERIFYING, Event.DEPENDENCY_FAILED): State.ERROR,
    (State.NEEDS_REVIEW, Event.TRIAGE_ACCEPT): State.PENDING_APPROVAL,
    (State.NEEDS_REVIEW, Event.TRIAGE_REJECT): State.REJECTED,
    (State.PENDING_APPROVAL, Event.APPROVE_PARTIAL): State.PENDING_APPROVAL,
    (State.PENDING_APPROVAL, Event.APPROVE_FINAL): State.FINAL_CHECK,
    (State.PENDING_APPROVAL, Event.REJECT): State.REJECTED,
    (State.FINAL_CHECK, Event.FINAL_CHECK_PASSED): State.APPROVED,
    (State.FINAL_CHECK, Event.FINAL_CHECK_BLOCKED): State.VALIDATION_FAILED,
    (State.FINAL_CHECK, Event.DEPENDENCY_FAILED): State.ERROR,
    **{(State.ERROR, event): stage for stage, event in RETRY_EVENTS.items()},
    (State.VALIDATION_FAILED, Event.REVISE): State.SUBMITTED,
    (State.REJECTED, Event.REVISE): State.SUBMITTED,
    **{(s, Event.CANCEL): State.CANCELLED for s in State if s not in TERMINAL_STATES},
}


def next_state(state: State, event: Event, *, failed_stage: State | None = None) -> State:
    """Return the target state, or raise InvalidTransition."""
    target = TRANSITIONS.get((state, event))
    if target is None:
        raise InvalidTransition(
            f"Event {event} is not allowed in state {state}",
            details={"state": state, "event": event},
        )
    if state is State.ERROR and event is not Event.CANCEL and target is not failed_stage:
        raise InvalidTransition(
            f"Retry must resume the failed stage {failed_stage}",
            details={"state": state, "event": event, "failed_stage": failed_stage},
        )
    return target


def authorize(actor: Actor, event: Event, *, requester_sub: str) -> None:
    """Raise Forbidden unless ``actor`` may trigger ``event`` on a workflow owned by
    ``requester_sub``."""
    spec = EVENTS[event]
    if spec.system:
        if not actor.is_system:
            raise Forbidden(f"Event {event} can only be triggered by the system")
        return
    if actor.is_system:
        raise Forbidden(f"Event {event} must be performed by a person")
    if not actor.roles & spec.roles:
        raise Forbidden(f"Your roles do not permit {event}")
    if spec.ownership is Ownership.OWNER_ONLY and actor.subject != requester_sub:
        raise Forbidden(f"Only the requester may perform {event}")
    if spec.ownership is Ownership.NOT_OWNER and actor.subject == requester_sub:
        raise Forbidden(f"You cannot perform {event} on your own request (SOD-001)")
