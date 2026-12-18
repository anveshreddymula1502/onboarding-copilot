import re
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar

import structlog
from fastapi import Request, Response

CORRELATION_HEADER = "X-Correlation-ID"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)

log = structlog.get_logger(__name__)


def get_correlation_id() -> str | None:
    return _correlation_id.get()


async def correlation_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Accept a well-formed inbound correlation ID or mint one; echo it and bind it to logs."""
    inbound = request.headers.get(CORRELATION_HEADER)
    correlation_id = inbound if inbound and _VALID_ID.match(inbound) else str(uuid.uuid4())
    token = _correlation_id.set(correlation_id)
    structlog.contextvars.bind_contextvars(correlation_id=correlation_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
        response.headers[CORRELATION_HEADER] = correlation_id
        log.info(
            "http_request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return response
    finally:
        structlog.contextvars.unbind_contextvars("correlation_id")
        _correlation_id.reset(token)
