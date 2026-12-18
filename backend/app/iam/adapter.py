"""Read-only IAM adapter interface (docs/architecture.md §1, decision 2).

There is deliberately no create/update/delete operation: nothing in this system can
change IAM configuration. Implementations raise only the IAMError subclasses below.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from app.workflows.schemas import UserPopulation


class IAMErrorKind(StrEnum):
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    INTERNAL_ERROR = "internal_error"


class IAMError(Exception):
    kind: IAMErrorKind = IAMErrorKind.INTERNAL_ERROR
    retryable = False


class IAMUnavailable(IAMError):
    kind = IAMErrorKind.UNAVAILABLE
    retryable = True


class IAMTimeout(IAMError):
    kind = IAMErrorKind.TIMEOUT
    retryable = True


class IAMInternalError(IAMError):
    kind = IAMErrorKind.INTERNAL_ERROR


@dataclass(frozen=True)
class Realm:
    name: str
    population: UserPopulation


@dataclass(frozen=True)
class AuthTree:
    name: str
    mfa: bool


class IAMAdapter(Protocol):
    name: str

    async def get_realm(self, realm: str) -> Realm | None: ...

    async def list_trees(self, realm: str) -> list[AuthTree]: ...

    async def client_exists(self, realm: str, client_id: str) -> bool: ...
