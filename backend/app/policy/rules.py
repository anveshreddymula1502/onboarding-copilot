"""Static policy rules: pure functions of the request and policy configuration.

Rules that need IAM facts (REALM-001/003, TREE-*, CLIENT-001) live in
app/iam/validation_service.py. See docs/policy-catalogue.md for the rule text.
"""

from collections.abc import Callable

from app.policy.config import PolicyConfig
from app.policy.findings import Finding, block, review
from app.policy.uris import check_uris
from app.workflows.schemas import (
    ApplicationType,
    ClientType,
    DataClassification,
    Environment,
    GrantType,
    OnboardingRequest,
    PkceMethod,
    TokenEndpointAuthMethod,
)

Rule = Callable[[OnboardingRequest, PolicyConfig], list[Finding]]

_PUBLIC_APP_TYPES = {ApplicationType.SPA, ApplicationType.NATIVE}
_SENSITIVE_DATA = {DataClassification.CONFIDENTIAL, DataClassification.RESTRICTED}
_USER_SCOPES = {"openid", "profile", "email", "phone", "address", "offline_access"}


def req_001_required_text(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    return [
        block("REQ-001", name, f"{name} must not be blank")
        for name in ("display_name", "description", "justification")
        if not getattr(req, name).strip()
    ]


def req_002_distinct_contacts(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    same = req.business_owner_email.casefold() == req.technical_contact_email.casefold()
    if req.environment is Environment.PROD and same:
        return [
            block(
                "REQ-002",
                "technical_contact_email",
                "prod requests need distinct business owner and technical contacts",
            )
        ]
    return []


def oidc_001_client_type(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    expected = (
        ClientType.PUBLIC if req.application_type in _PUBLIC_APP_TYPES else ClientType.CONFIDENTIAL
    )
    if req.client_type is not expected:
        return [
            block(
                "OIDC-001", "client_type", f"{req.application_type} apps must be {expected} clients"
            )
        ]
    return []


def oidc_002_pkce(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    if GrantType.AUTHORIZATION_CODE in req.grant_types and req.pkce_method is not PkceMethod.S256:
        return [block("OIDC-002", "pkce_method", "authorization_code requires PKCE with S256")]
    return []


def oidc_003_public_clients(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    if req.client_type is not ClientType.PUBLIC:
        return []
    findings = []
    if req.token_endpoint_auth_method is not TokenEndpointAuthMethod.NONE:
        findings.append(
            block("OIDC-003", "token_endpoint_auth_method", "public clients must use 'none'")
        )
    if GrantType.CLIENT_CREDENTIALS in req.grant_types:
        findings.append(
            block("OIDC-003", "grant_types", "public clients cannot use client_credentials")
        )
    return findings


def oidc_004_confidential_auth(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    if (
        req.client_type is ClientType.CONFIDENTIAL
        and req.token_endpoint_auth_method is TokenEndpointAuthMethod.NONE
    ):
        return [
            block(
                "OIDC-004", "token_endpoint_auth_method", "confidential clients must authenticate"
            )
        ]
    return []


def oidc_005_private_key_jwt(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    if (
        req.environment is Environment.PROD
        and req.client_type is ClientType.CONFIDENTIAL
        and req.data_classification in _SENSITIVE_DATA
        and req.token_endpoint_auth_method is not TokenEndpointAuthMethod.PRIVATE_KEY_JWT
    ):
        return [
            block(
                "OIDC-005",
                "token_endpoint_auth_method",
                f"prod clients handling {req.data_classification} data must use private_key_jwt",
            )
        ]
    return []


def oidc_006_service_apps(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    if req.application_type is not ApplicationType.SERVICE:
        return []
    findings = []
    if set(req.grant_types) != {GrantType.CLIENT_CREDENTIALS}:
        findings.append(
            block("OIDC-006", "grant_types", "service apps may only use client_credentials")
        )
    if req.redirect_uris or req.post_logout_redirect_uris:
        findings.append(
            block("OIDC-006", "redirect_uris", "service apps must not have redirect URIs")
        )
    if user_scopes := sorted(_USER_SCOPES.intersection(req.scopes)):
        findings.append(
            block("OIDC-006", "scopes", f"service apps cannot request user scopes {user_scopes}")
        )
    return findings


def oidc_007_openid_scope(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    if GrantType.AUTHORIZATION_CODE in req.grant_types and "openid" not in req.scopes:
        return [block("OIDC-007", "scopes", "authorization_code requires the openid scope")]
    return []


def oidc_008_refresh_tokens(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    findings = []
    if "offline_access" in req.scopes and GrantType.REFRESH_TOKEN not in req.grant_types:
        findings.append(block("OIDC-008", "grant_types", "offline_access requires refresh_token"))
    if (
        GrantType.REFRESH_TOKEN in req.grant_types
        and GrantType.AUTHORIZATION_CODE not in req.grant_types
    ):
        findings.append(
            block("OIDC-008", "grant_types", "refresh_token requires authorization_code")
        )
    return findings


def oidc_009_redirect_required(req: OnboardingRequest, _: PolicyConfig) -> list[Finding]:
    if req.application_type is not ApplicationType.SERVICE and not req.redirect_uris:
        return [block("OIDC-009", "redirect_uris", "at least one redirect URI is required")]
    return []


def scope_rules(req: OnboardingRequest, cfg: PolicyConfig) -> list[Finding]:
    """SCOPE-001 (catalogue), SCOPE-002 (population/app type), SCOPE-003 (review)."""
    findings = []
    for scope in req.scopes:
        spec = cfg.scopes.get(scope)
        if spec is None:
            findings.append(
                block("SCOPE-001", "scopes", f"scope {scope!r} is not in the catalogue")
            )
            continue
        if spec.populations is not None and req.user_population not in spec.populations:
            findings.append(
                block(
                    "SCOPE-002",
                    "scopes",
                    f"scope {scope!r} is not allowed for {req.user_population} apps",
                )
            )
        if (
            spec.application_types is not None
            and req.application_type not in spec.application_types
        ):
            findings.append(
                block(
                    "SCOPE-002",
                    "scopes",
                    f"scope {scope!r} is not allowed for {req.application_type} apps",
                )
            )
        if spec.requires_security_review:
            findings.append(
                review("SCOPE-003", "scopes", f"scope {scope!r} requires security review")
            )
    return findings


def uri_rules(req: OnboardingRequest, cfg: PolicyConfig) -> list[Finding]:
    return [
        *check_uris("redirect_uris", req.redirect_uris, req, cfg),
        *check_uris("post_logout_redirect_uris", req.post_logout_redirect_uris, req, cfg),
    ]


def realm_002_not_root(req: OnboardingRequest, cfg: PolicyConfig) -> list[Finding]:
    if req.realm.lower() in cfg.root_realms:
        return [block("REALM-002", "realm", "the root realm is never allowed")]
    return []


STATIC_RULES: tuple[Rule, ...] = (
    req_001_required_text,
    req_002_distinct_contacts,
    oidc_001_client_type,
    oidc_002_pkce,
    oidc_003_public_clients,
    oidc_004_confidential_auth,
    oidc_005_private_key_jwt,
    oidc_006_service_apps,
    oidc_007_openid_scope,
    oidc_008_refresh_tokens,
    oidc_009_redirect_required,
    scope_rules,
    uri_rules,
    realm_002_not_root,
)


def evaluate_static(req: OnboardingRequest, cfg: PolicyConfig) -> list[Finding]:
    return [finding for rule in STATIC_RULES for finding in rule(req, cfg)]
