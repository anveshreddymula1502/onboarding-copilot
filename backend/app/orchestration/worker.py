"""Pipeline worker: claims jobs and runs workflow stages as the ``system:worker`` actor.

Each stage (1) moves the workflow into its working state, (2) does its work outside any
database transaction, then (3) records the step result and applies the outcome event in
one transaction guarded by the expected version. If the workflow moved on meanwhile (e.g.
was cancelled), the result is discarded and that is audited.

Run: ``python -m app.orchestration.worker``.
"""

import asyncio
import signal
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog

from app.auth.actor import Actor
from app.config import get_settings
from app.errors import InvalidTransition, VersionConflict
from app.iam.factory import build_validation_service
from app.iam.validation_service import IAMValidationService, ValidationResult, ValidationStatus
from app.observability.logging import configure_logging
from app.orchestration import jobs
from app.orchestration.jobs import MAX_ATTEMPTS, JobStage, JobStatus
from app.persistence.db import Database
from app.persistence.models import JobRow
from app.workflows.service import WorkflowService
from app.workflows.states import Event, State

log = structlog.get_logger(__name__)

SYSTEM = Actor.system("worker")
_OUTCOME_EVENTS = {
    ValidationStatus.PASSED: Event.VALIDATION_PASSED,
    ValidationStatus.BLOCKED: Event.VALIDATION_BLOCKED,
    ValidationStatus.INCOMPLETE: Event.DEPENDENCY_FAILED,
}


class Worker:
    def __init__(
        self,
        db: Database,
        validation: IAMValidationService,
        *,
        lease_seconds: float,
        retry_backoff_seconds: float = 5.0,
    ) -> None:
        self._db = db
        self._validation = validation
        self._lease_seconds = lease_seconds
        self._retry_backoff_seconds = retry_backoff_seconds

    async def run_once(self) -> bool:
        """Claim and run one job. Returns False if no job was ready."""
        async with self._db.session() as session, session.begin():
            job = await jobs.claim_next(session, lease_seconds=self._lease_seconds)
            if job is None:
                return False
            job_id, workflow_id, stage, attempts = job.id, job.workflow_id, job.stage, job.attempts
        structlog.contextvars.bind_contextvars(job_id=str(job_id), workflow_id=str(workflow_id))
        try:
            if attempts > MAX_ATTEMPTS:
                await self._fail_workflow(job_id, workflow_id, "job attempts exhausted")
                await self._finish(job_id, JobStatus.FAILED, error="attempts exhausted")
            elif stage == JobStage.VALIDATION:
                await self._run_validation(job_id)
                await self._finish(job_id, JobStatus.DONE)
            else:
                await self._finish(job_id, JobStatus.FAILED, error=f"no handler for {stage}")
        except Exception as exc:
            log.exception("job_failed", stage=stage, attempts=attempts)
            await self._finish(
                job_id,
                JobStatus.PENDING,
                error=type(exc).__name__,
                retry_after_seconds=self._retry_backoff_seconds,
            )
        finally:
            structlog.contextvars.unbind_contextvars("job_id", "workflow_id")
        return True

    async def run_forever(self, stop: asyncio.Event, poll_seconds: float) -> None:
        log.info("worker_started")
        while not stop.is_set():
            try:
                worked = await self.run_once()
            except Exception:  # e.g. database briefly unavailable: back off, keep running
                log.exception("worker_poll_failed")
                worked = False
            if not worked:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
                except TimeoutError:
                    pass
        log.info("worker_stopped")

    async def _run_validation(self, job_id: uuid.UUID) -> None:
        async with self._db.session() as session, session.begin():
            job = await session.get(JobRow, job_id)
            if job is None:
                raise RuntimeError(f"Claimed job {job_id} disappeared")
            service = WorkflowService(session)
            view = await service.get(SYSTEM, job.workflow_id)
            if view.version != job.expected_version or view.state not in (
                State.SUBMITTED,
                State.VALIDATING,
            ):
                log.info("job_stale", state=view.state, version=view.version)
                return
            if view.state is State.SUBMITTED:
                view = await service.transition(
                    SYSTEM, view.id, Event.START_VALIDATION, expected_version=view.version
                )
                # A crash after this commit must not strand the workflow in VALIDATING.
                await jobs.set_expected_version(session, job_id, view.version)

        started_at = datetime.now(UTC)
        result = await self._validation.validate(view.request)
        output = _validation_output(result)
        event = _OUTCOME_EVENTS[result.status]
        details: dict[str, Any] = {
            "status": result.status,
            "blocking_rules": result.blocking_rule_ids,
            "required_teams": [a.team for a in result.required_approvals],
            "incomplete": [c.error_kind for c in result.incomplete_checks],
        }
        try:
            async with self._db.session() as session, session.begin():
                service = WorkflowService(session)
                step_id = await service.record_step(
                    SYSTEM,
                    view.id,
                    revision=view.current_revision,
                    step="validation",
                    status=result.status,
                    output=output,
                    versions={"policy": result.policy_version, "iam_adapter": result.iam_adapter},
                    started_at=started_at,
                )
                await service.transition(
                    SYSTEM,
                    view.id,
                    event,
                    expected_version=view.version,
                    details={**details, "step_result_id": str(step_id)},
                )
        except (VersionConflict, InvalidTransition):
            async with self._db.session() as session, session.begin():
                await WorkflowService(session).record_discarded_result(
                    SYSTEM,
                    view.id,
                    {"step": "validation", "expected_version": view.version, **details},
                )
            log.info("stale_result_discarded", step="validation")
            return
        log.info("validation_finished", outcome=event, **details)

    async def _fail_workflow(self, job_id: uuid.UUID, workflow_id: uuid.UUID, reason: str) -> None:
        async with self._db.session() as session, session.begin():
            service = WorkflowService(session)
            view = await service.get(SYSTEM, workflow_id)
            if view.state is State.VALIDATING:
                await service.transition(
                    SYSTEM,
                    workflow_id,
                    Event.DEPENDENCY_FAILED,
                    expected_version=view.version,
                    details={
                        "error_kind": "internal_error",
                        "reason": reason,
                        "job_id": str(job_id),
                    },
                )

    async def _finish(
        self,
        job_id: uuid.UUID,
        status: JobStatus,
        *,
        error: str | None = None,
        retry_after_seconds: float = 0,
    ) -> None:
        async with self._db.session() as session, session.begin():
            await jobs.finish(
                session, job_id, status, error=error, retry_after_seconds=retry_after_seconds
            )


def _validation_output(result: ValidationResult) -> dict[str, Any]:
    output = result.model_dump(mode="json")
    output["blocking_rule_ids"] = result.blocking_rule_ids
    return output


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    db = Database(settings.database_url.get_secret_value())
    worker = Worker(
        db, build_validation_service(settings), lease_seconds=settings.worker_lease_seconds
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await worker.run_forever(stop, settings.worker_poll_seconds)
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
