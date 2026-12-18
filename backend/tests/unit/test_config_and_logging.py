from typing import Any

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.observability.logging import REDACTED, redact_sensitive

DB_URL = "postgresql+asyncpg://u:p@localhost/db"


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": DB_URL,
        "auth_issuer": "https://am.example.com/am/oauth2/realms/root/realms/workforce",
        "auth_audience": "onboarding-api",
        "auth_jwks_url": "https://am.example.com/am/oauth2/connect/jwk_uri",
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.mark.parametrize("field", ["auth_issuer", "auth_jwks_url"])
def test_plain_http_issuer_refused_outside_local(field: str) -> None:
    with pytest.raises(ValidationError, match="must use https"):
        _settings(app_env="staging", allow_mock_iam=True, **{field: "http://dev-issuer:8001"})


@pytest.mark.parametrize("env", ["local", "test"])
def test_plain_http_issuer_allowed_locally(env: str) -> None:
    _settings(
        app_env=env,
        auth_issuer="http://dev-issuer:8001",
        auth_jwks_url="http://dev-issuer:8001/.well-known/jwks.json",
    )


@pytest.mark.parametrize("algorithms", [["none"], ["HS256"], ["RS256", "HS256"], []])
def test_unsafe_algorithms_refused(algorithms: list[str]) -> None:
    with pytest.raises(ValidationError, match="AUTH_ALGORITHMS"):
        _settings(auth_algorithms=algorithms)


def test_staging_settings_accepted() -> None:
    _settings(app_env="staging", allow_mock_iam=True, auth_algorithms=["RS256", "ES256"])


def test_mock_iam_never_allowed_in_production() -> None:
    with pytest.raises(ValidationError, match="never allowed in production"):
        _settings(app_env="production", allow_mock_iam=True)


def test_mock_iam_in_staging_requires_explicit_opt_in() -> None:
    with pytest.raises(ValidationError, match="ALLOW_MOCK_IAM"):
        _settings(app_env="staging")


def test_database_url_not_in_repr() -> None:
    assert "u:p" not in repr(_settings())


def test_redaction_is_recursive() -> None:
    event = {
        "event": "x",
        "headers": {"Authorization": "Bearer abc", "accept": "json"},
        "items": [{"client_secret": "s"}],
        "access_token": "t",
    }
    out = redact_sensitive(None, "info", event)
    assert out["headers"] == {"Authorization": REDACTED, "accept": "json"}
    assert out["items"] == [{"client_secret": REDACTED}]
    assert out["access_token"] == REDACTED
