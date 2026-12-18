import re
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar

import structlog
from fastapi import Request, Response

from app.observability import metrics

CORRELATION_HEADER = "X-Correlation-ID"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)

log = structlog.get_logger(__name__)


def get_correlation_id() -> str | None:
    return _correlation_id.get()


async def correlation_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Correlation ID, one structured log line and metrics per request.

    The log line carries who (``actor_sub``, set by authentication) and what (``workflow_id``
    from the path, ``ticket`` when an endpoint returned a workflow), so a ticket number,
    user or workflow can be searched in the logs.
    """
    inbound = request.headers.get(CORRELATION_HEADER)
    correlation_id = inbound if inbound and _VALID_ID.match(inbound) else str(uuid.uuid4())
    token = _correlation_id.set(correlation_id)
    structlog.contextvars.bind_contextvars(correlation_id=correlation_id)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers[CORRELATION_HEADER] = correlation_id
        return response
    finally:
        elapsed = time.perf_counter() - started
        path_match = metrics.WORKFLOW_PATH.match(request.url.path)
        log.info(
            "http_request",
            method=request.method,
            path=request.url.path,
            status=status,
            duration_ms=round(elapsed * 1000, 1),
            actor_sub=getattr(request.state, "actor_sub", None),
            workflow_id=path_match["id"] if path_match else None,
            ticket=getattr(request.state, "ticket", None),
        )
        route = metrics.route_label(request.url.path, request.app.state.known_routes)
        metrics.HTTP_REQUESTS.labels(request.method, route, str(status)).inc()
        metrics.HTTP_LATENCY.labels(request.method, route).observe(elapsed)
        structlog.contextvars.clear_contextvars()
        _correlation_id.reset(token)
