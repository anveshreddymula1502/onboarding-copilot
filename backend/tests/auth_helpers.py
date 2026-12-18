"""A test-only token issuer: RSA keys generated per test session and an in-memory JWKS."""

import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

TEST_ISSUER = "https://issuer.test.example.com"
TEST_AUDIENCE = "onboarding-api-test"
TEST_KID = "test-key-1"

_KEYS: dict[str, rsa.RSAPrivateKey] = {
    TEST_KID: rsa.generate_private_key(public_exponent=65537, key_size=2048)
}


def private_key(kid: str = TEST_KID) -> rsa.RSAPrivateKey:
    if kid not in _KEYS:
        _KEYS[kid] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return _KEYS[kid]


def jwks(*kids: str) -> dict[str, Any]:
    return {
        "keys": [
            {
                **RSAAlgorithm.to_jwk(private_key(kid).public_key(), as_dict=True),
                "kid": kid,
                "use": "sig",
                "alg": "RS256",
            }
            for kid in (kids or (TEST_KID,))
        ]
    }


class StaticJwksSource:
    def __init__(self, document: dict[str, Any] | None = None) -> None:
        self.document = document if document is not None else jwks()
        self.fetches = 0
        self.fail = False

    async def fetch(self) -> dict[str, Any]:
        self.fetches += 1
        if self.fail:
            raise ConnectionError("JWKS endpoint unavailable")
        return self.document


def mint_token(
    subject: str,
    roles: list[str] | str | None = None,
    *,
    kid: str = TEST_KID,
    key: Any = None,
    algorithm: str = "RS256",
    headers: dict[str, Any] | None = None,
    drop: tuple[str, ...] = (),
    **claims: Any,
) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "iss": TEST_ISSUER,
        "aud": TEST_AUDIENCE,
        "sub": subject,
        "iat": now,
        "nbf": now,
        "exp": now + 300,
        "roles": roles if roles is not None else [],
        **claims,
    }
    for name in drop:
        payload.pop(name, None)
    return jwt.encode(
        payload,
        key if key is not None else private_key(kid),
        algorithm=algorithm,
        headers={"kid": kid, **(headers or {})},
    )
