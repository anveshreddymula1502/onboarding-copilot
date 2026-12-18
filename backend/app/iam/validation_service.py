"""IAM Validation Service: deterministic validation of a request (or, from Phase 4, a
request with AI-proposed settings applied) against policy and the IAM adapter.

Fail-closed: an adapter error never yields PASSED. Blocking findings from checks that did
complete still yield BLOCKED (a stricter outcome than INCOMPLETE).
"""

import asyncio
from collections.abc import Awaitable, Callable
from enum import StrEnum

import structlog
from pydantic import BaseModel, ConfigDict

from app.iam.adapter import IAMAdapter, IAMError, IAMErrorKind, IAMInternalError, IAMTimeout
from app.policy.approvals import required_approvals
from app.policy.config import PolicyConfig
from app.policy.findings import ApprovalRequirement, Finding, Severity, block
from app.policy.rules import evaluate_static
from app.workflows.schemas import (
    DataClassification,
    Environment,
    OnboardingRequest,
    UserPopulation,
)

log = structlog.get_logger(__name__)

_ADAPTER_RULES = ("REALM-001", "REALM-003", "TREE-001", "TREE-002", "CLIENT-001")


class ValidationStatus(StrEnum):
    PASSED = "passed"
    BLOCKED = "blocked"
    INCOMPLETE = "incomplete"


class IncompleteCheck(BaseModel):
    model_config = ConfigDict(frozen=True)

    operation: str
    error_kind: IAMErrorKind
    rule_ids: tuple[str, ...]


class ValidationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: ValidationStatus
    findings: list[Finding]
    incomplete_checks: list[IncompleteCheck]
    required_approvals: list[ApprovalRequirement]
    policy_version: str
    iam_adapter: str

    @property
    def blocking_rule_ids(self) -> list[str]:
        return sorted({f.rule_id for f in self.findings if f.severity is Severity.BLOCK})


class _Incomplete(Exception):
    def __init__(self, check: IncompleteCheck) -> None:
        self.check = check


class IAMValidationService:
    def __init__(
        self,
        adapter: IAMAdapter,
        policy: PolicyConfig,
        *,
        timeout_seconds: float,
        max_retries: int,
        backoff_seconds: float = 0.2,
    ) -> None:
        self._adapter = adapter
        self._policy = policy
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._backoff = backoff_seconds

    async def validate(self, req: OnboardingRequest) -> ValidationResult:
        findings = evaluate_static(req, self._policy)
        incomplete: list[IncompleteCheck] = []
        if not any(f.rule_id == "REALM-002" for f in findings):
            try:
                await self._adapter_checks(req, findings)  # appends; partial results are kept
            except _Incomplete as exc:
                incomplete.append(exc.check)

        if any(f.severity is Severity.BLOCK for f in findings):
            status = ValidationStatus.BLOCKED
        elif incomplete:
            status = ValidationStatus.INCOMPLETE
        else:
            status = ValidationStatus.PASSED
        return ValidationResult(
            status=status,
            findings=findings,
            incomplete_checks=incomplete,
            required_approvals=required_approvals(req, self._policy),
            policy_version=self._policy.version,
            iam_adapter=self._adapter.name,
        )

    async def _adapter_checks(self, req: OnboardingRequest, findings: list[Finding]) -> None:
        realm = await self._call("get_realm", lambda: self._adapter.get_realm(req.realm))
        if realm is None:
            findings.append(block("REALM-001", "realm", f"realm {req.realm!r} does not exist"))
            return
        if realm.population is not req.user_population:
            findings.append(
                block(
                    "REALM-003",
                    "user_population",
                    f"realm {realm.name!r} is for {realm.population} users",
                )
            )

        trees = {
            t.name: t
            for t in await self._call("list_trees", lambda: self._adapter.list_trees(realm.name))
        }
        tree = trees.get(req.authentication_tree)
        if tree is None:
            findings.append(
                block(
                    "TREE-001",
                    "authentication_tree",
                    f"tree {req.authentication_tree!r} does not exist in realm {realm.name!r}",
                )
            )
        elif _mfa_required(req) and not tree.mfa:
            findings.append(
                block(
                    "TREE-002",
                    "authentication_tree",
                    f"tree {tree.name!r} does not enforce MFA, which this request requires",
                )
            )

        if await self._call(
            "client_exists", lambda: self._adapter.client_exists(realm.name, req.client_id)
        ):
            findings.append(
                block(
                    "CLIENT-001",
                    "client_id",
                    f"client {req.client_id!r} already exists in realm {realm.name!r}",
                )
            )

    async def _call[T](self, operation: str, call: Callable[[], Awaitable[T]]) -> T:
        attempt = 0
        while True:
            try:
                return await asyncio.wait_for(call(), timeout=self._timeout)
            except TimeoutError:
                error: IAMError = IAMTimeout(f"{operation} exceeded {self._timeout}s")
            except IAMError as exc:
                error = exc
            except Exception as exc:  # unexpected adapter bug: fail closed, never pass
                log.exception("iam_adapter_unexpected_error", operation=operation)
                error = IAMInternalError(f"{operation}: {type(exc).__name__}")
            if not error.retryable or attempt >= self._max_retries:
                log.warning(
                    "iam_check_incomplete",
                    operation=operation,
                    error_kind=error.kind,
                    attempts=attempt + 1,
                )
                raise _Incomplete(
                    IncompleteCheck(
                        operation=operation, error_kind=error.kind, rule_ids=_ADAPTER_RULES
                    )
                )
            attempt += 1
            await asyncio.sleep(self._backoff * 2 ** (attempt - 1))


def _mfa_required(req: OnboardingRequest) -> bool:
    return (
        req.environment is Environment.PROD and req.user_population is UserPopulation.WORKFORCE
    ) or req.data_classification in (DataClassification.CONFIDENTIAL, DataClassification.RESTRICTED)
