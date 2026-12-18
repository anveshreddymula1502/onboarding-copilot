from typing import Annotated

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.actor import Actor
from app.auth.tokens import TokenVerifier
from app.errors import Unauthenticated

_bearer = HTTPBearer(auto_error=False, description="OIDC access token from the configured issuer")


async def get_actor(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Actor:
    if credentials is None:
        raise Unauthenticated("Missing bearer token")
    verifier: TokenVerifier = request.app.state.token_verifier
    actor = await verifier.verify(credentials.credentials)
    structlog.contextvars.bind_contextvars(actor_sub=actor.subject)
    request.state.actor_sub = actor.subject  # read by the request-log middleware
    return actor
