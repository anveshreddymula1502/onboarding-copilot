from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.actor import Actor
from app.auth.dependencies import get_actor
from app.errors import Forbidden
from app.persistence import idempotency
from app.persistence.db import Database


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    db: Database = request.app.state.db
    async with db.session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]
ActorDep = Annotated[Actor, Depends(get_actor)]
IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        pattern=r"^[A-Za-z0-9_-]{8,128}$",
        description="Client-generated key; replaying it with the same body returns the "
        "original response.",
    ),
]

REPLAY_HEADER = "Idempotent-Replayed"


async def run_idempotent(
    *,
    session: AsyncSession,
    actor: Actor,
    key: str,
    request: Request,
    body: BaseModel,
    status_code: int,
    operation: Callable[[], Awaitable[BaseModel]],
    on_forbidden: Callable[[Forbidden], Awaitable[None]] | None = None,
) -> JSONResponse:
    """Run a state-changing ``operation`` at most once per (actor, key), in one transaction.

    If the operation is forbidden, its transaction is rolled back and ``on_forbidden`` runs
    in a fresh transaction (to audit the denial) before the error propagates.
    """
    request.app.state.rate_limiter.check(actor.subject)
    fingerprint = idempotency.request_fingerprint(
        request.method, request.url.path, body.model_dump(mode="json")
    )
    try:
        async with session.begin():
            stored = await idempotency.claim(
                session, actor_sub=actor.subject, key=key, fingerprint=fingerprint
            )
            if stored is not None:
                return JSONResponse(
                    stored.body, status_code=stored.status_code, headers={REPLAY_HEADER: "true"}
                )
            payload = (await operation()).model_dump(mode="json")
            await idempotency.complete(
                session, actor_sub=actor.subject, key=key, status_code=status_code, body=payload
            )
    except Forbidden as exc:
        if on_forbidden is not None:
            async with session.begin():
                await on_forbidden(exc)
        raise
    if isinstance(payload, dict) and "ticket" in payload:
        request.state.ticket = payload["ticket"]
    return JSONResponse(payload, status_code=status_code)
