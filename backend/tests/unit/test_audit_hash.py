import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from app.persistence.audit import GENESIS_HASH, compute_hash


def _fields(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "id": uuid.UUID("00000000-0000-0000-0000-000000000001"),
        "workflow_id": uuid.UUID("00000000-0000-0000-0000-000000000002"),
        "seq": 1,
        "occurred_at": datetime(2026, 12, 18, 12, 0, 0, 123456, tzinfo=UTC),
        "actor_sub": "dev:alice",
        "actor_kind": "user",
        "action": "SUBMIT",
        "from_state": None,
        "to_state": "SUBMITTED",
        "revision": 1,
        "details": {"b": 1, "a": [1, 2]},
        "correlation_id": "abc",
        "prev_hash": GENESIS_HASH,
    }
    fields.update(overrides)
    return fields


def test_hash_is_deterministic_and_key_order_independent() -> None:
    assert compute_hash(_fields()) == compute_hash(_fields(details={"a": [1, 2], "b": 1}))


def test_hash_is_timezone_representation_independent() -> None:
    utc = datetime(2026, 12, 18, 12, 0, 0, 123456, tzinfo=UTC)
    plus_two = utc.astimezone(timezone(timedelta(hours=2)))
    assert compute_hash(_fields(occurred_at=utc)) == compute_hash(_fields(occurred_at=plus_two))


@pytest.mark.parametrize(
    "overrides",
    [
        {"seq": 2},
        {"actor_sub": "dev:mallory"},
        {"to_state": "APPROVED"},
        {"details": {"b": 2, "a": [1, 2]}},
        {"prev_hash": "f" * 64},
        {"correlation_id": None},
        {"occurred_at": datetime(2026, 12, 18, 12, 0, 0, 123457, tzinfo=UTC)},
    ],
)
def test_any_field_change_changes_hash(overrides: dict[str, Any]) -> None:
    assert compute_hash(_fields()) != compute_hash(_fields(**overrides))
