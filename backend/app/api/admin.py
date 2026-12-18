from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from app.api.deps import ActorDep, SessionDep
from app.auth.actor import Role
from app.config import Settings
from app.errors import Forbidden
from app.metrics import service
from app.metrics.compute import MetricsReport, Prices

router = APIRouter(prefix="/admin", tags=["ai operations"])

DASHBOARD_ROLES = frozenset({Role.ADMIN, Role.OPERATOR, Role.AUDITOR})


@router.get("/metrics", response_model=MetricsReport)
async def metrics(
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    window: Annotated[Literal["1h", "24h", "7d", "30d", "all"], Query()] = "24h",
) -> MetricsReport:
    """AI operations metrics: agent health and stats, quality proxies, retrieval, human
    oversight, workflow outcomes, queue and workers. Aggregates only; no request content."""
    if not actor.roles & DASHBOARD_ROLES:
        raise Forbidden("The AI operations dashboard is for admins, operators and auditors")
    settings: Settings = request.app.state.settings
    prices = Prices(
        per_1k_input_usd=settings.model_cost_per_1k_input_usd,
        per_1k_output_usd=settings.model_cost_per_1k_output_usd,
    )
    return await service.collect(session, window, prices)
