"""Verification stage: deterministic checks between AI output and human approval.

- VER-001: every citation refers to a chunk that was actually retrieved for this request.
- VER-002: a task without citations must be marked ``is_proposal``.
- VER-003: proposed settings must name real request fields and produce a schema-valid
  request.
- VER-004: the request with proposed settings applied must pass the full policy and IAM
  validation. Settings are never applied; the requester must submit a new revision.
- VER-005: every analysis step result must be present and successful.

Required approvers are recomputed from policy (APR rules). AI-suggested teams are kept
only as advisory extras and can never remove a required team.
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from app.iam.validation_service import IAMValidationService, IncompleteCheck, ValidationStatus
from app.policy.approvals import required_approvals
from app.policy.config import PolicyConfig
from app.policy.findings import ApprovalRequirement, Finding, Team, block
from app.workflows.schemas import OnboardingRequest

ANALYSIS_STEPS = ("knowledge", "planning", "routing")


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    FINDINGS = "findings"
    INCOMPLETE = "incomplete"


class VerificationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: VerificationStatus
    findings: list[Finding]
    incomplete_checks: list[IncompleteCheck]
    required_approvals: list[ApprovalRequirement]
    advisory_teams: list[Team]
    proposed_settings_blocking_rules: list[str]
    policy_version: str


class Verifier:
    def __init__(self, validation: IAMValidationService, policy: PolicyConfig) -> None:
        self._validation = validation
        self._policy = policy

    async def verify(
        self, req: OnboardingRequest, steps: dict[str, dict[str, Any]]
    ) -> VerificationResult:
        findings: list[Finding] = []
        incomplete: list[IncompleteCheck] = []
        blocking_rules: list[str] = []
        advisory: list[Team] = []

        missing = [s for s in ANALYSIS_STEPS if steps.get(s, {}).get("status") != "succeeded"]
        if missing:
            findings.append(
                block("VER-005", None, f"analysis steps missing or unsuccessful: {missing}")
            )
        else:
            knowledge = steps["knowledge"]["output"]
            planning = steps["planning"]["output"]["model_output"]
            routing = steps["routing"]["output"]["model_output"]
            retrieved = {e["chunk_id"] for e in knowledge["evidence"]}

            cited: list[tuple[str, list[str]]] = [
                (f"knowledge claim {i + 1}", c["citations"])
                for i, c in enumerate(knowledge["model_output"]["claims"])
            ]
            cited += [(f"task {t['id']!r}", t["citations"]) for t in planning["tasks"]]
            cited += [
                (f"setting {s['field']!r}", s["citations"]) for s in planning["proposed_settings"]
            ]
            cited += [(f"team {t['team']!r}", t["citations"]) for t in routing["proposed_teams"]]
            for where, citations in cited:
                if unknown := sorted(set(citations) - retrieved):
                    findings.append(
                        block("VER-001", None, f"{where} cites unretrieved evidence {unknown}")
                    )

            for task in planning["tasks"]:
                if not task["citations"] and not task["is_proposal"]:
                    findings.append(
                        block(
                            "VER-002",
                            None,
                            f"task {task['id']!r} has no citations but is not marked as a proposal",
                        )
                    )

            if planning["proposed_settings"]:
                result = await self._check_proposed_settings(
                    req, planning["proposed_settings"], findings
                )
                if result is not None:
                    blocking_rules, incomplete = result

            required_teams = {a.team for a in required_approvals(req, self._policy)}
            advisory = sorted({Team(t["team"]) for t in routing["proposed_teams"]} - required_teams)

        if findings:
            status = VerificationStatus.FINDINGS
        elif incomplete:
            status = VerificationStatus.INCOMPLETE
        else:
            status = VerificationStatus.VERIFIED
        return VerificationResult(
            status=status,
            findings=findings,
            incomplete_checks=incomplete,
            required_approvals=required_approvals(req, self._policy),
            advisory_teams=advisory,
            proposed_settings_blocking_rules=blocking_rules,
            policy_version=self._policy.version,
        )

    async def _check_proposed_settings(
        self, req: OnboardingRequest, settings: list[dict[str, Any]], findings: list[Finding]
    ) -> tuple[list[str], list[IncompleteCheck]] | None:
        merged = req.model_dump(mode="json")
        for setting in settings:
            if setting["field"] not in OnboardingRequest.model_fields:
                findings.append(
                    block(
                        "VER-003", None, f"proposed setting for unknown field {setting['field']!r}"
                    )
                )
                return None
            merged[setting["field"]] = setting["value"]
        try:
            proposed = OnboardingRequest.model_validate(merged)
        except ValidationError as exc:
            findings.append(
                block(
                    "VER-003",
                    None,
                    f"proposed settings produce an invalid request ({exc.error_count()} errors)",
                )
            )
            return None
        result = await self._validation.validate(proposed)
        if result.status is ValidationStatus.BLOCKED:
            findings.append(
                block("VER-004", None, f"proposed settings fail policy: {result.blocking_rule_ids}")
            )
        return result.blocking_rule_ids, list(result.incomplete_checks)
