"""Append-only, per-workflow hash-chained audit events (docs/architecture.md §5).

hash = SHA-256(prev_hash || canonical_json(event fields)). The first event of a workflow
chains from GENESIS_HASH. Callers must hold the workflow row lock so ``seq`` is assigned
without races.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.actor import Actor
from app.observability.correlation import get_correlation_id
from app.persistence.models import AuditEventRow

GENESIS_HASH = "0" * 64

_HASHED_FIELDS = (
    "id",
    "workflow_id",
    "seq",
    "occurred_at",
    "actor_sub",
    "actor_kind",
    "action",
    "from_state",
    "to_state",
    "revision",
    "details",
    "correlation_id",
    "prev_hash",
)


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _normalise(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return value


def compute_hash(fields: dict[str, Any]) -> str:
    """Hash an audit event from its fields (all of ``_HASHED_FIELDS`` must be present)."""
    payload = {name: _normalise(fields[name]) for name in _HASHED_FIELDS}
    digest = hashlib.sha256()
    digest.update(payload["prev_hash"].encode())
    digest.update(canonical_json(payload).encode())
    return digest.hexdigest()


def _row_fields(row: AuditEventRow) -> dict[str, Any]:
    return {name: getattr(row, name) for name in _HASHED_FIELDS}


async def append_event(
    session: AsyncSession,
    *,
    workflow_id: uuid.UUID,
    actor: Actor,
    action: str,
    from_state: str | None,
    to_state: str | None,
    revision: int,
    details: dict[str, Any],
) -> AuditEventRow:
    last = (
        await session.execute(
            select(AuditEventRow.seq, AuditEventRow.hash)
            .where(AuditEventRow.workflow_id == workflow_id)
            .order_by(AuditEventRow.seq.desc())
            .limit(1)
        )
    ).first()
    seq, prev_hash = (last.seq + 1, last.hash) if last else (1, GENESIS_HASH)
    fields: dict[str, Any] = {
        "id": uuid.uuid4(),
        "workflow_id": workflow_id,
        "seq": seq,
        "occurred_at": datetime.now(UTC),
        "actor_sub": actor.subject,
        "actor_kind": actor.kind,
        "action": action,
        "from_state": from_state,
        "to_state": to_state,
        "revision": revision,
        "details": details,
        "correlation_id": get_correlation_id(),
        "prev_hash": prev_hash,
    }
    row = AuditEventRow(**fields, hash=compute_hash(fields))
    session.add(row)
    await session.flush()
    return row


@dataclass(frozen=True)
class ChainVerification:
    ok: bool
    event_count: int
    first_bad_seq: int | None = None


async def verify_chain(session: AsyncSession, workflow_id: uuid.UUID) -> ChainVerification:
    rows = (
        await session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.workflow_id == workflow_id)
            .order_by(AuditEventRow.seq)
        )
    ).all()
    prev_hash = GENESIS_HASH
    for expected_seq, row in enumerate(rows, start=1):
        if (
            row.seq != expected_seq
            or row.prev_hash != prev_hash
            or row.hash != compute_hash(_row_fields(row))
        ):
            return ChainVerification(ok=False, event_count=len(rows), first_bad_seq=row.seq)
        prev_hash = row.hash
    return ChainVerification(ok=True, event_count=len(rows))
