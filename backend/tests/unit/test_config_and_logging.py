import pytest
from pydantic import ValidationError

from app.config import Settings
from app.observability.logging import REDACTED, redact_sensitive

DB_URL = "postgresql+asyncpg://u:p@localhost/db"


@pytest.mark.parametrize("env", ["staging", "production"])
def test_dev_identity_refused_outside_local(env: str) -> None:
    with pytest.raises(ValidationError, match="DEV_IDENTITY_ENABLED"):
        Settings(app_env=env, database_url=DB_URL, dev_identity_enabled=True, _env_file=None)


@pytest.mark.parametrize("env", ["local", "test"])
def test_dev_identity_allowed_locally(env: str) -> None:
    Settings(app_env=env, database_url=DB_URL, dev_identity_enabled=True, _env_file=None)


def test_database_url_not_in_repr() -> None:
    settings = Settings(database_url=DB_URL, _env_file=None)
    assert "u:p" not in repr(settings)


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
