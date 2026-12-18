"""Mock IAM adapter with the synthetic catalogue (docs/request-schema.md §2) and fault
injection for tests, demos and evaluation. Not a model of PingAM's API."""

import asyncio
from enum import StrEnum

from app.iam.adapter import AuthTree, IAMInternalError, IAMTimeout, IAMUnavailable, Realm
from app.workflows.schemas import UserPopulation


class Fault(StrEnum):
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"  # raises IAMTimeout immediately
    INTERNAL_ERROR = "internal_error"
    HANG = "hang"  # never returns; exercises the caller's own timeout


OPERATIONS = ("get_realm", "list_trees", "client_exists")

REALMS = {
    "workforce": Realm("workforce", UserPopulation.WORKFORCE),
    "customer": Realm("customer", UserPopulation.CUSTOMER),
    "root": Realm("root", UserPopulation.WORKFORCE),
}
TREES = {
    "workforce": [AuthTree("WorkforceSSO", mfa=False), AuthTree("WorkforceMFA", mfa=True)],
    "customer": [AuthTree("CustomerLogin", mfa=False), AuthTree("CustomerMFA", mfa=True)],
    "root": [],
}
EXISTING_CLIENTS = {
    "workforce": {"hr-portal", "expenses-app"},
    "customer": {"customer-portal"},
}


class MockIAMAdapter:
    name = "mock"

    def __init__(self, faults: dict[str, Fault] | None = None) -> None:
        unknown = set(faults or {}) - set(OPERATIONS)
        if unknown:
            raise ValueError(f"Unknown mock IAM operations: {sorted(unknown)}")
        self.faults: dict[str, Fault] = dict(faults or {})
        self.calls: list[str] = []

    async def _call(self, operation: str) -> None:
        self.calls.append(operation)
        match self.faults.get(operation):
            case Fault.UNAVAILABLE:
                raise IAMUnavailable(f"mock: {operation} unavailable")
            case Fault.TIMEOUT:
                raise IAMTimeout(f"mock: {operation} timed out")
            case Fault.INTERNAL_ERROR:
                raise IAMInternalError(f"mock: {operation} failed")
            case Fault.HANG:
                await asyncio.Event().wait()

    async def get_realm(self, realm: str) -> Realm | None:
        await self._call("get_realm")
        return REALMS.get(realm)

    async def list_trees(self, realm: str) -> list[AuthTree]:
        await self._call("list_trees")
        return list(TREES.get(realm, []))

    async def client_exists(self, realm: str, client_id: str) -> bool:
        await self._call("client_exists")
        return client_id in EXISTING_CLIENTS.get(realm, set())
