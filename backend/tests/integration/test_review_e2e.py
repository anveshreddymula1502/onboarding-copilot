"""Phase 5 end to end through the HTTP API: submit -> pipeline -> human review -> final
check -> APPROVED, plus rejection, abstention, separation of duties, and failures."""

import uuid
from typing import Any

import httpx
import pytest

from app.auth.actor import Role
from app.iam.mock import Fault, MockIAMAdapter
from app.persistence import audit
from app.persistence.db import Database
from tests.factories import new_key, user_headers, valid_request
from tests.integration.pipeline_helpers import (  # noqa: F401 - quiet_queue is a fixture
    WORKFLOWS,
    _drain,
    _get,
    _person,
    _submit,
    _validation,
    _worker,
    quiet_queue,
)

pytestmark = pytest.mark.usefixtures("quiet_queue")

ENG, SEC, CUST = "iam-engineering", "iam-security", "customer-identity"
PROD = {"environment": "prod", "authentication_tree": "WorkforceMFA"}  # needs ENG + SEC


def _reviewer(*roles: Role) -> tuple[str, dict[str, str]]:
    subject = f"reviewer-{uuid.uuid4().hex[:8]}"
    return subject, user_headers(subject, *roles)


async def _decide(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    workflow_id: str,
    team: str,
    decision: str = "approve",
    reason: str | None = None,
    version: int | None = None,
) -> httpx.Response:
    if version is None:
        version = (await _get(client, headers, workflow_id))["version"]
    return await client.post(
        f"{WORKFLOWS}/{workflow_id}/decisions",
        json={"expected_version": version, "team": team, "decision": decision, "reason": reason},
        headers={**headers, "Idempotency-Key": new_key()},
    )


async def _pending(
    client: httpx.AsyncClient, db: Database, headers: dict[str, str], **overrides: Any
) -> str:
    workflow_id = await _submit(client, headers, **overrides)
    await _drain(_worker(db))
    assert (await _get(client, headers, workflow_id))["state"] == "PENDING_APPROVAL"
    return workflow_id


async def test_happy_path_to_approved(client: httpx.AsyncClient, db: Database) -> None:
    _, alice = _person()
    eng_sub, eng = _reviewer(Role.REVIEWER_IAM_ENGINEERING)
    sec_sub, sec = _reviewer(Role.REVIEWER_IAM_SECURITY)
    workflow_id = await _pending(client, db, alice, **PROD)

    summary = await _get(client, eng, workflow_id, "/approvals")
    assert [r["team"] for r in summary["required"]] == [ENG, SEC]
    assert summary["pending_teams"] == [ENG, SEC]
    assert summary["teams_you_can_decide"] == [ENG]
    assert (await _get(client, alice, workflow_id, "/approvals"))["teams_you_can_decide"] == []

    first = await _decide(client, eng, workflow_id, ENG)
    assert first.status_code == 200 and first.json()["state"] == "PENDING_APPROVAL"
    second = await _decide(client, sec, workflow_id, SEC, reason="Prod MFA tree confirmed")
    assert second.status_code == 200 and second.json()["state"] == "FINAL_CHECK"

    await _drain(_worker(db))
    assert (await _get(client, alice, workflow_id))["state"] == "APPROVED"

    summary = await _get(client, alice, workflow_id, "/approvals")
    assert [(d["team"], d["actor_sub"]) for d in summary["decisions"]] == [
        (ENG, eng_sub),
        (SEC, sec_sub),
    ]
    assert summary["pending_teams"] == []

    events = await _get(client, alice, workflow_id, "/audit-events")
    tail = [(e["action"], e["actor_sub"]) for e in events[-3:]]
    assert tail == [
        ("APPROVE_PARTIAL", eng_sub),
        ("APPROVE_FINAL", sec_sub),
        ("FINAL_CHECK_PASSED", "system:worker"),
    ]
    assert events[-2]["details"]["team"] == SEC
    async with db.session() as session:
        assert (await audit.verify_chain(session, uuid.UUID(workflow_id))).ok


async def test_rejection_needs_reason_and_revision_restarts_review(
    client: httpx.AsyncClient, db: Database
) -> None:
    _, alice = _person()
    _, eng = _reviewer(Role.REVIEWER_IAM_ENGINEERING)
    workflow_id = await _pending(client, db, alice)

    no_reason = await _decide(client, eng, workflow_id, ENG, decision="reject")
    assert no_reason.status_code == 422
    assert no_reason.json()["error"]["code"] == "reason_required"

    rejected = await _decide(
        client, eng, workflow_id, ENG, decision="reject", reason="Use the vault, not email"
    )
    assert rejected.json()["state"] == "REJECTED"

    revised = await client.post(
        f"{WORKFLOWS}/{workflow_id}/revisions",
        json={"expected_version": rejected.json()["version"], "request": valid_request()},
        headers={**alice, "Idempotency-Key": new_key()},
    )
    assert revised.json()["current_revision"] == 2
    await _drain(_worker(db))

    summary = await _get(client, eng, workflow_id, "/approvals")
    assert (summary["revision"], summary["decisions"]) == (2, [])  # SOD-004
    assert summary["teams_you_can_decide"] == [ENG]
    approved = await _decide(client, eng, workflow_id, ENG)
    assert approved.json()["state"] == "FINAL_CHECK"


async def test_separation_of_duties_and_decision_rules(
    client: httpx.AsyncClient, db: Database
) -> None:
    alice_sub = f"alice-{uuid.uuid4().hex[:8]}"
    alice = user_headers(alice_sub, Role.REQUESTER, Role.REVIEWER_IAM_ENGINEERING)
    _, both = _reviewer(Role.REVIEWER_IAM_ENGINEERING, Role.REVIEWER_IAM_SECURITY)
    _, sec_only = _reviewer(Role.REVIEWER_IAM_SECURITY)
    _, cust = _reviewer(Role.REVIEWER_CUSTOMER_IDENTITY)
    workflow_id = await _pending(client, db, alice, **PROD)

    own = await _decide(client, alice, workflow_id, ENG)
    assert own.status_code == 403 and "SOD-001" in own.json()["error"]["message"]

    wrong_team = await _decide(client, sec_only, workflow_id, ENG)
    assert wrong_team.status_code == 403

    not_required = await _decide(client, cust, workflow_id, CUST)
    assert not_required.status_code == 409
    assert not_required.json()["error"]["code"] == "decision_not_allowed"

    stale = await _decide(client, both, workflow_id, ENG, version=1)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "version_conflict"

    assert (await _decide(client, both, workflow_id, ENG)).status_code == 200
    twice = await _decide(client, both, workflow_id, SEC)
    assert twice.status_code == 403 and "SOD-002" in twice.json()["error"]["message"]

    again = await _decide(client, sec_only, workflow_id, ENG)
    assert again.status_code == 403  # not a reviewer for ENG
    _, eng2 = _reviewer(Role.REVIEWER_IAM_ENGINEERING)
    duplicate = await _decide(client, eng2, workflow_id, ENG)
    assert (
        duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "decision_not_allowed"
    )

    actions = [e["action"] for e in await _get(client, alice, workflow_id, "/audit-events")]
    assert "DENIED_DECISION_iam-engineering" in actions
    assert "DENIED_DECISION_iam-security" in actions


async def test_decisions_only_in_pending_approval(client: httpx.AsyncClient) -> None:
    _, alice = _person()
    _, eng = _reviewer(Role.REVIEWER_IAM_ENGINEERING)
    workflow_id = await _submit(client, alice)  # still SUBMITTED: worker not run
    response = await _decide(client, eng, workflow_id, ENG)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_transition"


async def test_abstention_is_triaged_then_approved(client: httpx.AsyncClient, db: Database) -> None:
    _, alice = _person()
    _, eng = _reviewer(Role.REVIEWER_IAM_ENGINEERING)
    _, sec = _reviewer(Role.REVIEWER_IAM_SECURITY)
    workflow_id = await _submit(
        client,
        alice,
        **PROD,
        data_classification="confidential",
        token_endpoint_auth_method="private_key_jwt",
    )
    await _drain(_worker(db))
    workflow = await _get(client, alice, workflow_id)
    assert workflow["state"] == "NEEDS_REVIEW"

    async def triage(headers: dict[str, str], body: dict[str, Any]) -> httpx.Response:
        return await client.post(
            f"{WORKFLOWS}/{workflow_id}/triage",
            json={"expected_version": workflow["version"], **body},
            headers={**headers, "Idempotency-Key": new_key()},
        )

    assert (await triage(sec, {"decision": "accept", "reason": "ok"})).status_code == 403
    assert (await triage(eng, {"decision": "accept", "reason": ""})).status_code == 422
    accepted = await triage(eng, {"decision": "accept", "reason": "Key standard checked by hand"})
    assert accepted.json()["state"] == "PENDING_APPROVAL"

    await _decide(client, eng, workflow_id, ENG)
    await _decide(client, sec, workflow_id, SEC)
    await _drain(_worker(db))
    assert (await _get(client, alice, workflow_id))["state"] == "APPROVED"


async def test_triage_reject(client: httpx.AsyncClient, db: Database) -> None:
    _, alice = _person()
    _, eng = _reviewer(Role.REVIEWER_IAM_ENGINEERING)
    workflow_id = await _submit(client, alice, token_endpoint_auth_method="private_key_jwt")
    await _drain(_worker(db))
    workflow = await _get(client, alice, workflow_id)
    response = await client.post(
        f"{WORKFLOWS}/{workflow_id}/triage",
        json={"expected_version": workflow["version"], "decision": "reject", "reason": "No"},
        headers={**eng, "Idempotency-Key": new_key()},
    )
    assert response.json()["state"] == "REJECTED"


async def test_final_check_outage_then_retry(client: httpx.AsyncClient, db: Database) -> None:
    _, alice = _person()
    _, eng = _reviewer(Role.REVIEWER_IAM_ENGINEERING)
    _, operator = _person(Role.OPERATOR)
    workflow_id = await _pending(client, db, alice)
    await _decide(client, eng, workflow_id, ENG)

    outage = _validation(MockIAMAdapter({"client_exists": Fault.UNAVAILABLE}))
    await _drain(_worker(db, validation=outage))
    workflow = await _get(client, alice, workflow_id)
    assert (workflow["state"], workflow["failed_stage"]) == ("ERROR", "FINAL_CHECK")

    retried = await client.post(
        f"{WORKFLOWS}/{workflow_id}/retry",
        json={"expected_version": workflow["version"]},
        headers={**operator, "Idempotency-Key": new_key()},
    )
    assert retried.json()["state"] == "FINAL_CHECK"
    await _drain(_worker(db))
    assert (await _get(client, alice, workflow_id))["state"] == "APPROVED"


class _ClientNowExists(MockIAMAdapter):
    async def client_exists(self, realm: str, client_id: str) -> bool:
        await super().client_exists(realm, client_id)
        return True  # someone registered the same client_id after validation


async def test_final_check_catches_changes_since_validation(
    client: httpx.AsyncClient, db: Database
) -> None:
    _, alice = _person()
    _, eng = _reviewer(Role.REVIEWER_IAM_ENGINEERING)
    workflow_id = await _pending(client, db, alice)
    await _decide(client, eng, workflow_id, ENG)

    await _drain(_worker(db, validation=_validation(_ClientNowExists())))
    assert (await _get(client, alice, workflow_id))["state"] == "VALIDATION_FAILED"
    final = [
        s for s in await _get(client, alice, workflow_id, "/steps") if s["step"] == "final_check"
    ]
    assert final[-1]["output"]["blocking_rule_ids"] == ["CLIENT-001"]


async def test_me_reports_token_identity(client: httpx.AsyncClient) -> None:
    subject, headers = _reviewer(Role.REVIEWER_IAM_SECURITY, Role.AUDITOR)
    me = (await client.get("/api/v1/me", headers=headers)).json()
    assert me == {"subject": subject, "roles": ["auditor", "reviewer:iam-security"]}
