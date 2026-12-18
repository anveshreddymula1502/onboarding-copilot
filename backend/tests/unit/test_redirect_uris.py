"""Redirect URI rules, including adversarial inputs (threat model T12/T13)."""

from typing import Any

import pytest

from app.policy.config import DEFAULT_POLICY
from app.policy.findings import Severity
from app.policy.uris import check_uris
from app.workflows.schemas import OnboardingRequest
from tests.factories import valid_request

NATIVE = {
    "application_type": "native",
    "client_type": "public",
    "token_endpoint_auth_method": "none",
}


def _findings(uri: str, **overrides: Any) -> set[tuple[str, Severity]]:
    req = OnboardingRequest.model_validate(valid_request(redirect_uris=[uri], **overrides))
    return {
        (f.rule_id, f.severity) for f in check_uris("redirect_uris", [uri], req, DEFAULT_POLICY)
    }


def _blocks(uri: str, **overrides: Any) -> set[str]:
    return {rule for rule, sev in _findings(uri, **overrides) if sev is Severity.BLOCK}


@pytest.mark.parametrize(
    "uri",
    [
        "https://payroll.example.com/callback",
        "https://example.com/cb",
        "https://a.b.example.org:8443/cb",
        "https://PAYROLL.Example.COM/cb",
    ],
)
@pytest.mark.parametrize("env", ["dev", "prod"])
def test_allowed(uri: str, env: str) -> None:
    assert _blocks(uri, environment=env) == set()


@pytest.mark.parametrize(
    "uri",
    [
        "https://*.example.com/cb",
        "https://payroll.example.com/*",
        "https://payroll.example.com/cb#frag",
        "https://user@payroll.example.com/cb",
        "https://user:pw@payroll.example.com/cb",
        "https://payroll.example.com\\@evil.com/cb",
        "https://payroll.example.com /cb",
        "/relative/callback",
        "payroll.example.com/cb",
        "https:///cb",
        "https://payroll.example.com:99999/cb",
        "https://payroll.example.com./cb",
        "https://pay_roll.example.com/cb",
        "https://payroll%2eexample.com/cb",
        "https://-bad-.example.com/cb",
        "javascript:alert(1)",
        "data:text/html,hi",
    ],
)
def test_malformed_is_uri_001(uri: str) -> None:
    assert _blocks(uri) == {"URI-001"}


@pytest.mark.parametrize(
    ("uri", "env", "expected"),
    [
        ("http://payroll.example.com/cb", "dev", {"URI-002"}),
        ("ftp://payroll.example.com/cb", "dev", {"URI-002"}),
        ("https://evilexample.com/cb", "prod", {"URI-003"}),
        ("https://example.com.evil.com/cb", "prod", {"URI-003"}),
        ("https://evil.com/cb?next=https://example.com", "prod", {"URI-003"}),
        ("https://xn--exmple-cua.com/cb", "prod", {"URI-003"}),
        ("https://exämple.com/cb", "prod", {"URI-003"}),
        ("http://localhost:3000/cb", "prod", {"URI-002", "URI-004"}),
        ("https://localhost/cb", "prod", {"URI-004"}),
        ("https://10.0.0.5/cb", "dev", {"URI-004"}),
        ("https://[2001:db8::1]/cb", "dev", {"URI-004"}),
        ("https://127.0.0.2/cb", "dev", {"URI-004"}),
        ("com.example.app:/cb", "dev", {"URI-005"}),
    ],
)
def test_blocked(uri: str, env: str, expected: set[str]) -> None:
    assert _blocks(uri, environment=env) == expected


def test_untrusted_hosts_allowed_outside_prod() -> None:
    # URI-003 (approved domains) applies to prod only; lower environments may use any host.
    assert _blocks("https://evilexample.com/cb", environment="dev") == set()


@pytest.mark.parametrize(
    "uri", ["http://localhost:3000/cb", "http://127.0.0.1/cb", "http://[::1]:8080/cb"]
)
@pytest.mark.parametrize("env", ["dev", "staging"])
def test_loopback_allowed_outside_prod(uri: str, env: str) -> None:
    assert _blocks(uri, environment=env) == set()


@pytest.mark.parametrize("uri", ["http://127.0.0.1:51234/cb", "com.example.app:/oauth/cb"])
def test_native_loopback_and_private_scheme_allowed_in_prod(uri: str) -> None:
    assert _blocks(uri, environment="prod", **NATIVE) == set()


@pytest.mark.parametrize(
    "uri", ["com.evil.app:/cb", "app:/cb", "com.example.app://host/cb", "com.example.app:cb"]
)
def test_native_private_scheme_must_be_approved_reverse_domain(uri: str) -> None:
    assert _blocks(uri, **NATIVE) & {"URI-001", "URI-002", "URI-005"}


def test_query_string_is_review() -> None:
    assert _findings("https://payroll.example.com/cb?tenant=a") == {("URI-007", Severity.REVIEW)}


@pytest.mark.parametrize(
    "duplicate",
    [
        "https://payroll.example.com/cb",
        "https://PAYROLL.example.com/cb",
        "https://payroll.example.com:443/cb",
    ],
)
def test_duplicates_after_normalisation(duplicate: str) -> None:
    uris = ["https://payroll.example.com/cb", duplicate]
    req = OnboardingRequest.model_validate(valid_request())
    rules = {f.rule_id for f in check_uris("redirect_uris", uris, req, DEFAULT_POLICY)}
    assert rules == {"URI-006"}
