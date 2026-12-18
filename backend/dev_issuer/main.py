"""Local development token issuer. NEVER deploy this.

Stands in for PingAM so the API can be exercised with real signed JWTs: it publishes a JWKS
and mints access tokens for any subject and roles on request, without authentication. The
API verifies these exactly as it would verify PingAM tokens; only its configuration differs.

Safeguards (threat model T5): refuses to start unless APP_ENV is local/test; subjects are
prefixed ``dev:``; keys are ephemeral (regenerated on restart, so old tokens stop working).

Run: ``docker compose up dev-issuer`` (port 8001).
"""

import time
import uuid
from dataclasses import dataclass
from typing import Annotated, Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from jwt.algorithms import RSAAlgorithm
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.auth.actor import Role
from dev_issuer.browser_login import build_login_router

ALGORITHM = "RS256"
DEV_SUBJECT_PREFIX = "dev:"
KEYS_RETAINED = 2  # current + previous, so tokens survive one rotation


class IssuerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DEV_ISSUER_", extra="ignore")

    app_env: str = Field("local", validation_alias=AliasChoices("APP_ENV", "app_env"))
    issuer: str = "http://dev-issuer:8001"
    audience: str = "onboarding-api"
    max_ttl_seconds: int = 3600
    # Browser login (authorization code + PKCE) for the local UI.
    ui_client_id: str = "onboarding-ui"
    ui_redirect_uris: list[str] = [
        "http://localhost:5173/callback",
        "http://127.0.0.1:5173/callback",
    ]

    @model_validator(mode="after")
    def _local_only(self) -> "IssuerSettings":
        if self.app_env not in {"local", "test"}:
            raise ValueError(f"The dev token issuer must not run with APP_ENV={self.app_env}")
        return self


@dataclass(frozen=True)
class _Key:
    kid: str
    private_key: rsa.RSAPrivateKey


class KeyRing:
    def __init__(self) -> None:
        self._keys: list[_Key] = []
        self.rotate()

    @property
    def current(self) -> _Key:
        return self._keys[-1]

    def rotate(self) -> str:
        key = _Key(
            kid=uuid.uuid4().hex,
            private_key=rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        self._keys = [*self._keys, key][-KEYS_RETAINED:]
        return key.kid

    def jwks(self) -> dict[str, Any]:
        keys = []
        for key in self._keys:
            jwk = RSAAlgorithm.to_jwk(key.private_key.public_key(), as_dict=True)
            keys.append({**jwk, "kid": key.kid, "use": "sig", "alg": ALGORITHM})
        return {"keys": keys}


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: Annotated[str, Field(pattern=r"^[A-Za-z0-9._@-]{1,64}$")]
    roles: list[Role] = []
    ttl_seconds: Annotated[int, Field(ge=60)] = 900


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"  # noqa: S105 - OAuth token type, not a credential
    expires_in: int


def create_app(settings: IssuerSettings | None = None) -> FastAPI:
    settings = settings or IssuerSettings()
    ring = KeyRing()
    app = FastAPI(
        title="DEV TOKEN ISSUER (local only)",
        description="Mints unauthenticated test tokens. Never deploy.",
    )
    app.state.key_ring = ring

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/.well-known/openid-configuration")
    async def discovery() -> dict[str, Any]:
        return {
            "issuer": settings.issuer,
            "jwks_uri": f"{settings.issuer}/.well-known/jwks.json",
            "authorization_endpoint": f"{settings.issuer}/authorize",
            "token_endpoint": f"{settings.issuer}/oauth/token",
            "code_challenge_methods_supported": ["S256"],
            "id_token_signing_alg_values_supported": [ALGORITHM],
        }

    @app.get("/.well-known/jwks.json")
    async def jwks() -> dict[str, Any]:
        return ring.jwks()

    def mint(subject: str, roles: list[Role], ttl_seconds: int) -> TokenResponse:
        ttl = min(ttl_seconds, settings.max_ttl_seconds)
        now = int(time.time())
        claims = {
            "iss": settings.issuer,
            "aud": settings.audience,
            "sub": f"{DEV_SUBJECT_PREFIX}{subject}",
            "iat": now,
            "nbf": now,
            "exp": now + ttl,
            "jti": uuid.uuid4().hex,
            "roles": [r.value for r in roles],
        }
        encoded = jwt.encode(
            claims, ring.current.private_key, algorithm=ALGORITHM, headers={"kid": ring.current.kid}
        )
        return TokenResponse(access_token=encoded, expires_in=ttl)

    @app.post("/token")
    async def token(body: TokenRequest) -> TokenResponse:
        """Script/test convenience: a token for any subject and roles, no login."""
        return mint(body.subject, body.roles, body.ttl_seconds)

    app.include_router(
        build_login_router(
            client_id=settings.ui_client_id,
            redirect_uris=frozenset(settings.ui_redirect_uris),
            mint=lambda subject, roles: mint(subject, roles, 3600).model_dump(),
        )
    )

    @app.post("/rotate")
    async def rotate() -> dict[str, str]:
        return {"kid": ring.rotate()}

    return app
