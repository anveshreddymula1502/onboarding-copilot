"""Shared helpers for pipeline-level integration tests (worker + API)."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.auth.actor import Role
from app.iam.mock import MockIAMAdapter
from app.iam.validation_service import IAMValidationService
from app.orchestration.analysis import AnalysisService
from app.orchestration.fake_llm import FakeFault, FakeModelProvider
from app.orchestration.verification import Verifier
from app.orchestration.worker import Worker
from app.persistence.db import Database
from app.policy.config import DEFAULT_POLICY
from app.retrieval.corpus import load_corpus
from app.retrieval.retriever import BM25Retriever
from tests.factories import new_key, user_headers, valid_request

WORKFLOWS = "/api/v1/workflows"


@pytest.fixture
async def quiet_queue(db: Database) -> AsyncIterator[None]:
    """Other tests leave unprocessed jobs behind; park them so workers here only see ours."""
    async with db.session() as session, session.begin():
        await session.execute(
            text("UPDATE jobs SET status = 'done' WHERE status IN ('pending', 'running')")
        )
    yield


def _validation(adapter: MockIAMAdapter | None = None) -> IAMValidationService:
    return IAMValidationService(
        adapter or MockIAMAdapter(),
        DEFAULT_POLICY,
        timeout_seconds=0.1,
        max_retries=1,
        backoff_seconds=0,
    )


RETRIEVER = BM25Retriever(load_corpus(Path(__file__).resolve().parents[2] / "corpus"))


def _worker(
    db: Database,
    validation: IAMValidationService | None = None,
    model_faults: dict[str, FakeFault] | None = None,
) -> Worker:
    validation = validation or _validation()
    analysis = AnalysisService(
        RETRIEVER,
        FakeModelProvider(model_faults),
        top_k_per_topic=2,
        timeout_seconds=0.2,
        max_retries=1,
        backoff_seconds=0,
    )
    return Worker(
        db,
        validation,
        analysis,
        Verifier(validation, DEFAULT_POLICY),
        lease_seconds=60,
        retry_backoff_seconds=0,
    )


async def _drain(worker: Worker, limit: int = 20) -> int:
    for processed in range(limit):
        if not await worker.run_once():
            return processed
    raise AssertionError("queue did not drain")


def _person(role: Role = Role.REQUESTER) -> tuple[str, dict[str, str]]:
    subject = f"{role.value.replace(':', '-')}-{uuid.uuid4().hex[:8]}"
    return subject, user_headers(subject, role)


async def _submit(client: httpx.AsyncClient, headers: dict[str, str], **overrides: Any) -> str:
    response = await client.post(
        WORKFLOWS,
        json=valid_request(**overrides),
        headers={**headers, "Idempotency-Key": new_key()},
    )
    assert response.status_code == 201, response.text
    workflow_id: str = response.json()["id"]
    return workflow_id


async def _get(
    client: httpx.AsyncClient, headers: dict[str, str], workflow_id: str, part: str = ""
) -> Any:
    response = await client.get(f"{WORKFLOWS}/{workflow_id}{part}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _steps(
    client: httpx.AsyncClient, headers: dict[str, str], workflow_id: str
) -> dict[str, Any]:
    """Latest step result per step name."""
    return {st["step"]: st for st in await _get(client, headers, workflow_id, "/steps")}
