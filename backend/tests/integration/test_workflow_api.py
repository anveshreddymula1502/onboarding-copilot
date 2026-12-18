import asyncio
import uuid

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from app.auth.actor import Actor, Role
from app.config import Settings
from app.main import create_app
from app.persistence.audit import GENESIS_HASH
from app.persistence.db import Database
from app.workflows.states import Event, State
from tests.factories import new_key, user_headers, valid_request
from tests.integration.conftest import apply_via_service, get_via_service

WORKFLOWS = "/api/v1/workflows"
SYSTEM = Actor.system("test-worker")


def _requester() -> tuple[str, dict[str, str]]:
    name = f"user-{uuid.uuid4().hex[:12]}"
    return f"dev:{name}", user_headers(name, Role.REQUESTER)


async def _submit(
    client: httpx.AsyncClient, headers: dict[str, str], key: str | None = None, **overrides: object
) -> httpx.Response:
    return await client.post(
        WORKFLOWS,
        json=valid_request(**overrides),
        headers={**headers, "Idempotency-Key": key or new_key()},
    )


async def _cancel(
    client: httpx.AsyncClient, headers: dict[str, str], workflow_id: str, version: int
) -> httpx.Response:
    return await client.post(
        f"{WORKFLOWS}/{workflow_id}/cancel",
        json={"expected_version": version, "reason": "no longer needed"},
        headers={**headers, "Idempotency-Key": new_key()},
    )


async def test_submit_creates_workflow_and_audit_event(client: httpx.AsyncClient) -> None:
    subject, headers = _requester()
    response = await _submit(client, headers)

    assert response.status_code == 201
    body = response.json()
    assert body["state"] == State.SUBMITTED
    assert body["version"] == 1
    assert body["requester_sub"] == subject
    assert body["current_revision"] == 1
    assert body["request"] == valid_request()

    events = (await client.get(f"{WORKFLOWS}/{body['id']}/audit-events", headers=headers)).json()
    assert len(events) == 1
    event = events[0]
    assert (event["seq"], event["action"], event["to_state"]) == (1, Event.SUBMIT, State.SUBMITTED)
    assert event["actor_sub"] == subject and event["actor_kind"] == "user"
    assert event["prev_hash"] == GENESIS_HASH
    # Audit details reference the request by hash; untrusted free text is not copied in.
    assert set(event["details"]) == {"request_sha256"}


async def test_schema_violation_rejected_without_creating_workflow(
    client: httpx.AsyncClient,
) -> None:
    _, headers = _requester()
    response = await _submit(client, headers, grant_types=["implicit"])

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert all("input" not in d for d in error["details"])
    assert (await client.get(WORKFLOWS, headers=headers)).json() == []


async def test_idempotency_key_required(client: httpx.AsyncClient) -> None:
    _, headers = _requester()
    response = await client.post(WORKFLOWS, json=valid_request(), headers=headers)
    assert response.status_code == 422


async def test_idempotent_replay_returns_original_response(client: httpx.AsyncClient) -> None:
    _, headers = _requester()
    key = new_key()
    first = await _submit(client, headers, key)
    second = await _submit(client, headers, key)

    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert len((await client.get(WORKFLOWS, headers=headers)).json()) == 1


async def test_idempotency_key_reuse_with_different_body_rejected(
    client: httpx.AsyncClient,
) -> None:
    _, headers = _requester()
    key = new_key()
    assert (await _submit(client, headers, key)).status_code == 201
    response = await _submit(client, headers, key, client_id="other-app")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "idempotency_key_reused"


async def test_idempotency_keys_are_scoped_per_user(client: httpx.AsyncClient) -> None:
    key = new_key()
    _, alice = _requester()
    _, bob = _requester()
    a = await _submit(client, alice, key)
    b = await _submit(client, bob, key)
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


async def test_concurrent_requests_with_same_key_create_one_workflow(
    client: httpx.AsyncClient,
) -> None:
    _, headers = _requester()
    key = new_key()
    first, second = await asyncio.gather(
        _submit(client, headers, key), _submit(client, headers, key)
    )
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert len((await client.get(WORKFLOWS, headers=headers)).json()) == 1


async def test_unauthenticated_requests_rejected(client: httpx.AsyncClient) -> None:
    response = await client.get(WORKFLOWS)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


async def test_dev_identity_disabled_rejects_headers(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"dev_identity_enabled": False}))
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            _, headers = _requester()
            assert (await client.get(WORKFLOWS, headers=headers)).status_code == 401
    finally:
        await app.state.db.dispose()


async def test_role_without_submit_permission_forbidden(client: httpx.AsyncClient) -> None:
    response = await _submit(client, user_headers("audrey", Role.AUDITOR))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


async def test_unknown_roles_are_ignored(client: httpx.AsyncClient) -> None:
    response = await client.post(
        WORKFLOWS,
        json=valid_request(),
        headers={
            "X-Dev-Subject": "eve",
            "X-Dev-Roles": "admin,system",
            "Idempotency-Key": new_key(),
        },
    )
    assert response.status_code == 403


async def test_visibility_rules(client: httpx.AsyncClient) -> None:
    _, alice = _requester()
    _, bob = _requester()
    workflow_id = (await _submit(client, alice)).json()["id"]

    assert (await client.get(f"{WORKFLOWS}/{workflow_id}", headers=bob)).status_code == 404
    assert (
        await client.get(f"{WORKFLOWS}/{workflow_id}/audit-events", headers=bob)
    ).status_code == 404
    assert workflow_id not in {w["id"] for w in (await client.get(WORKFLOWS, headers=bob)).json()}

    for role in (Role.REVIEWER_IAM_ENGINEERING, Role.OPERATOR, Role.AUDITOR):
        viewer = user_headers(f"viewer-{role.value.replace(':', '-')}", role)
        assert (await client.get(f"{WORKFLOWS}/{workflow_id}", headers=viewer)).status_code == 200


async def test_cancel_and_invalid_transitions(client: httpx.AsyncClient) -> None:
    _, headers = _requester()
    workflow_id = (await _submit(client, headers)).json()["id"]

    cancelled = await _cancel(client, headers, workflow_id, version=1)
    assert cancelled.status_code == 200
    assert (cancelled.json()["state"], cancelled.json()["version"]) == (State.CANCELLED, 2)

    stale = await _cancel(client, headers, workflow_id, version=1)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "version_conflict"

    again = await _cancel(client, headers, workflow_id, version=2)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "invalid_transition"

    events = (await client.get(f"{WORKFLOWS}/{workflow_id}/audit-events", headers=headers)).json()
    assert [e["action"] for e in events] == [Event.SUBMIT, Event.CANCEL]
    assert events[1]["details"] == {"reason": "no longer needed"}


async def test_only_owner_can_cancel(client: httpx.AsyncClient) -> None:
    _, alice = _requester()
    workflow_id = (await _submit(client, alice)).json()["id"]
    reviewer = user_headers("rita", Role.REVIEWER_IAM_ENGINEERING)
    response = await _cancel(client, reviewer, workflow_id, version=1)
    assert response.status_code == 403


async def test_concurrent_conflicting_transitions(client: httpx.AsyncClient) -> None:
    _, headers = _requester()
    workflow_id = (await _submit(client, headers)).json()["id"]
    results = await asyncio.gather(
        _cancel(client, headers, workflow_id, 1), _cancel(client, headers, workflow_id, 1)
    )
    assert sorted(r.status_code for r in results) == [200, 409]


async def test_revise_after_validation_failure(client: httpx.AsyncClient, db: Database) -> None:
    _, headers = _requester()
    created = (await _submit(client, headers)).json()
    view = await get_via_service(db, uuid.UUID(created["id"]))
    view = await apply_via_service(db, SYSTEM, view, Event.START_VALIDATION)
    view = await apply_via_service(db, SYSTEM, view, Event.VALIDATION_BLOCKED)

    revised = await client.post(
        f"{WORKFLOWS}/{created['id']}/revisions",
        json={"expected_version": view.version, "request": valid_request(client_id="payroll-v2")},
        headers={**headers, "Idempotency-Key": new_key()},
    )
    assert revised.status_code == 200
    body = revised.json()
    assert (body["state"], body["current_revision"]) == (State.SUBMITTED, 2)
    assert body["request"]["client_id"] == "payroll-v2"


async def test_correlation_id_propagates_to_audit(client: httpx.AsyncClient) -> None:
    _, headers = _requester()
    response = await client.post(
        WORKFLOWS,
        json=valid_request(),
        headers={**headers, "Idempotency-Key": new_key(), "X-Correlation-ID": "corr-123"},
    )
    assert response.headers["X-Correlation-ID"] == "corr-123"
    events = (
        await client.get(f"{WORKFLOWS}/{response.json()['id']}/audit-events", headers=headers)
    ).json()
    assert events[0]["correlation_id"] == "corr-123"


async def test_malformed_correlation_id_replaced(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/live", headers={"X-Correlation-ID": "bad id\r\n"})
    assert response.headers["X-Correlation-ID"] != "bad id"
    uuid.UUID(response.headers["X-Correlation-ID"])


@pytest.mark.parametrize("path", ["/health/live", "/health/ready"])
async def test_health(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(path)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readiness_reports_unavailable_database(settings: Settings) -> None:
    broken = settings.model_copy(
        update={"database_url": SecretStr("postgresql+asyncpg://nobody:wrong@127.0.0.1:1/none")}
    )
    app: FastAPI = create_app(broken)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "dependency_unavailable"
    finally:
        await app.state.db.dispose()


async def test_openapi_document(client: httpx.AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()
    assert {"/api/v1/workflows", "/api/v1/workflows/{workflow_id}/cancel"} <= set(spec["paths"])
