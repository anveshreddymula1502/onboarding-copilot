"""Policy configuration: the replaceable, synthetic values the rules evaluate against.

Realms, trees and existing clients are IAM facts and come from the IAM adapter, not here.
"""

from pydantic import BaseModel, ConfigDict

from app.workflows.schemas import ApplicationType, UserPopulation


class ScopeSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    populations: frozenset[UserPopulation] | None = None  # None: any population
    application_types: frozenset[ApplicationType] | None = None  # None: any type
    requires_security_review: bool = False


class PolicyConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str
    scopes: dict[str, ScopeSpec]
    approved_domains: tuple[str, ...]
    loopback_hosts: frozenset[str]
    root_realms: frozenset[str]


_USER_APPS = frozenset({ApplicationType.WEB, ApplicationType.SPA, ApplicationType.NATIVE})

DEFAULT_POLICY = PolicyConfig(
    version="policy-v0.1",
    scopes={
        "openid": ScopeSpec(application_types=_USER_APPS),
        "profile": ScopeSpec(application_types=_USER_APPS),
        "email": ScopeSpec(application_types=_USER_APPS),
        "phone": ScopeSpec(
            populations=frozenset({UserPopulation.CUSTOMER}), application_types=_USER_APPS
        ),
        "address": ScopeSpec(
            populations=frozenset({UserPopulation.CUSTOMER}), application_types=_USER_APPS
        ),
        "offline_access": ScopeSpec(application_types=_USER_APPS),
        "groups": ScopeSpec(
            populations=frozenset({UserPopulation.WORKFORCE}), requires_security_review=True
        ),
        "internal_api": ScopeSpec(
            populations=frozenset({UserPopulation.WORKFORCE}),
            application_types=frozenset({ApplicationType.SERVICE}),
        ),
    },
    approved_domains=("example.com", "example.org"),
    loopback_hosts=frozenset({"localhost", "127.0.0.1", "::1"}),
    root_realms=frozenset({"root", "/"}),
)
