"""Prometheus scrape endpoint. Not authenticated: expose it only on the cluster network
(the Kubernetes ingress does not route it, and a NetworkPolicy limits who can reach it).
It contains counts and timings only, never request content."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select

from app.errors import NotFound
from app.observability import metrics
from app.persistence.db import Database
from app.persistence.models import JobRow, WorkerHeartbeatRow, WorkflowRow
from app.workflows.states import State

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request) -> Response:
    if not request.app.state.settings.metrics_enabled:
        raise NotFound("Not found")
    db: Database = request.app.state.db
    async with db.session() as session:
        states = dict(
            (
                await session.execute(
                    select(WorkflowRow.state, func.count()).group_by(WorkflowRow.state)
                )
            ).all()
        )
        jobs = dict(
            (
                await session.execute(select(JobRow.status, func.count()).group_by(JobRow.status))
            ).all()
        )
        oldest = await session.scalar(
            select(func.min(JobRow.created_at)).where(JobRow.status == "pending")
        )
        online = await session.scalar(
            select(func.count()).where(
                WorkerHeartbeatRow.status == "running",
                WorkerHeartbeatRow.last_seen_at >= datetime.now(UTC) - timedelta(seconds=20),
            )
        )
    for state in State:
        metrics.WORKFLOWS_BY_STATE.labels(state).set(states.get(state, 0))
    for status in ("pending", "running", "done", "failed"):
        metrics.QUEUE_JOBS.labels(status).set(jobs.get(status, 0))
    metrics.QUEUE_OLDEST_PENDING.set((datetime.now(UTC) - oldest).total_seconds() if oldest else 0)
    metrics.WORKERS_ONLINE.set(online or 0)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
