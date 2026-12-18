"""Application errors and their mapping to the structured error response.

Every error response has the shape::

    {"error": {"code": str, "message": str, "details": object | null, "correlation_id": str}}
"""

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.observability import metrics
from app.observability.correlation import get_correlation_id

log = structlog.get_logger(__name__)


class AppError(Exception):
    status_code = 500
    code = "internal_error"
    headers: dict[str, str] | None = None

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class Unauthenticated(AppError):
    status_code = 401
    code = "unauthenticated"
    headers = {"WWW-Authenticate": "Bearer"}


class InvalidToken(Unauthenticated):
    """The client sees a generic message; ``reason`` is only logged."""

    code = "invalid_token"
    headers = {"WWW-Authenticate": 'Bearer error="invalid_token"'}

    def __init__(self, reason: str) -> None:
        super().__init__("Invalid or expired access token")
        self.reason = reason


class AuthUnavailable(AppError):
    status_code = 503
    code = "auth_unavailable"


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"


class NotFound(AppError):
    status_code = 404
    code = "not_found"


class InvalidTransition(AppError):
    status_code = 409
    code = "invalid_transition"


class VersionConflict(AppError):
    status_code = 409
    code = "version_conflict"


class ReasonRequired(AppError):
    status_code = 422
    code = "reason_required"


class IdempotencyKeyReused(AppError):
    status_code = 422
    code = "idempotency_key_reused"


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = {
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "correlation_id": get_correlation_id(),
        }
    }
    return JSONResponse(body, status_code=status_code, headers=headers)


def _sanitize_validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    # Drop the echoed "input" so request contents (possibly sensitive) are not reflected.
    return [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg"), "type": err.get("type")}
        for err in exc.errors()
    ]


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        if isinstance(exc, Unauthenticated | Forbidden | AuthUnavailable):
            metrics.AUTH_FAILURES.labels(exc.code).inc()
            log.warning(
                "auth_failure",
                code=exc.code,
                reason=getattr(exc, "reason", exc.message),
                method=request.method,
                path=request.url.path,
            )
        return error_response(exc.status_code, exc.code, exc.message, exc.details, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(
            422,
            "validation_error",
            "Request validation failed",
            _sanitize_validation_errors(exc),
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error", error_type=type(exc).__name__)
        return error_response(500, "internal_error", "Internal server error")


class DecisionNotAllowed(AppError):
    status_code = 409
    code = "decision_not_allowed"


class RateLimited(AppError):
    status_code = 429
    code = "rate_limited"

    def __init__(self, message: str, retry_after_seconds: int) -> None:
        super().__init__(message, details={"retry_after_seconds": retry_after_seconds})
        self.headers = {"Retry-After": str(retry_after_seconds)}


class TooManyOpenRequests(AppError):
    status_code = 429
    code = "too_many_open_requests"
