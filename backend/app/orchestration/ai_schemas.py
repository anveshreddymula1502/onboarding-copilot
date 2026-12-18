"""Schemas that AI step outputs must satisfy (docs/request-schema.md §4).

Output that does not validate is recorded as ``invalid_output`` and sent to human review.
It is never repaired. Length limits bound what a model can make us store and display.
"""

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.policy.findings import Team

ShortText = Annotated[str, Field(min_length=1, max_length=300)]
LongText = Annotated[str, Field(min_length=1, max_length=2000)]
ChunkId = Annotated[str, Field(min_length=1, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Claim(_Strict):
    text: LongText
    citations: Annotated[list[ChunkId], Field(min_length=1, max_length=10)]


class KnowledgeOutput(_Strict):
    abstained: bool
    abstain_reason: Literal["insufficient_evidence", "conflicting_evidence"] | None = None
    claims: Annotated[list[Claim], Field(max_length=30)] = []


class TaskCategory(StrEnum):
    CLIENT_REGISTRATION = "client_registration"
    REDIRECT_CONFIG = "redirect_config"
    SCOPE_CONFIG = "scope_config"
    AUTH_TREE = "auth_tree"
    SECRETS = "secrets"
    TESTING = "testing"
    REVIEW = "review"


class PlanTask(_Strict):
    id: Annotated[str, Field(pattern=r"^[a-z0-9-]{1,40}$")]
    title: ShortText
    description: LongText
    category: TaskCategory
    citations: Annotated[list[ChunkId], Field(max_length=10)] = []
    is_proposal: bool


class ProposedSetting(_Strict):
    field: Annotated[str, Field(min_length=1, max_length=64)]
    value: Any
    rationale: LongText
    citations: Annotated[list[ChunkId], Field(max_length=10)] = []


class PlanningOutput(_Strict):
    tasks: Annotated[list[PlanTask], Field(min_length=1, max_length=30)]
    proposed_settings: Annotated[list[ProposedSetting], Field(max_length=10)] = []


class TeamProposal(_Strict):
    team: Team
    rationale: LongText
    citations: Annotated[list[ChunkId], Field(max_length=10)] = []


class RoutingOutput(_Strict):
    proposed_teams: Annotated[list[TeamProposal], Field(min_length=1, max_length=5)]
