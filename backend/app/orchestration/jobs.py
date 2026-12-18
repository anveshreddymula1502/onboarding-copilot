"""Postgres-backed job queue. Jobs are enqueued in the same transaction as the state change
that requires them (transactional outbox), and claimed with FOR UPDATE SKIP LOCKED so
several workers never run the same job. A crashed worker's job is reclaimed when its lease
expires; attempts are bounded."""

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.persistence.models import JobRow

MAX_ATTEMPTS = 3


class JobStage(StrEnum):
    VALIDATION = "validation"
    ANALYSIS = "analysis"
    VERIFICATION = "verification"
    FINAL_CHECK = "final_check"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


async def enqueue(
    session: AsyncSession, *, workflow_id: uuid.UUID, stage: JobStage, expected_version: int
) -> JobRow:
    now = datetime.now(UTC)
    job = JobRow(
        id=uuid.uuid4(),
        workflow_id=workflow_id,
        stage=stage,
        expected_version=expected_version,
        status=JobStatus.PENDING,
        attempts=0,
        run_after=now,
        locked_until=None,
        last_error=None,
        created_at=now,
        updated_at=now,
    )
    session.add(job)
    await session.flush()
    return job


async def claim_next(session: AsyncSession, *, lease_seconds: float) -> JobRow | None:
    now = datetime.now(UTC)
    job = (
        await session.scalars(
            select(JobRow)
            .where(
                or_(
                    and_(JobRow.status == JobStatus.PENDING, JobRow.run_after <= now),
                    and_(JobRow.status == JobStatus.RUNNING, JobRow.locked_until < now),
                )
            )
            .order_by(JobRow.run_after)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
    ).one_or_none()
    if job is None:
        return None
    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.locked_until = now + timedelta(seconds=lease_seconds)
    job.updated_at = now
    await session.flush()
    return job


async def finish(
    session: AsyncSession,
    job_id: uuid.UUID,
    status: JobStatus,
    *,
    error: str | None = None,
    retry_after_seconds: float = 0,
) -> None:
    job = await session.get(JobRow, job_id, with_for_update=True)
    if job is None:
        raise RuntimeError(f"Job {job_id} not found")
    now = datetime.now(UTC)
    job.status = status
    job.locked_until = None
    job.last_error = error[:255] if error else None
    job.run_after = now + timedelta(seconds=retry_after_seconds)
    job.updated_at = now
    await session.flush()


async def set_expected_version(session: AsyncSession, job_id: uuid.UUID, version: int) -> None:
    job = await session.get(JobRow, job_id, with_for_update=True)
    if job is None:
        raise RuntimeError(f"Job {job_id} not found")
    job.expected_version = version
    await session.flush()
