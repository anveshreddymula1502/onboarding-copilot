"""Model provider interface. Providers return raw text; callers validate it themselves."""

from dataclasses import dataclass
from typing import Any, Protocol


class ModelError(Exception):
    retryable = False


class ModelUnavailable(ModelError):
    retryable = True


class ModelTimeout(ModelError):
    retryable = True


@dataclass(frozen=True)
class ModelRequest:
    step: str
    system: str
    user: str
    response_schema: dict[str, Any]


@dataclass(frozen=True)
class ModelResponse:
    text: str
    provider: str
    model: str


class ModelProvider(Protocol):
    name: str
    model: str

    async def complete(self, request: ModelRequest) -> ModelResponse: ...
