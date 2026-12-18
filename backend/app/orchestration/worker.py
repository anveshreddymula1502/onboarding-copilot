"""Pipeline worker: claims jobs and runs workflow stages as the ``system:worker`` actor.

Every stage follows the same pattern:
1. In one transaction, check that the job is still current (state and version) and, for
   validation, move SUBMITTED -> VALIDATING.
2. Do the stage's work outside any database transaction (IAM, retrieval, model calls).
3. In one transaction, record the step results and apply the outcome event, guarded by
   the expected version. The next stage's job is enqueued by that transition. If the
   workflow moved on meanwhile (e.g. was cancelled), the result is discarded and audited.

Run: ``python -m app.orchestration.worker``.
"""

import asyncio
import os
import signal
import socket
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from prometheus_client import start_http_server
from sqlalchemy.dialects.postgresql import insert

from app.auth.actor import Actor
from app.config import get_settings
from app.errors import InvalidTransition, VersionConflict
from app.iam.factory import build_validation_service
from app.iam.validation_service import IAMValidationService, ValidationStatus
from app.observability import metrics
from app.observability.logging import configure_logging
from app.orchestration import jobs
from app.orchestration.analysis import AnalysisOutcome, AnalysisService
from app.orchestration.factory import build_analysis_service, build_verifier
from app.orchestration.jobs import MAX_ATTEMPTS, JobStage, JobStatus
from app.orchestration.verification import ANALYSIS_STEPS, VerificationStatus, Verifier
from app.persistence.db import Database
from app.persistence.models import JobRow, WorkerHeartbeatRow
from app.policy.config import DEFAULT_POLICY
from app.workflows.schemas import WorkflowView
from app.workflows.service import WorkflowService
from app.workflows.states import Event, State

log = structlog.get_logger(__name__)

SYSTEM = Actor.system("worker")


@dataclass(frozen=True)
class StepRecord:
    step: str
    status: str
    output: dict[str, Any]
    versions: dict[str, Any]
    started_at: datetime


@dataclass(frozen=True)
class StageResult:
    event: Event
    steps: list[StepRecord]
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _StageSpec:
    working_state: State
    entry: tuple[State, Event] | None = None  # (state, event) that enters working_state


STAGES: dict[JobStage, _StageSpec] = {
    JobStage.VALIDATION: _StageSpec(State.VALIDATING, (State.SUBMITTED, Event.START_VALIDATION)),
    JobStage.ANALYSIS: _StageSpec(State.ANALYZING),
    JobStage.VERIFICATION: _StageSpec(State.VERIFYING),
    JobStage.FINAL_CHECK: _StageSpec(State.FINAL_CHECK),
}
_WORKING_STATES = {spec.working_state for spec in STAGES.values()}

_VALIDATION_EVENTS = {
    ValidationStatus.PASSED: Event.VALIDATION_PASSED,
    ValidationStatus.BLOCKED: Event.VALIDATION_BLOCKED,
    ValidationStatus.INCOMPLETE: Event.DEPENDENCY_FAILED,
}
# FINAL_CHECK re-runs validation after the last approval, so stale results cannot slip
# through (e.g. the client_id was registered by someone else meanwhile).
_FINAL_CHECK_EVENTS = {
    ValidationStatus.PASSED: Event.FINAL_CHECK_PASSED,
    ValidationStatus.BLOCKED: Event.FINAL_CHECK_BLOCKED,
    ValidationStatus.INCOMPLETE: Event.DEPENDENCY_FAILED,
}
_ANALYSIS_EVENTS = {
    AnalysisOutcome.SUCCEEDED: Event.ANALYSIS_SUCCEEDED,
    AnalysisOutcome.NEEDS_REVIEW: Event.ANALYSIS_NEEDS_REVIEW,
    AnalysisOutcome.DEPENDENCY_FAILED: Event.DEPENDENCY_FAILED,
}
_VERIFICATION_EVENTS = {
    VerificationStatus.VERIFIED: Event.VERIFIED,
    VerificationStatus.FINDINGS: Event.VERIFICATION_FINDINGS,
    VerificationStatus.INCOMPLETE: Event.DEPENDENCY_FAILED,
}


class Worker:
    def __init__(
        self,
        db: Database,
        validation: IAMValidationService,
        analysis: AnalysisService,
        verifier: Verifier,
        *,
        lease_seconds: float,
        retry_backoff_seconds: float = 5.0,
        info: dict[str, Any] | None = None,
        heartbeat_seconds: float = 5.0,
        liveness_file: str | None = None,
    ) -> None:
        self._db = db
        self._validation = validation
        self._analysis = analysis
        self._verifier = verifier
        self._lease_seconds = lease_seconds
        self._retry_backoff_seconds = retry_backoff_seconds
        self.worker_id = f"{socket.gethostname()}-{os.getpid()}"
        self._info = dict(info or {})
        self._heartbeat_seconds = heartbeat_seconds
        self._started_at = datetime.now(UTC)
        self._last_heartbeat = 0.0
        self._jobs_done = 0
        self._jobs_failed = 0
        self._liveness_file = Path(liveness_file) if liveness_file else None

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
            elif stage in STAGES:
                await self._run_stage(job_id, JobStage(stage))
                await self._finish(job_id, JobStatus.DONE)
                self._jobs_done += 1
            else:
                await self._finish(job_id, JobStatus.FAILED, error=f"no handler for {stage}")
        except Exception as exc:
            self._jobs_failed += 1
            metrics.JOBS_FAILED.labels(stage).inc()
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

    async def heartbeat(self, status: str = "running") -> None:
        """Record that this worker is alive, with its configuration and counters."""
        now = datetime.now(UTC)
        info = {**self._info, "jobs_done": self._jobs_done, "jobs_failed": self._jobs_failed}
        values = {"last_seen_at": now, "status": status, "info": info}
        async with self._db.session() as session, session.begin():
            await session.execute(
                insert(WorkerHeartbeatRow)
                .values(worker_id=self.worker_id, started_at=self._started_at, **values)
                .on_conflict_do_update(index_elements=["worker_id"], set_=values)
            )
        self._last_heartbeat = time.monotonic()

    async def run_forever(self, stop: asyncio.Event, poll_seconds: float) -> None:
        log.info("worker_started", worker_id=self.worker_id)
        while not stop.is_set():
            if self._liveness_file is not None:  # Kubernetes liveness probe checks its age
                self._liveness_file.touch()
            if time.monotonic() - self._last_heartbeat >= self._heartbeat_seconds:
                try:
                    await self.heartbeat()
                except Exception:
                    log.exception("heartbeat_failed")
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
        try:
            await self.heartbeat("stopped")
        except Exception:
            log.exception("heartbeat_failed")
        log.info("worker_stopped")

    async def _run_stage(self, job_id: uuid.UUID, stage: JobStage) -> None:
        spec = STAGES[stage]
        async with self._db.session() as session, session.begin():
            job = await session.get(JobRow, job_id)
            if job is None:
                raise RuntimeError(f"Claimed job {job_id} disappeared")
            service = WorkflowService(session)
            view = await service.get(SYSTEM, job.workflow_id)
            allowed = {spec.working_state} | ({spec.entry[0]} if spec.entry else set())
            if view.version != job.expected_version or view.state not in allowed:
                log.info("job_stale", stage=stage, state=view.state, version=view.version)
                return
            if spec.entry and view.state is spec.entry[0]:
                view = await service.transition(
                    SYSTEM, view.id, spec.entry[1], expected_version=view.version
                )
                # A crash after this commit must not strand the workflow in its working state.
                await jobs.set_expected_version(session, job_id, view.version)
            prior_steps = await self._current_steps(service, view)
        structlog.contextvars.bind_contextvars(ticket=view.ticket)

        work_started = time.perf_counter()
        result = await self._work(stage, view, prior_steps)
        metrics.STAGE_DURATION.labels(stage).observe(time.perf_counter() - work_started)
        _record_metrics(stage, result)

        try:
            async with self._db.session() as session, session.begin():
                service = WorkflowService(session)
                step_ids = [
                    str(
                        await service.record_step(
                            SYSTEM,
                            view.id,
                            revision=view.current_revision,
                            step=s.step,
                            status=s.status,
                            output=s.output,
                            versions=s.versions,
                            started_at=s.started_at,
                        )
                    )
                    for s in result.steps
                ]
                await service.transition(
                    SYSTEM,
                    view.id,
                    result.event,
                    expected_version=view.version,
                    details={**result.details, "step_result_ids": step_ids},
                )
        except (VersionConflict, InvalidTransition):
            async with self._db.session() as session, session.begin():
                await WorkflowService(session).record_discarded_result(
                    SYSTEM,
                    view.id,
                    {"stage": stage, "expected_version": view.version, **result.details},
                )
            log.info("stale_result_discarded", stage=stage)
            return
        log.info("stage_finished", stage=stage, applied=result.event, details=result.details)

    async def _work(
        self, stage: JobStage, view: WorkflowView, prior_steps: dict[str, dict[str, Any]]
    ) -> StageResult:
        started = datetime.now(UTC)
        if stage in (JobStage.VALIDATION, JobStage.FINAL_CHECK):
            validation = await self._validation.validate(view.request)
            output = validation.model_dump(mode="json")
            output["blocking_rule_ids"] = validation.blocking_rule_ids
            versions = {"policy": validation.policy_version, "iam_adapter": validation.iam_adapter}
            events = _VALIDATION_EVENTS if stage is JobStage.VALIDATION else _FINAL_CHECK_EVENTS
            return StageResult(
                events[validation.status],
                [StepRecord(stage, validation.status, output, versions, started)],
                {
                    "status": validation.status,
                    "blocking_rules": validation.blocking_rule_ids,
                    "required_teams": [a.team for a in validation.required_approvals],
                    "incomplete": [c.error_kind for c in validation.incomplete_checks],
                },
            )
        if stage is JobStage.ANALYSIS:
            analysis = await self._analysis.analyze(view.request)
            return StageResult(
                _ANALYSIS_EVENTS[analysis.outcome],
                [
                    StepRecord(s.step, s.status, s.output, s.versions, s.started_at)
                    for s in analysis.steps
                ],
                {"outcome": analysis.outcome, "steps": {s.step: s.status for s in analysis.steps}},
            )
        verification = await self._verifier.verify(view.request, prior_steps)
        return StageResult(
            _VERIFICATION_EVENTS[verification.status],
            [
                StepRecord(
                    "verification",
                    verification.status,
                    verification.model_dump(mode="json"),
                    {"policy": verification.policy_version},
                    started,
                )
            ],
            {
                "status": verification.status,
                "findings": sorted({f.rule_id for f in verification.findings}),
                "required_teams": [a.team for a in verification.required_approvals],
                "advisory_teams": list(verification.advisory_teams),
            },
        )

    @staticmethod
    async def _current_steps(
        service: WorkflowService, view: WorkflowView
    ) -> dict[str, dict[str, Any]]:
        """Latest analysis step results for the current revision, keyed by step name."""
        latest: dict[str, dict[str, Any]] = {}
        for step in await service.step_results(SYSTEM, view.id):
            if step.revision == view.current_revision and step.step in ANALYSIS_STEPS:
                latest[step.step] = {"status": step.status, "output": step.output}
        return latest

    async def _fail_workflow(self, job_id: uuid.UUID, workflow_id: uuid.UUID, reason: str) -> None:
        async with self._db.session() as session, session.begin():
            service = WorkflowService(session)
            view = await service.get(SYSTEM, workflow_id)
            if view.state in _WORKING_STATES:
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


def _record_metrics(stage: JobStage, result: StageResult) -> None:
    metrics.STAGE_RUNS.labels(stage, result.event).inc()
    for step in result.steps:
        if step.step in ("knowledge", "planning", "routing"):
            metrics.AI_STEPS.labels(step.step, step.status).inc()
            usage = step.output.get("usage") or {}
            metrics.AI_TOKENS.labels(step.step, "input").inc(usage.get("input_chars", 0) / 4)
            metrics.AI_TOKENS.labels(step.step, "output").inc(usage.get("output_chars", 0) / 4)
        if step.step == "verification":
            for finding in step.output.get("findings", []):
                metrics.VERIFICATION_FINDINGS.labels(finding["rule_id"]).inc()


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    db = Database(settings.database_url.get_secret_value())
    validation = build_validation_service(settings)
    analysis = build_analysis_service(settings)
    if settings.worker_metrics_port:
        start_http_server(settings.worker_metrics_port)  # Prometheus scrape endpoint
    worker = Worker(
        db,
        validation,
        analysis,
        build_verifier(validation),
        lease_seconds=settings.worker_lease_seconds,
        liveness_file=settings.worker_liveness_file,
        info={
            "pid": os.getpid(),
            "agents": [
                "validation",
                "knowledge",
                "planning",
                "routing",
                "verification",
                "final_check",
            ],
            **analysis.describe(),
            "iam_adapter": settings.iam_adapter,
            "policy_version": DEFAULT_POLICY.version,
            "model_faults": settings.model_fake_faults,
            "iam_faults": settings.iam_mock_faults,
        },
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
