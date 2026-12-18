"""Dev issuer browser login: authorization code + PKCE, and its abuse cases."""

import base64
import hashlib
import secrets
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest

from app.auth.actor import Role
from app.auth.tokens import KeySet, TokenVerifier
from dev_issuer import browser_login
from dev_issuer.main import IssuerSettings, create_app

ISSUER = "http://dev-issuer:8001"
REDIRECT = "http://localhost:5173/callback"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _params(challenge: str, **overrides: str) -> dict[str, str]:
    params = {
        "response_type": "code",
        "client_id": "onboarding-ui",
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz123",
    }
    params.update(overrides)
    return params


@pytest.fixture
async def issuer() -> Any:
    app = create_app(IssuerSettings(app_env="test", issuer=ISSUER))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://issuer"
    ) as client:
        yield client


async def _login(client: httpx.AsyncClient, challenge: str, **form: str) -> httpx.Response:
    return await client.post("/authorize", data={**_params(challenge), **form})


def _code(response: httpx.Response) -> str:
    assert response.status_code == 303, response.text
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == REDIRECT
    query = parse_qs(location.query)
    assert query["state"] == ["xyz123"]
    return query["code"][0]


async def _exchange(
    client: httpx.AsyncClient, code: str, verifier: str, **overrides: str
) -> httpx.Response:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT,
        "client_id": "onboarding-ui",
        "code_verifier": verifier,
    }
    form.update(overrides)
    return await client.post("/oauth/token", data=form)


async def test_login_page_lists_personas_with_dev_banner(issuer: httpx.AsyncClient) -> None:
    _, challenge = _pkce()
    page = await issuer.get("/authorize", params=_params(challenge))
    assert page.status_code == 200
    assert "Local development only" in page.text
    assert all(name in page.text for name, _, _ in browser_login.PERSONAS)


async def test_full_code_flow_yields_verifiable_token(issuer: httpx.AsyncClient) -> None:
    verifier, challenge = _pkce()
    code = _code(await _login(issuer, challenge, persona="rita"))
    response = await _exchange(issuer, code, verifier)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"

    keys = KeySet(_Jwks(issuer), cache_seconds=600, min_refresh_seconds=0)
    verify = TokenVerifier(
        keys,
        issuer=ISSUER,
        audience="onboarding-api",
        algorithms=["RS256"],
        roles_claim="roles",
        leeway_seconds=0,
    )
    actor = await verify.verify(response.json()["access_token"])
    assert actor.subject == "dev:rita"
    assert actor.roles == {Role.REVIEWER_IAM_ENGINEERING}


async def test_custom_identity(issuer: httpx.AsyncClient) -> None:
    verifier, challenge = _pkce()
    response = await issuer.post(
        "/authorize",
        data={
            **_params(challenge),
            "persona": "custom",
            "subject": "zoe",
            "role": ["requester", "auditor", "superuser"],
        },
    )
    token = (await _exchange(issuer, _code(response), verifier)).json()["access_token"]
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["sub"] == "dev:zoe"
    assert sorted(claims["roles"]) == ["auditor", "requester"]  # unknown role dropped


class _Jwks:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def fetch(self) -> dict[str, Any]:
        body: dict[str, Any] = (await self._client.get("/.well-known/jwks.json")).json()
        return body


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"redirect_uri": "https://evil.example.com/callback"}, "redirect_uri is not registered"),
        ({"client_id": "someone-else"}, "unknown client_id"),
        ({"code_challenge_method": "plain"}, "S256"),
        ({"code_challenge": "short"}, "code_challenge"),
        ({"response_type": "token"}, "response_type"),
        ({"state": ""}, "state"),
    ],
)
async def test_bad_authorize_requests_show_error_and_never_redirect(
    issuer: httpx.AsyncClient, override: dict[str, str], message: str
) -> None:
    _, challenge = _pkce()
    for response in (
        await issuer.get("/authorize", params=_params(challenge, **override)),
        await issuer.post(
            "/authorize", data={**_params(challenge, **override), "persona": "alice"}
        ),
    ):
        assert response.status_code == 400
        assert "location" not in response.headers
        assert message in response.text


async def test_wrong_verifier_rejected(issuer: httpx.AsyncClient) -> None:
    _, challenge = _pkce()
    code = _code(await _login(issuer, challenge, persona="alice"))
    other_verifier, _ = _pkce()
    response = await _exchange(issuer, code, other_verifier)
    assert response.status_code == 400 and response.json()["error"] == "invalid_grant"


async def test_code_is_single_use_even_after_failure(issuer: httpx.AsyncClient) -> None:
    verifier, challenge = _pkce()
    code = _code(await _login(issuer, challenge, persona="alice"))
    assert (await _exchange(issuer, code, "x" * 50)).status_code == 400
    assert (await _exchange(issuer, code, verifier)).status_code == 400


async def test_redirect_uri_must_match_authorization(issuer: httpx.AsyncClient) -> None:
    verifier, challenge = _pkce()
    code = _code(await _login(issuer, challenge, persona="alice"))
    response = await _exchange(
        issuer, code, verifier, redirect_uri="http://127.0.0.1:5173/callback"
    )
    assert response.status_code == 400


async def test_expired_code_rejected(
    issuer: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    verifier, challenge = _pkce()
    monkeypatch.setattr(browser_login, "CODE_TTL_SECONDS", -1)
    code = _code(await _login(issuer, challenge, persona="alice"))
    assert (await _exchange(issuer, code, verifier)).status_code == 400


async def test_unknown_persona_rejected(issuer: httpx.AsyncClient) -> None:
    _, challenge = _pkce()
    response = await _login(issuer, challenge, persona="root")
    assert response.status_code == 400
