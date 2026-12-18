"""Synthetic test data. All values are invented; domains are RFC 2606 reserved names."""

import uuid
from typing import Any

from app.auth.actor import Role


def valid_request(**overrides: Any) -> dict[str, Any]:
    request: dict[str, Any] = {
        "client_id": "payroll-portal",
        "display_name": "Payroll Portal",
        "description": "Internal payroll self-service portal.",
        "business_owner_email": "owner@example.com",
        "technical_contact_email": "dev-team@example.com",
        "environment": "dev",
        "data_classification": "internal",
        "user_population": "workforce",
        "application_type": "web",
        "client_type": "confidential",
        "grant_types": ["authorization_code", "refresh_token"],
        "pkce_method": "S256",
        "token_endpoint_auth_method": "client_secret_basic",
        "redirect_uris": ["https://payroll.example.com/callback"],
        "post_logout_redirect_uris": [],
        "scopes": ["openid", "profile", "offline_access"],
        "realm": "workforce",
        "authentication_tree": "WorkforceSSO",
        "justification": "Employees need SSO access to view payslips.",
    }
    request.update(overrides)
    return request


def user_headers(subject: str, *roles: Role) -> dict[str, str]:
    return {"X-Dev-Subject": subject, "X-Dev-Roles": ",".join(roles)}


def new_key() -> str:
    return uuid.uuid4().hex
