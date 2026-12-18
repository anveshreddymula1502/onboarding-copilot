"""The local dev issuer: local-only guard, and its tokens verify through the real verifier."""

from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.auth.actor import Role
from app.auth.tokens import KeySet, TokenVerifier
from app.errors import InvalidToken
from dev_issuer.main import IssuerSettings, create_app

ISSUER = "http://dev-issuer:8001"
AUDIENCE = "onboarding-api"


@pytest.mark.parametrize("env", ["staging", "production", "prod", ""])
def test_refuses_to_start_outside_local(env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", env)
    with pytest.raises(ValidationError, match="must not run"):
        IssuerSettings()


class _AppJwksSource:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def fetch(self) -> dict[str, Any]:
        body: dict[str, Any] = (await self._client.get("/.well-known/jwks.json")).json()
        return body


@pytest.fixture
async def issuer() -> Any:
    app = create_app(IssuerSettings(app_env="test", issuer=ISSUER, audience=AUDIENCE))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://issuer"
    ) as client:
        yield client


def _verifier(client: httpx.AsyncClient) -> TokenVerifier:
    return TokenVerifier(
        KeySet(_AppJwksSource(client), cache_seconds=600, min_refresh_seconds=0),
        issuer=ISSUER,
        audience=AUDIENCE,
        algorithms=["RS256"],
        roles_claim="roles",
        leeway_seconds=0,
    )


async def _token(client: httpx.AsyncClient, **body: Any) -> str:
    response = await client.post("/token", json={"subject": "alice", **body})
    assert response.status_code == 200, response.text
    token: str = response.json()["access_token"]
    return token


async def test_issued_token_verifies_with_dev_prefix(issuer: httpx.AsyncClient) -> None:
    token = await _token(issuer, roles=["requester", "reviewer:iam-engineering"])
    actor = await _verifier(issuer).verify(token)
    assert actor.subject == "dev:alice"
    assert actor.roles == {Role.REQUESTER, Role.REVIEWER_IAM_ENGINEERING}


async def test_unknown_role_rejected(issuer: httpx.AsyncClient) -> None:
    response = await issuer.post("/token", json={"subject": "alice", "roles": ["superadmin"]})
    assert response.status_code == 422


async def test_ttl_capped(issuer: httpx.AsyncClient) -> None:
    response = await issuer.post("/token", json={"subject": "alice", "ttl_seconds": 999999})
    assert response.json()["expires_in"] == 3600


async def test_rotation_keeps_previous_key_then_drops_it(issuer: httpx.AsyncClient) -> None:
    verifier = _verifier(issuer)
    first = await _token(issuer)
    await issuer.post("/rotate")
    second = await _token(issuer)

    await verifier.verify(first)  # previous key still published
    await verifier.verify(second)

    await issuer.post("/rotate")
    # Two rotations later the first key is no longer published. A verifier that already
    # cached it keeps accepting it until its cache expires; a fresh fetch rejects it.
    with pytest.raises(InvalidToken):
        await _verifier(issuer).verify(first)


async def test_discovery_document(issuer: httpx.AsyncClient) -> None:
    doc = (await issuer.get("/.well-known/openid-configuration")).json()
    assert doc["issuer"] == ISSUER
    assert doc["jwks_uri"] == f"{ISSUER}/.well-known/jwks.json"
