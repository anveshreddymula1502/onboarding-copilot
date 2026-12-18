"""Which guidance topics a request needs, and the retrieval query for each.

Derived only from structured, validated fields. Free text (description, justification)
never shapes retrieval, so injected text cannot steer which evidence is retrieved (T1).
"""

from app.workflows.schemas import (
    ApplicationType,
    ClientType,
    GrantType,
    OnboardingRequest,
    TokenEndpointAuthMethod,
    UserPopulation,
)


def required_topics(req: OnboardingRequest) -> dict[str, str]:
    context = " ".join(
        [
            req.application_type,
            req.client_type,
            req.environment,
            req.data_classification,
            req.token_endpoint_auth_method,
            *req.grant_types,
            *req.scopes,
        ]
    )
    topics = {
        "client-registration": f"register client type {req.application_type} {req.client_type}",
        "scopes": f"scopes {' '.join(req.scopes)}",
        "mfa-trees": f"authentication tree mfa {req.authentication_tree} {req.environment}",
        "testing": "integration testing before prod",
    }
    if req.redirect_uris:
        topics["redirect-uris"] = "redirect uri https exact matching approved domains"
    if GrantType.AUTHORIZATION_CODE in req.grant_types:
        topics["pkce"] = "pkce s256 authorization_code"
    if GrantType.REFRESH_TOKEN in req.grant_types:
        topics["refresh-tokens"] = "refresh tokens offline_access rotation"
    if req.client_type is ClientType.CONFIDENTIAL:
        topics["client-authentication"] = f"client authentication {req.token_endpoint_auth_method}"
    if req.token_endpoint_auth_method is TokenEndpointAuthMethod.PRIVATE_KEY_JWT:
        topics["key-management"] = "private_key_jwt key generation registration rotation"
    if req.application_type is ApplicationType.SERVICE:
        topics["service-accounts"] = "service application client_credentials"
    if req.application_type is ApplicationType.NATIVE:
        topics["native-apps"] = "native application loopback private-use scheme"
    if req.user_population is UserPopulation.CUSTOMER:
        topics["customer-identity"] = "customer realm review data minimisation"
    return {topic: f"{query} {context}" for topic, query in topics.items()}
