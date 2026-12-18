"""Idempotency records for state-changing requests.

A key is scoped to the authenticated subject. The record is claimed and completed in the
same transaction as the state change, so a failed operation rolls back its claim and the
client may retry with the same key. Concurrent requests with the same key serialise on
the primary key: the second waits for the first to commit and then replays its response.
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import IdempotencyKeyReused
from app.persistence.audit import canonical_json
from app.persistence.models import IdempotencyRecordRow


@dataclass(frozen=True)
class StoredResponse:
    status_code: int
    body: Any


def request_fingerprint(method: str, path: str, body: Any) -> str:
    return hashlib.sha256(f"{method} {path}\n{canonical_json(body)}".encode()).hexdigest()


async def claim(
    session: AsyncSession, *, actor_sub: str, key: str, fingerprint: str
) -> StoredResponse | None:
    """Claim ``key``. Return None if newly claimed, or the stored response to replay."""
    inserted = await session.scalar(
        insert(IdempotencyRecordRow)
        .values(
            actor_sub=actor_sub,
            key=key,
            request_fingerprint=fingerprint,
            created_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing()
        .returning(IdempotencyRecordRow.key)
    )
    if inserted is not None:
        return None
    record = (
        await session.scalars(
            select(IdempotencyRecordRow).where(
                IdempotencyRecordRow.actor_sub == actor_sub, IdempotencyRecordRow.key == key
            )
        )
    ).one()
    if record.request_fingerprint != fingerprint or record.response_status is None:
        raise IdempotencyKeyReused("Idempotency-Key was already used for a different request")
    return StoredResponse(record.response_status, record.response_body)


async def complete(
    session: AsyncSession, *, actor_sub: str, key: str, status_code: int, body: Any
) -> None:
    record = await session.get(IdempotencyRecordRow, (actor_sub, key))
    if record is None:
        raise RuntimeError("complete() called without claim()")
    record.response_status = status_code
    record.response_body = body
    await session.flush()
