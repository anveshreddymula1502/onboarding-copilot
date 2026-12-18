from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Severity(StrEnum):
    BLOCK = "block"
    REVIEW = "review"
    INFO = "info"


class Team(StrEnum):
    IAM_ENGINEERING = "iam-engineering"
    IAM_SECURITY = "iam-security"
    CUSTOMER_IDENTITY = "customer-identity"


class Finding(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    severity: Severity
    field: str | None
    message: str


class ApprovalRequirement(BaseModel):
    model_config = ConfigDict(frozen=True)

    team: Team
    source_rules: tuple[str, ...]


def block(rule_id: str, field: str | None, message: str) -> Finding:
    return Finding(rule_id=rule_id, severity=Severity.BLOCK, field=field, message=message)


def review(rule_id: str, field: str | None, message: str) -> Finding:
    return Finding(rule_id=rule_id, severity=Severity.REVIEW, field=field, message=message)
