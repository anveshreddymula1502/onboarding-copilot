"""OIDC access-token verification against an issuer's JWKS (threat model T4).

Checks: allowed asymmetric algorithm, ``kid`` present and known, signature, ``iss``, ``aud``,
``exp``, ``nbf``, ``iat``, and ``sub``. Unknown ``kid`` triggers a rate-limited JWKS refresh
so issuer key rotation is picked up without a restart.
"""

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import jwt
import structlog
from jwt import PyJWK

from app.auth.actor import Actor, Role
from app.errors import AuthUnavailable, InvalidToken

log = structlog.get_logger(__name__)

_KNOWN_ROLES = {r.value: r for r in Role}
_VALID_SUBJECT = re.compile(r"^[\x21-\x7e]{1,255}$")  # printable ASCII, no spaces


@dataclass(frozen=True)
class SigningKey:
    key: Any  # cryptography public key object
    alg: str | None  # "alg" declared by the JWK, if any


class JwksSource(Protocol):
    async def fetch(self) -> dict[str, Any]: ...


class HttpJwksSource:
    def __init__(self, url: str, *, timeout_seconds: float = 5.0) -> None:
        self._url = url
        self._timeout = timeout_seconds

    async def fetch(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(self._url)
            response.raise_for_status()
            body: dict[str, Any] = response.json()
            return body


class KeySet:
    """Caches signing keys by ``kid``. Refreshes when the cache expires or an unknown
    ``kid`` appears, at most once per ``min_refresh_seconds``. If a refresh fails, the
    previously fetched keys stay in use; with no keys at all, verification fails closed."""

    def __init__(
        self,
        source: JwksSource,
        *,
        cache_seconds: float,
        min_refresh_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._source = source
        self._cache_seconds = cache_seconds
        self._min_refresh_seconds = min_refresh_seconds
        self._clock = clock
        self._keys: dict[str, SigningKey] | None = None
        self._fetched_at = 0.0
        self._last_attempt: float | None = None
        self._lock = asyncio.Lock()

    async def get(self, kid: str) -> SigningKey:
        if self._keys is None or kid not in self._keys or self._expired():
            await self._refresh()
        if self._keys is None:
            raise AuthUnavailable("Token signing keys are unavailable")
        key = self._keys.get(kid)
        if key is None:
            raise InvalidToken(f"unknown kid {kid!r}")
        return key

    def _expired(self) -> bool:
        return self._clock() - self._fetched_at >= self._cache_seconds

    async def _refresh(self) -> None:
        async with self._lock:
            now = self._clock()
            if (
                self._last_attempt is not None
                and now - self._last_attempt < self._min_refresh_seconds
            ):
                return
            self._last_attempt = now
            try:
                jwks = await self._source.fetch()
            except Exception as exc:
                log.warning("jwks_fetch_failed", error_type=type(exc).__name__)
                return
            self._keys = _parse_jwks(jwks)
            self._fetched_at = now
            log.info("jwks_refreshed", kids=sorted(self._keys))


def _parse_jwks(jwks: dict[str, Any]) -> dict[str, SigningKey]:
    keys: dict[str, SigningKey] = {}
    for data in jwks.get("keys", []):
        kid = data.get("kid") if isinstance(data, dict) else None
        if not isinstance(kid, str) or data.get("use", "sig") != "sig":
            continue
        try:
            keys[kid] = SigningKey(key=PyJWK(data).key, alg=data.get("alg"))
        except jwt.PyJWTError:
            log.warning("jwks_key_skipped", kid=kid)
    return keys


def parse_roles(value: Any) -> frozenset[Role]:
    """Accept a list of strings or a space-separated string; ignore unknown roles."""
    if isinstance(value, str):
        names = value.split()
    elif isinstance(value, list):
        names = [v for v in value if isinstance(v, str)]
    else:
        names = []
    return frozenset(_KNOWN_ROLES[n] for n in names if n in _KNOWN_ROLES)


class TokenVerifier:
    def __init__(
        self,
        keys: KeySet,
        *,
        issuer: str,
        audience: str,
        algorithms: list[str],
        roles_claim: str,
        leeway_seconds: int,
    ) -> None:
        self._keys = keys
        self._issuer = issuer
        self._audience = audience
        self._algorithms = frozenset(algorithms)
        self._roles_claim = roles_claim
        self._leeway = leeway_seconds

    async def verify(self, token: str) -> Actor:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise InvalidToken("malformed token") from exc
        alg = header.get("alg")
        if alg not in self._algorithms:
            raise InvalidToken(f"algorithm {alg!r} not allowed")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise InvalidToken("missing kid")

        signing_key = await self._keys.get(kid)
        if signing_key.alg is not None and signing_key.alg != alg:
            raise InvalidToken("token alg does not match key alg")
        try:
            claims = jwt.decode(
                token,
                key=signing_key.key,
                algorithms=[alg],
                audience=self._audience,
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise InvalidToken(type(exc).__name__) from exc

        subject = claims["sub"]
        if not isinstance(subject, str) or not _VALID_SUBJECT.match(subject):
            raise InvalidToken("invalid sub")
        try:
            return Actor(subject=subject, roles=parse_roles(claims.get(self._roles_claim)))
        except ValueError as exc:
            raise InvalidToken("reserved subject") from exc
