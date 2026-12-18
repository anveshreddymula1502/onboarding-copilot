from collections import deque

import pytest

from app.auth.actor import REVIEWER_ROLES, Actor, Role
from app.errors import Forbidden, InvalidTransition
from app.workflows.states import (
    EVENTS,
    RETRY_EVENTS,
    TERMINAL_STATES,
    TRANSITIONS,
    Event,
    Ownership,
    State,
    authorize,
    next_state,
)

OWNER = "dev:alice"


def _user(subject: str, *roles: Role) -> Actor:
    return Actor(subject=subject, roles=frozenset(roles))


@pytest.mark.parametrize(("pair", "target"), TRANSITIONS.items())
def test_every_listed_transition_succeeds(pair: tuple[State, Event], target: State) -> None:
    state, event = pair
    failed_stage = target if state is State.ERROR else None
    assert next_state(state, event, failed_stage=failed_stage) is target


@pytest.mark.parametrize(
    ("state", "event"),
    [(s, e) for s in State for e in Event if (s, e) not in TRANSITIONS],
)
def test_every_unlisted_transition_is_rejected(state: State, event: Event) -> None:
    with pytest.raises(InvalidTransition):
        next_state(state, event, failed_stage=State.VALIDATING)


def test_terminal_states_have_no_outgoing_transitions() -> None:
    assert not [pair for pair in TRANSITIONS if pair[0] in TERMINAL_STATES]


def test_cancel_allowed_from_every_non_terminal_state() -> None:
    for state in State:
        if state not in TERMINAL_STATES:
            assert TRANSITIONS[(state, Event.CANCEL)] is State.CANCELLED


def test_every_state_reachable_and_can_reach_terminal() -> None:
    graph: dict[State, set[State]] = {s: set() for s in State}
    for (src, _), dst in TRANSITIONS.items():
        graph[src].add(dst)

    reachable, queue = {State.SUBMITTED}, deque([State.SUBMITTED])
    while queue:
        for nxt in graph[queue.popleft()] - reachable:
            reachable.add(nxt)
            queue.append(nxt)
    assert reachable == set(State)

    for state in State:
        seen, queue = {state}, deque([state])
        while queue and not seen & TERMINAL_STATES:
            for nxt in graph[queue.popleft()] - seen:
                seen.add(nxt)
                queue.append(nxt)
        assert seen & TERMINAL_STATES, f"{state} cannot reach a terminal state"


@pytest.mark.parametrize(("stage", "event"), RETRY_EVENTS.items())
def test_retry_only_resumes_the_failed_stage(stage: State, event: Event) -> None:
    assert next_state(State.ERROR, event, failed_stage=stage) is stage
    for other in set(RETRY_EVENTS) - {stage}:
        with pytest.raises(InvalidTransition):
            next_state(State.ERROR, event, failed_stage=other)


def test_every_stage_that_can_fail_has_a_retry() -> None:
    failing = {src for (src, e) in TRANSITIONS if e is Event.DEPENDENCY_FAILED}
    assert failing == set(RETRY_EVENTS)


def test_every_event_has_a_spec() -> None:
    assert set(EVENTS) == set(Event)


@pytest.mark.parametrize("event", [e for e, spec in EVENTS.items() if spec.system])
def test_system_events_reject_users_even_with_every_role(event: Event) -> None:
    with pytest.raises(Forbidden):
        authorize(_user("dev:mallory", *Role), event, requester_sub=OWNER)
    authorize(Actor.system("worker"), event, requester_sub=OWNER)


@pytest.mark.parametrize("event", [e for e, spec in EVENTS.items() if not spec.system])
def test_user_events_reject_system_actors(event: Event) -> None:
    with pytest.raises(Forbidden):
        authorize(Actor.system("worker"), event, requester_sub=OWNER)


@pytest.mark.parametrize(
    "event", [e for e, spec in EVENTS.items() if spec.ownership is Ownership.NOT_OWNER]
)
def test_separation_of_duties_blocks_requester(event: Event) -> None:
    owner = _user(OWNER, Role.REQUESTER, *REVIEWER_ROLES)
    with pytest.raises(Forbidden, match="SOD-001"):
        authorize(owner, event, requester_sub=OWNER)
    authorize(_user("dev:bob", *REVIEWER_ROLES), event, requester_sub=OWNER)


@pytest.mark.parametrize(
    "event", [e for e, spec in EVENTS.items() if spec.ownership is Ownership.OWNER_ONLY]
)
def test_owner_only_events(event: Event) -> None:
    authorize(_user(OWNER, Role.REQUESTER), event, requester_sub=OWNER)
    with pytest.raises(Forbidden):
        authorize(_user("dev:bob", Role.REQUESTER, *REVIEWER_ROLES), event, requester_sub=OWNER)


def test_role_required() -> None:
    with pytest.raises(Forbidden):
        authorize(_user("dev:bob", Role.AUDITOR), Event.SUBMIT, requester_sub="dev:bob")
    with pytest.raises(Forbidden):
        authorize(_user("dev:bob", Role.REQUESTER), Event.RETRY_ANALYSIS, requester_sub=OWNER)
    with pytest.raises(Forbidden):
        authorize(
            _user("dev:bob", Role.REVIEWER_IAM_SECURITY), Event.TRIAGE_ACCEPT, requester_sub=OWNER
        )


def test_user_subject_cannot_impersonate_system() -> None:
    with pytest.raises(ValueError, match="reserved"):
        Actor(subject="system:worker")
