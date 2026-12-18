"""AI operations dashboard API: access control, live worker status, and that pipeline
activity is reflected in the metrics."""

import uuid

import httpx
import pytest

from app.auth.actor import Role
from app.orchestration.fake_llm import FakeFault
from app.persistence.db import Database
from tests.factories import user_headers
from tests.integration.pipeline_helpers import (  # noqa: F401 - quiet_queue is a fixture
    _drain,
    _person,
    _submit,
    _worker,
    quiet_queue,
)

pytestmark = pytest.mark.usefixtures("quiet_queue")
METRICS = "/api/v1/admin/metrics"


def _admin() -> dict[str, str]:
    return user_headers(f"admin-{uuid.uuid4().hex[:6]}", Role.ADMIN)


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OPERATOR, Role.AUDITOR])
async def test_dashboard_roles_allowed(client: httpx.AsyncClient, role: Role) -> None:
    response = await client.get(METRICS, headers=user_headers("viewer", role))
    assert response.status_code == 200
    assert {a["key"] for a in response.json()["agents"]} == {
        "validation",
        "knowledge",
        "planning",
        "routing",
        "verification",
        "final_check",
    }


@pytest.mark.parametrize("role", [Role.REQUESTER, Role.REVIEWER_IAM_ENGINEERING])
async def test_other_roles_forbidden(client: httpx.AsyncClient, role: Role) -> None:
    response = await client.get(METRICS, headers=user_headers("someone", role))
    assert response.status_code == 403


async def test_unknown_window_rejected(client: httpx.AsyncClient) -> None:
    response = await client.get(METRICS, params={"window": "1y"}, headers=_admin())
    assert response.status_code == 422


async def test_admin_can_view_but_not_submit(client: httpx.AsyncClient) -> None:
    from tests.factories import new_key, valid_request

    admin = _admin()
    assert (await client.get("/api/v1/workflows", headers=admin)).status_code == 200
    response = await client.post(
        "/api/v1/workflows", json=valid_request(), headers={**admin, "Idempotency-Key": new_key()}
    )
    assert response.status_code == 403


async def test_pipeline_activity_and_faults_show_up(
    client: httpx.AsyncClient, db: Database
) -> None:
    async def snapshot() -> dict[str, object]:
        body = (await client.get(METRICS, params={"window": "1h"}, headers=_admin())).json()
        return {a["key"]: a for a in body["agents"]} | {"quality": body["quality"]}

    before = await snapshot()
    _, alice = _person()
    await _submit(client, alice)
    await _drain(_worker(db))
    await _submit(client, alice)
    await _drain(_worker(db, model_faults={"knowledge": FakeFault.CITE_UNRETRIEVED}))
    after = await snapshot()

    def runs(key: str, snap: dict[str, object]) -> int:
        return int(snap[key]["runs"])  # type: ignore[index]

    for key in ("validation", "knowledge", "planning", "routing", "verification"):
        assert runs(key, after) == runs(key, before) + 2, key
    findings_before = before["quality"]["findings_by_rule"].get("VER-001", 0)  # type: ignore[index]
    assert after["quality"]["findings_by_rule"]["VER-001"] == findings_before + 1  # type: ignore[index]
    planning = after["planning"]
    assert planning["model"] == "fake-model-v1" and planning["est_input_tokens"] > 0  # type: ignore[index]


async def test_worker_heartbeat_reports_online_then_stopped(
    client: httpx.AsyncClient, db: Database
) -> None:
    worker = _worker(db)
    await worker.heartbeat()
    workers = (await client.get(METRICS, headers=_admin())).json()["workers"]
    mine = next(w for w in workers if w["worker_id"] == worker.worker_id)
    assert mine["status"] == "online"
    assert mine["info"]["jobs_done"] == 0

    await worker.heartbeat("stopped")
    workers = (await client.get(METRICS, headers=_admin())).json()["workers"]
    assert next(w for w in workers if w["worker_id"] == worker.worker_id)["status"] == "stopped"
