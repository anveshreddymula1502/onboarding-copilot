"""Request and workflow schemas (docs/request-schema.md).

Only schema-level constraints live here: types, enums, lengths, formats. Cross-field and
environment-dependent rules belong to the policy engine (docs/policy-catalogue.md) so that
their findings are recorded on the workflow instead of rejecting the API call.
"""

import unicodedata
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.workflows.states import State


class Environment(StrEnum):
    DEV = "dev"
    STAGING = "staging"
    PROD = "prod"


class DataClassification(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class UserPopulation(StrEnum):
    WORKFORCE = "workforce"
    CUSTOMER = "customer"


class ApplicationType(StrEnum):
    WEB = "web"
    SPA = "spa"
    NATIVE = "native"
    SERVICE = "service"


class ClientType(StrEnum):
    CONFIDENTIAL = "confidential"
    PUBLIC = "public"


class GrantType(StrEnum):
    AUTHORIZATION_CODE = "authorization_code"
    REFRESH_TOKEN = "refresh_token"  # noqa: S105 - OAuth grant name, not a credential
    CLIENT_CREDENTIALS = "client_credentials"


class PkceMethod(StrEnum):
    S256 = "S256"


class TokenEndpointAuthMethod(StrEnum):
    CLIENT_SECRET_BASIC = "client_secret_basic"  # noqa: S105 - auth method name
    PRIVATE_KEY_JWT = "private_key_jwt"
    NONE = "none"


def _single_line(value: str) -> str:
    if any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("control characters are not allowed")
    return value


def _multi_line(value: str) -> str:
    if any(unicodedata.category(c).startswith("C") and c not in "\n\t" for c in value):
        raise ValueError("control characters other than newline and tab are not allowed")
    return value


def _unique[T](items: list[T]) -> list[T]:
    if len(set(items)) != len(items):
        raise ValueError("items must be unique")
    return items


ClientId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{2,62}[a-z0-9]$")]
Email = Annotated[str, StringConstraints(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
ScopeName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{0,63}$")]
Uri = Annotated[str, StringConstraints(min_length=1, max_length=2048), AfterValidator(_single_line)]
UntrustedLine = Annotated[str, AfterValidator(_single_line)]
UntrustedText = Annotated[str, AfterValidator(_multi_line)]


class OnboardingRequest(BaseModel):
    """An OIDC application onboarding request (one immutable revision)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    client_id: ClientId
    display_name: Annotated[UntrustedLine, Field(min_length=3, max_length=100)]
    description: Annotated[UntrustedText, Field(min_length=10, max_length=2000)]
    business_owner_email: Email
    technical_contact_email: Email
    environment: Environment
    data_classification: DataClassification
    user_population: UserPopulation
    application_type: ApplicationType
    client_type: ClientType
    grant_types: Annotated[list[GrantType], Field(min_length=1), AfterValidator(_unique)]
    pkce_method: PkceMethod | None = None
    token_endpoint_auth_method: TokenEndpointAuthMethod
    redirect_uris: Annotated[list[Uri], Field(max_length=10), AfterValidator(_unique)] = []
    post_logout_redirect_uris: Annotated[
        list[Uri], Field(max_length=10), AfterValidator(_unique)
    ] = []
    scopes: Annotated[list[ScopeName], Field(min_length=1), AfterValidator(_unique)]
    realm: Identifier
    authentication_tree: Identifier
    justification: Annotated[UntrustedText, Field(min_length=20, max_length=2000)]


TICKET_PREFIX = "ONB-"


def format_ticket(number: int) -> str:
    return f"{TICKET_PREFIX}{number}"


class WorkflowView(BaseModel):
    id: uuid.UUID
    ticket: str  # e.g. "ONB-1007"
    state: State
    version: int
    requester_sub: str
    current_revision: int
    failed_stage: State | None
    created_at: datetime
    updated_at: datetime
    request: OnboardingRequest


class AuditEventView(BaseModel):
    id: uuid.UUID
    seq: int
    occurred_at: datetime
    actor_sub: str
    actor_kind: str
    action: str
    from_state: State | None
    to_state: State | None
    revision: int
    details: dict[str, Any]
    correlation_id: str | None
    prev_hash: str
    hash: str


class StepResultView(BaseModel):
    id: uuid.UUID
    revision: int
    step: str
    status: str
    output: dict[str, Any]
    versions: dict[str, Any]
    started_at: datetime
    finished_at: datetime
