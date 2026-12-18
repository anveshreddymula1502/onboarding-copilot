from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

SYSTEM_PREFIX = "system:"


class Role(StrEnum):
    REQUESTER = "requester"
    REVIEWER_IAM_ENGINEERING = "reviewer:iam-engineering"
    REVIEWER_IAM_SECURITY = "reviewer:iam-security"
    REVIEWER_CUSTOMER_IDENTITY = "reviewer:customer-identity"
    OPERATOR = "operator"
    AUDITOR = "auditor"
    ADMIN = "admin"  # business/platform oversight: read-only, sees AI operations


REVIEWER_ROLES: frozenset[Role] = frozenset(
    {Role.REVIEWER_IAM_ENGINEERING, Role.REVIEWER_IAM_SECURITY, Role.REVIEWER_CUSTOMER_IDENTITY}
)


@dataclass(frozen=True)
class Actor:
    """Who is performing an action. System actors are created only by trusted backend code."""

    subject: str
    roles: frozenset[Role] = field(default_factory=frozenset)
    is_system: bool = False

    def __post_init__(self) -> None:
        if self.is_system != self.subject.startswith(SYSTEM_PREFIX):
            raise ValueError(f"Subjects starting with {SYSTEM_PREFIX!r} are reserved for system")

    @classmethod
    def system(cls, component: str) -> "Actor":
        return cls(subject=f"{SYSTEM_PREFIX}{component}", is_system=True)

    @property
    def kind(self) -> Literal["system", "user"]:
        return "system" if self.is_system else "user"
