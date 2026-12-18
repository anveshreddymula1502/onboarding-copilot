"""Loads the records the metrics are computed from (see compute.py)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.metrics.compute import (
    EventRecord,
    MetricsReport,
    Prices,
    StepRecord,
    WorkerRecord,
    compute_report,
)
from app.persistence.models import (
    AuditEventRow,
    JobRow,
    StepResultRow,
    WorkerHeartbeatRow,
    WorkflowRow,
)

WINDOWS: dict[str, int | None] = {"1h": 1, "24h": 24, "7d": 24 * 7, "30d": 24 * 30, "all": None}


async def collect(session: AsyncSession, window: str, prices: Prices) -> MetricsReport:
    window_hours = WINDOWS[window]
    now = datetime.now(UTC)
    since = now - timedelta(hours=window_hours) if window_hours else None

    step_query = select(StepResultRow)
    event_query = select(AuditEventRow)
    if since is not None:
        step_query = step_query.where(StepResultRow.finished_at >= since)
        event_query = event_query.where(AuditEventRow.occurred_at >= since)

    steps = [
        StepRecord(
            workflow_id=str(r.workflow_id),
            revision=r.revision,
            step=r.step,
            status=r.status,
            output=r.output,
            versions=r.versions,
            started_at=r.started_at,
            finished_at=r.finished_at,
        )
        for r in (await session.scalars(step_query)).all()
    ]
    events = [
        EventRecord(
            workflow_id=str(r.workflow_id),
            revision=r.revision,
            action=r.action,
            to_state=r.to_state,
            occurred_at=r.occurred_at,
        )
        for r in (await session.scalars(event_query)).all()
    ]
    states = list((await session.scalars(select(WorkflowRow.state))).all())
    job_counts = {
        status: count
        for status, count in (
            await session.execute(select(JobRow.status, func.count()).group_by(JobRow.status))
        ).all()
    }
    oldest_pending = await session.scalar(
        select(func.min(JobRow.created_at)).where(JobRow.status == "pending")
    )
    workers = [
        WorkerRecord(
            worker_id=w.worker_id,
            started_at=w.started_at,
            last_seen_at=w.last_seen_at,
            status=w.status,
            info=w.info,
        )
        for w in (
            await session.scalars(
                select(WorkerHeartbeatRow).order_by(WorkerHeartbeatRow.last_seen_at.desc())
            )
        ).all()
    ]
    return compute_report(
        now=now,
        window_hours=window_hours,
        steps=steps,
        events=events,
        workflow_states=states,
        job_counts=job_counts,
        oldest_pending=oldest_pending,
        workers=workers,
        prices=prices,
    )
