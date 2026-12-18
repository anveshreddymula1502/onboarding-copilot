"""Required approvers (APR-001..APR-004). Deterministic: model output never changes this set."""

from app.policy.config import PolicyConfig
from app.policy.findings import ApprovalRequirement, Team
from app.workflows.schemas import DataClassification, Environment, OnboardingRequest, UserPopulation


def required_approvals(req: OnboardingRequest, cfg: PolicyConfig) -> list[ApprovalRequirement]:
    sources: dict[Team, list[str]] = {Team.IAM_ENGINEERING: ["APR-001"]}
    security_scope = any(
        cfg.scopes[s].requires_security_review for s in req.scopes if s in cfg.scopes
    )
    if req.environment is Environment.PROD:
        sources.setdefault(Team.IAM_SECURITY, []).append("APR-002")
    if req.data_classification is DataClassification.RESTRICTED or security_scope:
        sources.setdefault(Team.IAM_SECURITY, []).append("APR-003")
    if req.user_population is UserPopulation.CUSTOMER:
        sources.setdefault(Team.CUSTOMER_IDENTITY, []).append("APR-004")
    return [
        ApprovalRequirement(team=team, source_rules=tuple(rules)) for team, rules in sources.items()
    ]
