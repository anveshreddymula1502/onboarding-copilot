from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.errors import error_response
from app.persistence.db import Database

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", response_model=None)
async def ready(request: Request) -> dict[str, str] | JSONResponse:
    db: Database = request.app.state.db
    if not await db.ping():
        return error_response(503, "dependency_unavailable", "Database is not reachable")
    return {"status": "ok"}
