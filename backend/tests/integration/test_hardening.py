"""Phase 7: metrics, request-log fields, security headers, abuse limits, worker liveness."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from prometheus_client import REGISTRY

from app.auth.actor import Role
from app.config import Settings
from app.main import create_app
from app.persistence.db import Database
from tests.auth_helpers import StaticJwksSource
from tests.factories import new_key, user_headers, valid_request
from tests.integration.pipeline_helpers import (  # noqa: F401 - quiet_queue is a fixture
    _drain,
    _person,
    _submit,
    _worker,
    quiet_queue,
)

pytestmark = pytest.mark.usefixtures("quiet_queue")
WORKFLOWS = "/api/v1/workflows"


@pytest.fixture
async def limited(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app: FastAPI = create_app(
        settings.model_copy(
            update={"rate_limit_mutations_per_minute": 3, "max_open_requests_per_requester": 2}
        ),
        jwks_source=StaticJwksSource(),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c
    await app.state.db.dispose()


async def test_metrics_endpoint_exposes_bounded_metrics(client: httpx.AsyncClient) -> None:
    _, alice = _person()
    await _submit(client, alice)
    await client.get("/this/path/does/not/exist/" + uuid.uuid4().hex)

    body = (await client.get("/metrics")).text
    assert "onboarding_http_requests_total" in body
    assert 'route="/api/v1/workflows"' in body
    assert 'route="unmatched"' in body  # random paths do not create new label values
    assert 'onboarding_workflow_transitions_total{event="SUBMIT",to_state="SUBMITTED"}' in body
    assert "onboarding_queue_jobs" in body and "onboarding_workers_online" in body
    assert "example.com" not in body  # counts and timings only, no request content


async def test_metrics_can_be_disabled(settings: Settings) -> None:
    app = create_app(
        settings.model_copy(update={"metrics_enabled": False}), jwks_source=StaticJwksSource()
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/metrics")).status_code == 404
    await app.state.db.dispose()


async def test_request_log_has_actor_workflow_and_ticket(
    client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    subject, alice = _person()
    workflow_id = await _submit(client, alice)
    capsys.readouterr()
    ticket = (await client.get(f"{WORKFLOWS}/{workflow_id}", headers=alice)).json()["ticket"]

    lines = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")
    ]
    request_log = next(entry for entry in lines if entry.get("event") == "http_request")
    assert request_log["actor_sub"] == subject
    assert request_log["workflow_id"] == workflow_id
    assert request_log["ticket"] == ticket


async def test_security_headers(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Cache-Control"] == "no-store"


async def test_rate_limit_on_changes(limited: httpx.AsyncClient) -> None:
    alice = user_headers(f"rl-{uuid.uuid4().hex[:6]}", Role.REQUESTER)
    statuses = []
    for _ in range(4):
        response = await limited.post(
            WORKFLOWS, json=valid_request(), headers={**alice, "Idempotency-Key": new_key()}
        )
        statuses.append(response.status_code)
    assert statuses[3] == 429
    error = response.json()["error"]
    assert error["code"] in {"rate_limited", "too_many_open_requests"}


async def test_rate_limit_returns_retry_after(limited: httpx.AsyncClient) -> None:
    reviewer = user_headers(f"rl-{uuid.uuid4().hex[:6]}", Role.REVIEWER_IAM_ENGINEERING)
    last: Any = None
    for _ in range(4):  # cancels of unknown workflows still count as change attempts
        last = await limited.post(
            f"{WORKFLOWS}/{uuid.uuid4()}/cancel",
            json={"expected_version": 1},
            headers={**reviewer, "Idempotency-Key": new_key()},
        )
    assert last.status_code == 429
    assert last.json()["error"]["code"] == "rate_limited"
    assert int(last.headers["Retry-After"]) > 0


async def test_open_request_cap(limited: httpx.AsyncClient) -> None:
    alice = user_headers(f"cap-{uuid.uuid4().hex[:6]}", Role.REQUESTER)

    async def submit() -> httpx.Response:
        return await limited.post(
            WORKFLOWS, json=valid_request(), headers={**alice, "Idempotency-Key": new_key()}
        )

    first, second, third = await submit(), await submit(), await submit()
    assert (first.status_code, second.status_code) == (201, 201)
    assert third.status_code == 429
    assert third.json()["error"]["code"] == "too_many_open_requests"


async def test_worker_metrics_and_liveness_file(
    client: httpx.AsyncClient, db: Database, tmp_path: Path
) -> None:
    def runs(stage: str, outcome: str) -> float:
        value = REGISTRY.get_sample_value(
            "onboarding_pipeline_stage_runs_total", {"stage": stage, "outcome": outcome}
        )
        return value or 0.0

    before = runs("validation", "VALIDATION_PASSED")
    _, alice = _person()
    await _submit(client, alice)
    await _drain(_worker(db))
    assert runs("validation", "VALIDATION_PASSED") == before + 1
    assert (
        REGISTRY.get_sample_value(
            "onboarding_ai_steps_total", {"step": "planning", "status": "succeeded"}
        )
        or 0
    ) >= 1

    from app.orchestration.worker import Worker

    alive = tmp_path / "alive"
    template = _worker(db)
    worker = Worker(
        db,
        template._validation,  # noqa: SLF001 - reuse the test services
        template._analysis,  # noqa: SLF001
        template._verifier,  # noqa: SLF001
        lease_seconds=60,
        liveness_file=str(alive),
    )
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_forever(stop, poll_seconds=0.05))
    await asyncio.sleep(0.3)
    stop.set()
    await task
    assert alive.exists()
