"""Phase 3 end to end: submit -> worker validation -> ANALYZING / VALIDATION_FAILED / ERROR,
with retries, stale results, crash recovery, and concurrent workers."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.auth.actor import Actor, Role
from app.errors import Forbidden
from app.iam.mock import Fault, MockIAMAdapter
from app.iam.validation_service import IAMValidationService, ValidationResult
from app.orchestration.worker import Worker
from app.persistence import audit
from app.persistence.db import Database
from app.policy.config import DEFAULT_POLICY
from app.workflows.schemas import OnboardingRequest
from app.workflows.service import WorkflowService
from tests.factories import new_key, user_headers, valid_request

WORKFLOWS = "/api/v1/workflows"


@pytest.fixture(autouse=True)
async def quiet_queue(db: Database) -> AsyncIterator[None]:
    """Other tests leave unprocessed jobs behind; park them so workers here only see ours."""
    async with db.session() as session, session.begin():
        await session.execute(
            text("UPDATE jobs SET status = 'done' WHERE status IN ('pending', 'running')")
        )
    yield


def _validation(adapter: MockIAMAdapter | None = None) -> IAMValidationService:
    return IAMValidationService(
        adapter or MockIAMAdapter(),
        DEFAULT_POLICY,
        timeout_seconds=0.1,
        max_retries=1,
        backoff_seconds=0,
    )


def _worker(db: Database, validation: IAMValidationService | None = None) -> Worker:
    return Worker(db, validation or _validation(), lease_seconds=60, retry_backoff_seconds=0)


async def _drain(worker: Worker, limit: int = 20) -> int:
    for processed in range(limit):
        if not await worker.run_once():
            return processed
    raise AssertionError("queue did not drain")


def _person(role: Role = Role.REQUESTER) -> tuple[str, dict[str, str]]:
    subject = f"{role.value.replace(':', '-')}-{uuid.uuid4().hex[:8]}"
    return subject, user_headers(subject, role)


async def _submit(client: httpx.AsyncClient, headers: dict[str, str], **overrides: Any) -> str:
    response = await client.post(
        WORKFLOWS,
        json=valid_request(**overrides),
        headers={**headers, "Idempotency-Key": new_key()},
    )
    assert response.status_code == 201, response.text
    workflow_id: str = response.json()["id"]
    return workflow_id


async def _get(
    client: httpx.AsyncClient, headers: dict[str, str], workflow_id: str, part: str = ""
) -> Any:
    response = await client.get(f"{WORKFLOWS}/{workflow_id}{part}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def test_valid_request_reaches_analyzing(client: httpx.AsyncClient, db: Database) -> None:
    _, alice = _person()
    workflow_id = await _submit(client, alice)
    assert await _drain(_worker(db)) == 1

    workflow = await _get(client, alice, workflow_id)
    assert (workflow["state"], workflow["version"]) == ("ANALYZING", 3)

    [step] = await _get(client, alice, workflow_id, "/steps")
    assert (step["step"], step["status"], step["revision"]) == ("validation", "passed", 1)
    assert step["output"]["required_approvals"] == [
        {"team": "iam-engineering", "source_rules": ["APR-001"]}
    ]
    assert step["versions"] == {"policy": "policy-v0.1", "iam_adapter": "mock"}

    events = await _get(client, alice, workflow_id, "/audit-events")
    assert [e["action"] for e in events] == ["SUBMIT", "START_VALIDATION", "VALIDATION_PASSED"]
    assert events[2]["actor_sub"] == "system:worker"
    assert events[2]["details"]["step_result_id"] == step["id"]
    async with db.session() as session:
        assert (await audit.verify_chain(session, uuid.UUID(workflow_id))).ok


async def test_blocked_request_then_revised(client: httpx.AsyncClient, db: Database) -> None:
    _, alice = _person()
    workflow_id = await _submit(client, alice, redirect_uris=["https://*.example.com/cb"])
    worker = _worker(db)
    await _drain(worker)

    workflow = await _get(client, alice, workflow_id)
    assert workflow["state"] == "VALIDATION_FAILED"
    [step] = await _get(client, alice, workflow_id, "/steps")
    assert step["status"] == "blocked"
    assert step["output"]["blocking_rule_ids"] == ["URI-001"]
    assert step["output"]["findings"][0]["field"] == "redirect_uris"

    revised = await client.post(
        f"{WORKFLOWS}/{workflow_id}/revisions",
        json={"expected_version": workflow["version"], "request": valid_request()},
        headers={**alice, "Idempotency-Key": new_key()},
    )
    assert revised.json()["state"] == "SUBMITTED"
    await _drain(worker)

    workflow = await _get(client, alice, workflow_id)
    assert (workflow["state"], workflow["current_revision"]) == ("ANALYZING", 2)
    steps = await _get(client, alice, workflow_id, "/steps")
    assert [(s["revision"], s["status"]) for s in steps] == [(1, "blocked"), (2, "passed")]


async def test_iam_outage_goes_to_error_and_operator_retry_recovers(
    client: httpx.AsyncClient, db: Database
) -> None:
    _, alice = _person()
    operator_sub, operator = _person(Role.OPERATOR)
    workflow_id = await _submit(client, alice)
    await _drain(_worker(db, _validation(MockIAMAdapter({"get_realm": Fault.UNAVAILABLE}))))

    workflow = await _get(client, alice, workflow_id)
    assert (workflow["state"], workflow["failed_stage"]) == ("ERROR", "VALIDATING")
    [step] = await _get(client, alice, workflow_id, "/steps")
    assert step["status"] == "incomplete"
    assert step["output"]["incomplete_checks"][0]["error_kind"] == "unavailable"

    denied = await client.post(
        f"{WORKFLOWS}/{workflow_id}/retry",
        json={"expected_version": workflow["version"]},
        headers={**alice, "Idempotency-Key": new_key()},
    )
    assert denied.status_code == 403

    retried = await client.post(
        f"{WORKFLOWS}/{workflow_id}/retry",
        json={"expected_version": workflow["version"]},
        headers={**operator, "Idempotency-Key": new_key()},
    )
    assert retried.status_code == 200
    assert (retried.json()["state"], retried.json()["failed_stage"]) == ("VALIDATING", None)

    await _drain(_worker(db))  # IAM healthy again
    assert (await _get(client, alice, workflow_id))["state"] == "ANALYZING"
    actions = [e["action"] for e in await _get(client, alice, workflow_id, "/audit-events")]
    assert actions == [
        "SUBMIT",
        "START_VALIDATION",
        "DEPENDENCY_FAILED",
        "DENIED_RETRY",
        "RETRY_VALIDATION",
        "VALIDATION_PASSED",
    ]


async def test_retry_outside_error_is_rejected(client: httpx.AsyncClient) -> None:
    _, alice = _person()
    _, operator = _person(Role.OPERATOR)
    workflow_id = await _submit(client, alice)
    response = await client.post(
        f"{WORKFLOWS}/{workflow_id}/retry",
        json={"expected_version": 1},
        headers={**operator, "Idempotency-Key": new_key()},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_transition"


class _HookedAdapter(MockIAMAdapter):
    """Runs ``hook`` while validation is in flight, to simulate concurrent changes."""

    def __init__(self, hook: Callable[[], Awaitable[None]]) -> None:
        super().__init__()
        self._hook = hook

    async def get_realm(self, realm: str) -> Any:
        await self._hook()
        return await super().get_realm(realm)


async def test_result_discarded_when_cancelled_during_validation(
    client: httpx.AsyncClient, db: Database
) -> None:
    _, alice = _person()
    workflow_id = await _submit(client, alice)

    async def cancel() -> None:
        current = await _get(client, alice, workflow_id)
        await client.post(
            f"{WORKFLOWS}/{workflow_id}/cancel",
            json={"expected_version": current["version"]},
            headers={**alice, "Idempotency-Key": new_key()},
        )

    await _drain(_worker(db, _validation(_HookedAdapter(cancel))))

    assert (await _get(client, alice, workflow_id))["state"] == "CANCELLED"
    assert await _get(client, alice, workflow_id, "/steps") == []  # result was not recorded
    events = await _get(client, alice, workflow_id, "/audit-events")
    assert [e["action"] for e in events] == [
        "SUBMIT",
        "START_VALIDATION",
        "CANCEL",
        "STALE_RESULT_DISCARDED",
    ]
    assert events[-1]["details"]["status"] == "passed"


class _CrashingValidation(IAMValidationService):
    async def validate(self, req: OnboardingRequest) -> ValidationResult:
        raise RuntimeError("worker crashed mid-validation")


async def test_crash_mid_validation_is_retried_from_validating(
    client: httpx.AsyncClient, db: Database
) -> None:
    _, alice = _person()
    workflow_id = await _submit(client, alice)
    crashing = _CrashingValidation(
        MockIAMAdapter(), DEFAULT_POLICY, timeout_seconds=1, max_retries=0
    )

    assert await _worker(db, crashing).run_once()
    assert (await _get(client, alice, workflow_id))["state"] == "VALIDATING"

    await _drain(_worker(db))
    assert (await _get(client, alice, workflow_id))["state"] == "ANALYZING"


async def test_exhausted_job_attempts_fail_closed(client: httpx.AsyncClient, db: Database) -> None:
    _, alice = _person()
    workflow_id = await _submit(client, alice)
    crashing = _CrashingValidation(
        MockIAMAdapter(), DEFAULT_POLICY, timeout_seconds=1, max_retries=0
    )

    await _drain(_worker(db, crashing))

    workflow = await _get(client, alice, workflow_id)
    assert (workflow["state"], workflow["failed_stage"]) == ("ERROR", "VALIDATING")
    events = await _get(client, alice, workflow_id, "/audit-events")
    assert events[-1]["details"]["error_kind"] == "internal_error"


async def test_concurrent_workers_process_a_job_once(
    client: httpx.AsyncClient, db: Database
) -> None:
    _, alice = _person()
    workflow_id = await _submit(client, alice)
    results = await asyncio.gather(_worker(db).run_once(), _worker(db).run_once())

    assert sorted(results) == [False, True]
    actions = [e["action"] for e in await _get(client, alice, workflow_id, "/audit-events")]
    assert actions.count("VALIDATION_PASSED") == 1


async def test_system_only_step_recording(db: Database) -> None:
    async with db.session() as session:
        with pytest.raises(Forbidden, match="Only the system"):
            await WorkflowService(session).record_step(
                Actor(subject="mallory", roles=frozenset(Role)),
                uuid.uuid4(),
                revision=1,
                step="validation",
                status="passed",
                output={},
                versions={},
                started_at=datetime.now(UTC),
            )


async def test_steps_hidden_from_other_requesters(client: httpx.AsyncClient) -> None:
    _, alice = _person()
    _, bob = _person()
    workflow_id = await _submit(client, alice)
    response = await client.get(f"{WORKFLOWS}/{workflow_id}/steps", headers=bob)
    assert response.status_code == 404
