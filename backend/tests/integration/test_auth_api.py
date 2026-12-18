"""Phase 2 exit criteria at the API: unauthorized requests cannot read or mutate
workflows, and actions are attributable to the authenticated identity."""

import time
import uuid

import httpx
import pytest
from fastapi import FastAPI

from app.auth.actor import Role
from tests.auth_helpers import StaticJwksSource, jwks, mint_token, private_key
from tests.factories import new_key, user_headers, valid_request

WORKFLOWS = "/api/v1/workflows"
PUBLIC_PATHS = {"/health/live", "/health/ready"}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


BAD_CREDENTIALS = {
    "missing": {},
    "wrong_scheme": {"Authorization": "Basic YWxpY2U6c2VjcmV0"},
    "malformed": _bearer("not.a.jwt"),
    "expired": _bearer(mint_token("alice", ["requester"], exp=int(time.time()) - 120)),
    "wrong_audience": _bearer(mint_token("alice", ["requester"], aud="other-api")),
    "wrong_issuer": _bearer(mint_token("alice", ["requester"], iss="https://evil.example.com")),
    "bad_signature": _bearer(mint_token("alice", ["requester"], key=private_key("attacker"))),
}


def _protected_calls(app: FastAPI) -> list[tuple[str, str]]:
    calls = []
    for path, operations in app.openapi()["paths"].items():
        if path not in PUBLIC_PATHS:
            concrete = path.replace("{workflow_id}", str(uuid.uuid4()))
            calls.extend((method.upper(), concrete) for method in operations)
    return calls


async def test_every_non_health_route_is_protected(app: FastAPI) -> None:
    calls = _protected_calls(app)
    assert len(calls) >= 6  # guards against the route walk silently matching nothing
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        for method, path in calls:
            response = await client.request(method, path, json={})
            assert response.status_code == 401, (method, path, response.status_code)


@pytest.mark.parametrize("headers", BAD_CREDENTIALS.values(), ids=BAD_CREDENTIALS.keys())
async def test_bad_credentials_cannot_read_or_mutate(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    owner = user_headers(f"owner-{uuid.uuid4().hex[:8]}", Role.REQUESTER)
    created = await client.post(
        WORKFLOWS, json=valid_request(), headers={**owner, "Idempotency-Key": new_key()}
    )
    workflow_id = created.json()["id"]

    attempts = [
        await client.get(WORKFLOWS, headers=headers),
        await client.get(f"{WORKFLOWS}/{workflow_id}", headers=headers),
        await client.get(f"{WORKFLOWS}/{workflow_id}/audit-events", headers=headers),
        await client.post(
            WORKFLOWS, json=valid_request(), headers={**headers, "Idempotency-Key": new_key()}
        ),
        await client.post(
            f"{WORKFLOWS}/{workflow_id}/cancel",
            json={"expected_version": 1},
            headers={**headers, "Idempotency-Key": new_key()},
        ),
    ]
    for response in attempts:
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"].startswith("Bearer")
        assert response.json()["error"]["code"] in {"unauthenticated", "invalid_token"}

    still = await client.get(f"{WORKFLOWS}/{workflow_id}", headers=owner)
    assert (still.json()["state"], still.json()["version"]) == ("SUBMITTED", 1)


async def test_invalid_token_error_does_not_leak_reason(client: httpx.AsyncClient) -> None:
    response = await client.get(WORKFLOWS, headers=BAD_CREDENTIALS["wrong_audience"])
    assert response.json()["error"]["message"] == "Invalid or expired access token"


@pytest.mark.parametrize("role", [Role.AUDITOR, Role.OPERATOR, None])
async def test_roles_without_submit_permission_forbidden(
    client: httpx.AsyncClient, role: Role | None
) -> None:
    headers = user_headers("someone", *([role] if role else []))
    response = await client.post(
        WORKFLOWS, json=valid_request(), headers={**headers, "Idempotency-Key": new_key()}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


async def test_unknown_role_names_grant_nothing(client: httpx.AsyncClient) -> None:
    headers = _bearer(mint_token("eve", ["admin", "system", "superuser"]))
    response = await client.post(
        WORKFLOWS, json=valid_request(), headers={**headers, "Idempotency-Key": new_key()}
    )
    assert response.status_code == 403


async def test_actions_attributed_to_token_subject(client: httpx.AsyncClient) -> None:
    subject = f"alice-{uuid.uuid4().hex[:8]}"
    headers = user_headers(subject, Role.REQUESTER)
    created = (
        await client.post(
            WORKFLOWS, json=valid_request(), headers={**headers, "Idempotency-Key": new_key()}
        )
    ).json()
    assert created["requester_sub"] == subject

    events = (await client.get(f"{WORKFLOWS}/{created['id']}/audit-events", headers=headers)).json()
    assert [(e["actor_sub"], e["actor_kind"]) for e in events] == [(subject, "user")]


async def test_forbidden_mutation_is_audited(client: httpx.AsyncClient) -> None:
    owner = user_headers(f"owner-{uuid.uuid4().hex[:8]}", Role.REQUESTER)
    reviewer_sub = f"rita-{uuid.uuid4().hex[:8]}"
    reviewer = user_headers(reviewer_sub, Role.REVIEWER_IAM_ENGINEERING)
    workflow_id = (
        await client.post(
            WORKFLOWS, json=valid_request(), headers={**owner, "Idempotency-Key": new_key()}
        )
    ).json()["id"]

    denied = await client.post(
        f"{WORKFLOWS}/{workflow_id}/cancel",
        json={"expected_version": 1},
        headers={**reviewer, "Idempotency-Key": new_key()},
    )
    assert denied.status_code == 403

    workflow = (await client.get(f"{WORKFLOWS}/{workflow_id}", headers=owner)).json()
    assert (workflow["state"], workflow["version"]) == ("SUBMITTED", 1)
    events = (await client.get(f"{WORKFLOWS}/{workflow_id}/audit-events", headers=owner)).json()
    denial = events[-1]
    assert denial["action"] == "DENIED_CANCEL"
    assert denial["actor_sub"] == reviewer_sub
    assert denial["from_state"] == denial["to_state"] == "SUBMITTED"


async def test_issuer_key_rotation_without_restart(
    client: httpx.AsyncClient, jwks_source: StaticJwksSource
) -> None:
    jwks_source.document = jwks("test-key-1", "rotated-key")
    token = mint_token("alice", ["requester"], kid="rotated-key")
    response = await client.get(WORKFLOWS, headers=_bearer(token))
    assert response.status_code == 200


async def test_issuer_unavailable_fails_closed(
    client: httpx.AsyncClient, jwks_source: StaticJwksSource
) -> None:
    jwks_source.fail = True
    response = await client.get(WORKFLOWS, headers=user_headers("alice", Role.REQUESTER))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "auth_unavailable"
