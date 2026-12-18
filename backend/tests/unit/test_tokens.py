"""Token verification (Phase 2): every rejection path, key rotation, and JWKS outages."""

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization

from app.auth.actor import Role
from app.auth.tokens import KeySet, TokenVerifier, parse_roles
from app.errors import AuthUnavailable, InvalidToken
from tests.auth_helpers import (
    TEST_AUDIENCE,
    TEST_ISSUER,
    StaticJwksSource,
    jwks,
    mint_token,
    private_key,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _verifier(source: StaticJwksSource, clock: FakeClock | None = None) -> TokenVerifier:
    keys = KeySet(source, cache_seconds=600, min_refresh_seconds=30, clock=clock or FakeClock())
    return TokenVerifier(
        keys,
        issuer=TEST_ISSUER,
        audience=TEST_AUDIENCE,
        algorithms=["RS256"],
        roles_claim="roles",
        leeway_seconds=30,
    )


def _b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


async def test_valid_token_yields_actor() -> None:
    actor = await _verifier(StaticJwksSource()).verify(
        mint_token("alice", ["requester", "reviewer:iam-security"])
    )
    assert actor.subject == "alice"
    assert actor.roles == {Role.REQUESTER, Role.REVIEWER_IAM_SECURITY}
    assert not actor.is_system


def _unsigned_token() -> str:
    claims = {"iss": TEST_ISSUER, "aud": TEST_AUDIENCE, "sub": "eve", "exp": 9999999999}
    return f"{_b64({'alg': 'none', 'kid': 'test-key-1'})}.{_b64(claims)}."


def _hmac_with_public_key() -> str:
    # Algorithm confusion: HS256 "signed" with the issuer's public key as the secret.
    public_pem = (
        private_key()
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    header = _b64({"alg": "HS256", "kid": "test-key-1", "typ": "JWT"})
    now = int(time.time())
    payload = _b64(
        {"iss": TEST_ISSUER, "aud": TEST_AUDIENCE, "sub": "eve", "iat": now, "exp": now + 300}
    )
    sig = hmac.new(public_pem, f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{base64.urlsafe_b64encode(sig).rstrip(b'=').decode()}"


def _tampered_payload() -> str:
    header, _, signature = mint_token("alice", ["requester"]).split(".")
    now = int(time.time())
    forged = _b64(
        {
            "iss": TEST_ISSUER,
            "aud": TEST_AUDIENCE,
            "sub": "alice",
            "iat": now,
            "exp": now + 300,
            "roles": ["reviewer:iam-security"],
        }
    )
    return f"{header}.{forged}.{signature}"


INVALID_TOKENS = {
    "garbage": lambda: "not-a-jwt",
    "empty": lambda: "",
    "two_segments": lambda: "abc.def",
    "expired": lambda: mint_token("alice", exp=int(time.time()) - 120),
    "not_yet_valid": lambda: mint_token("alice", nbf=int(time.time()) + 600),
    "issued_in_future": lambda: mint_token("alice", iat=int(time.time()) + 600),
    "wrong_audience": lambda: mint_token("alice", aud="some-other-api"),
    "wrong_issuer": lambda: mint_token("alice", iss="https://evil.example.com"),
    "missing_exp": lambda: mint_token("alice", drop=("exp",)),
    "missing_sub": lambda: mint_token("alice", drop=("sub",)),
    "missing_aud": lambda: mint_token("alice", drop=("aud",)),
    "missing_iat": lambda: mint_token("alice", drop=("iat",)),
    "non_string_sub": lambda: mint_token(12345),  # type: ignore[arg-type]
    "sub_with_spaces": lambda: mint_token("alice smith"),
    "reserved_system_sub": lambda: mint_token("system:worker"),
    "signed_by_unknown_key": lambda: mint_token(
        "alice", kid="test-key-1", key=private_key("other")
    ),
    "unknown_kid": lambda: mint_token("alice", kid="never-published"),
    "missing_kid": lambda: jwt.encode({"sub": "alice"}, private_key(), algorithm="RS256"),
    "alg_none": _unsigned_token,
    "alg_hs256_confusion": _hmac_with_public_key,
    "alg_not_allowed_ps256": lambda: mint_token("alice", algorithm="PS256"),
    "tampered_payload": _tampered_payload,
}


@pytest.mark.parametrize("make_token", INVALID_TOKENS.values(), ids=INVALID_TOKENS.keys())
async def test_invalid_tokens_rejected(make_token: Any) -> None:
    with pytest.raises(InvalidToken):
        await _verifier(StaticJwksSource()).verify(make_token())


async def test_small_clock_skew_tolerated() -> None:
    token = mint_token("alice", nbf=int(time.time()) + 10, iat=int(time.time()) + 10)
    await _verifier(StaticJwksSource()).verify(token)


async def test_key_alg_must_match_token_alg() -> None:
    document = jwks()
    document["keys"][0]["alg"] = "RS512"
    verifier = TokenVerifier(
        KeySet(StaticJwksSource(document), cache_seconds=600),
        issuer=TEST_ISSUER,
        audience=TEST_AUDIENCE,
        algorithms=["RS256", "RS512"],
        roles_claim="roles",
        leeway_seconds=0,
    )
    with pytest.raises(InvalidToken):
        await verifier.verify(mint_token("alice"))


async def test_encryption_keys_ignored() -> None:
    document = jwks()
    document["keys"][0]["use"] = "enc"
    with pytest.raises(InvalidToken):
        await _verifier(StaticJwksSource(document)).verify(mint_token("alice"))


async def test_key_rotation_picked_up_on_unknown_kid() -> None:
    source, clock = StaticJwksSource(jwks("test-key-1")), FakeClock()
    verifier = _verifier(source, clock)
    await verifier.verify(mint_token("alice"))
    assert source.fetches == 1

    source.document = jwks("test-key-1", "rotated-key")
    clock.now += 31
    await verifier.verify(mint_token("alice", kid="rotated-key"))
    assert source.fetches == 2


async def test_unknown_kid_refresh_is_rate_limited() -> None:
    source, clock = StaticJwksSource(), FakeClock()
    verifier = _verifier(source, clock)
    await verifier.verify(mint_token("alice"))
    for _ in range(5):
        with pytest.raises(InvalidToken):
            await verifier.verify(mint_token("alice", kid="never-published"))
    assert source.fetches == 1  # a flood of unknown kids cannot hammer the issuer

    clock.now += 31
    with pytest.raises(InvalidToken):
        await verifier.verify(mint_token("alice", kid="never-published"))
    assert source.fetches == 2


async def test_cache_expiry_refetches() -> None:
    source, clock = StaticJwksSource(), FakeClock()
    verifier = _verifier(source, clock)
    await verifier.verify(mint_token("alice"))
    clock.now += 601
    await verifier.verify(mint_token("alice"))
    assert source.fetches == 2


async def test_jwks_unavailable_without_cached_keys_fails_closed() -> None:
    source = StaticJwksSource()
    source.fail = True
    with pytest.raises(AuthUnavailable):
        await _verifier(source).verify(mint_token("alice"))


async def test_jwks_outage_keeps_using_cached_keys() -> None:
    source, clock = StaticJwksSource(), FakeClock()
    verifier = _verifier(source, clock)
    await verifier.verify(mint_token("alice"))
    source.fail = True
    clock.now += 601
    await verifier.verify(mint_token("alice"))
    assert source.fetches == 2


@pytest.mark.parametrize(
    ("claim", "expected"),
    [
        (["requester", "auditor"], {Role.REQUESTER, Role.AUDITOR}),
        ("requester operator", {Role.REQUESTER, Role.OPERATOR}),
        (["admin", "system", "requester"], {Role.REQUESTER}),
        ([1, None, {"role": "auditor"}], set()),
        (None, set()),
        ({"requester": True}, set()),
    ],
)
def test_parse_roles(claim: Any, expected: set[Role]) -> None:
    assert parse_roles(claim) == expected
