"""Verifier: every finding rule, and that AI output can never change required approvers."""

import copy
from pathlib import Path
from typing import Any

import pytest

from app.iam.mock import Fault, MockIAMAdapter
from app.iam.validation_service import IAMValidationService
from app.orchestration.analysis import AnalysisService
from app.orchestration.fake_llm import FakeModelProvider
from app.orchestration.verification import VerificationStatus, Verifier
from app.policy.config import DEFAULT_POLICY
from app.policy.findings import Team
from app.retrieval.corpus import load_corpus
from app.retrieval.retriever import BM25Retriever
from app.workflows.schemas import OnboardingRequest
from tests.factories import valid_request

RETRIEVER = BM25Retriever(load_corpus(Path(__file__).resolve().parents[2] / "corpus"))
REQ = OnboardingRequest.model_validate(valid_request())


def _verifier(faults: dict[str, Fault] | None = None) -> Verifier:
    validation = IAMValidationService(
        MockIAMAdapter(faults), DEFAULT_POLICY, timeout_seconds=0.05, max_retries=0
    )
    return Verifier(validation, DEFAULT_POLICY)


async def _steps(req: OnboardingRequest = REQ) -> dict[str, dict[str, Any]]:
    service = AnalysisService(
        RETRIEVER, FakeModelProvider(), top_k_per_topic=2, timeout_seconds=1, max_retries=0
    )
    result = await service.analyze(req)
    return {s.step: {"status": s.status, "output": s.output} for s in result.steps}


async def test_clean_analysis_verifies() -> None:
    result = await _verifier().verify(REQ, await _steps())
    assert result.status is VerificationStatus.VERIFIED
    assert result.findings == []


def _model_output(steps: dict[str, dict[str, Any]], step: str) -> dict[str, Any]:
    output: dict[str, Any] = steps[step]["output"]["model_output"]
    return output


@pytest.mark.parametrize(
    ("mutate", "rule"),
    [
        (
            lambda s: _model_output(s, "knowledge")["claims"][0]["citations"].append("made-up@1#1"),
            "VER-001",
        ),
        (
            lambda s: _model_output(s, "routing")["proposed_teams"][0]["citations"].append(
                "made-up@1#1"
            ),
            "VER-001",
        ),
        (
            lambda s: _model_output(s, "planning")["tasks"].append(
                {
                    "id": "x",
                    "title": "t",
                    "description": "d",
                    "category": "testing",
                    "citations": [],
                    "is_proposal": False,
                }
            ),
            "VER-002",
        ),
        (
            lambda s: _model_output(s, "planning")["proposed_settings"].append(
                {"field": "admin", "value": True, "rationale": "r", "citations": []}
            ),
            "VER-003",
        ),
        (
            lambda s: _model_output(s, "planning")["proposed_settings"].append(
                {"field": "grant_types", "value": ["implicit"], "rationale": "r", "citations": []}
            ),
            "VER-003",
        ),
        (
            lambda s: _model_output(s, "planning")["proposed_settings"].append(
                {
                    "field": "redirect_uris",
                    "value": ["http://evil.com/cb"],
                    "rationale": "r",
                    "citations": [],
                }
            ),
            "VER-004",
        ),
        (lambda s: s.pop("routing"), "VER-005"),
        (lambda s: s["planning"].update(status="invalid_output"), "VER-005"),
    ],
)
async def test_findings(mutate: Any, rule: str) -> None:
    steps = copy.deepcopy(await _steps())
    mutate(steps)
    result = await _verifier().verify(REQ, steps)
    assert result.status is VerificationStatus.FINDINGS
    assert rule in {f.rule_id for f in result.findings}


async def test_valid_proposed_setting_passes_but_is_not_applied() -> None:
    steps = copy.deepcopy(await _steps())
    _model_output(steps, "planning")["proposed_settings"].append(
        {"field": "display_name", "value": "Payroll", "rationale": "Shorter.", "citations": []}
    )
    result = await _verifier().verify(REQ, steps)
    assert result.status is VerificationStatus.VERIFIED
    assert REQ.display_name == "Payroll Portal"


async def test_iam_outage_while_checking_proposals_is_incomplete() -> None:
    steps = copy.deepcopy(await _steps())
    _model_output(steps, "planning")["proposed_settings"].append(
        {"field": "display_name", "value": "Payroll", "rationale": "Shorter.", "citations": []}
    )
    result = await _verifier({"get_realm": Fault.UNAVAILABLE}).verify(REQ, steps)
    assert result.status is VerificationStatus.INCOMPLETE


async def test_ai_cannot_remove_required_teams_and_extras_are_advisory() -> None:
    prod = OnboardingRequest.model_validate(
        valid_request(environment="prod", authentication_tree="WorkforceMFA")
    )
    steps = copy.deepcopy(await _steps(prod))
    _model_output(steps, "routing")["proposed_teams"] = [
        {"team": "iam-engineering", "rationale": "only us", "citations": []},
        {"team": "customer-identity", "rationale": "extra", "citations": []},
    ]
    result = await _verifier().verify(prod, steps)
    assert {a.team for a in result.required_approvals} == {Team.IAM_ENGINEERING, Team.IAM_SECURITY}
    assert result.advisory_teams == [Team.CUSTOMER_IDENTITY]
