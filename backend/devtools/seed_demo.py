"""Seed the LOCAL stack with a varied set of demo requests, through the real API.

Every request goes through the real pipeline (worker) and real reviewer decisions, so the
resulting states, audit trails and step results are genuine. All data is synthetic.

Usage (stack running: docker compose up -d backend worker):
    python backend/devtools/seed_demo.py

Uses only the Python standard library, so it runs from the host. Override the URLs with
SEED_API_URL / SEED_ISSUER_URL if needed. Running it again adds another set.
"""

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

API = os.environ.get("SEED_API_URL", "http://127.0.0.1:8000/api/v1")
ISSUER = os.environ.get("SEED_ISSUER_URL", "http://127.0.0.1:8001")
SETTLED = {"PENDING_APPROVAL", "NEEDS_REVIEW", "VALIDATION_FAILED", "APPROVED", "ERROR"}

_tokens: dict[str, str] = {}


def token(subject: str, role: str) -> str:
    if subject not in _tokens:
        req = urllib.request.Request(
            f"{ISSUER}/token",
            data=json.dumps({"subject": subject, "roles": [role], "ttl_seconds": 3600}).encode(),
            headers={"Content-Type": "application/json"},
        )
        _tokens[subject] = json.loads(urllib.request.urlopen(req).read())["access_token"]
    return _tokens[subject]


def call(method: str, path: str, who: str, body: dict[str, Any] | None = None) -> Any:
    headers = {"Authorization": f"Bearer {_tokens[who]}"}
    if body is not None:
        headers |= {"Content-Type": "application/json", "Idempotency-Key": uuid.uuid4().hex}
    req = urllib.request.Request(
        f"{API}{path}",
        method=method,
        headers=headers,
        data=json.dumps(body).encode() if body is not None else None,
    )
    try:
        return json.loads(urllib.request.urlopen(req).read())
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            f"{method} {path} as {who} failed: {exc.code} {exc.read().decode()}"
        ) from exc


def settle(who: str, workflow_id: str, states: set[str] = SETTLED) -> dict[str, Any]:
    for _ in range(60):
        wf: dict[str, Any] = call("GET", f"/workflows/{workflow_id}", who)
        if wf["state"] in states:
            return wf
        time.sleep(0.5)
    raise SystemExit(f"{workflow_id} did not settle (state {wf['state']}). Is the worker running?")


def submit(who: str, **fields: Any) -> dict[str, Any]:
    wf: dict[str, Any] = call("POST", "/workflows", who, request(**fields))
    return settle(who, wf["id"])


def decide(
    who: str, wf: dict[str, Any], team: str, decision: str = "approve", reason: str | None = None
) -> dict[str, Any]:
    wf = call("GET", f"/workflows/{wf['id']}", who)
    body = {"expected_version": wf["version"], "team": team, "decision": decision, "reason": reason}
    result: dict[str, Any] = call("POST", f"/workflows/{wf['id']}/decisions", who, body)
    return result


def request(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "environment": "dev",
        "data_classification": "internal",
        "user_population": "workforce",
        "application_type": "web",
        "client_type": "confidential",
        "grant_types": ["authorization_code"],
        "pkce_method": "S256",
        "token_endpoint_auth_method": "client_secret_basic",
        "post_logout_redirect_uris": [],
        "scopes": ["openid", "profile"],
        "realm": "workforce",
        "authentication_tree": "WorkforceSSO",
    }
    return base | fields


PUBLIC = {"client_type": "public", "token_endpoint_auth_method": "none"}


def main() -> None:
    for subject, role in [
        ("alice", "requester"),
        ("ben", "requester"),
        ("priya", "requester"),
        ("marco", "requester"),
        ("chen", "requester"),
        ("rita", "reviewer:iam-engineering"),
        ("sam", "reviewer:iam-security"),
        ("carla", "reviewer:customer-identity"),
    ]:
        token(subject, role)
    results: list[tuple[str, str, str]] = []

    def done(wf: dict[str, Any], note: str) -> None:
        wf = settle("rita", wf["id"], SETTLED | {"REJECTED", "CANCELLED"})
        results.append((wf["ticket"], wf["request"]["display_name"], f"{wf['state']} - {note}"))

    # 1. Approved prod HR portal (IAM Engineering + IAM Security).
    wf = submit(
        "alice",
        client_id="people-hub",
        display_name="People Hub",
        description="Employee self-service for HR records, leave and payslips.",
        business_owner_email="hr-director@example.com",
        technical_contact_email="hr-platform@example.com",
        environment="prod",
        authentication_tree="WorkforceMFA",
        redirect_uris=["https://people.example.com/auth/callback"],
        justification="All 4,000 employees need SSO into the new HR platform before cutover.",
    )
    decide("rita", wf, "iam-engineering")
    decide("sam", wf, "iam-security", reason="MFA tree and exact redirect URIs confirmed.")
    done(wf, "approved by Engineering and Security")

    # 2. Staging SPA waiting for IAM Engineering.
    wf = submit(
        "ben",
        client_id="expense-tracker",
        display_name="Expense Tracker",
        description="Single-page app for submitting and approving travel expenses.",
        business_owner_email="finance-ops@example.com",
        technical_contact_email="expense-dev@example.com",
        environment="staging",
        application_type="spa",
        **PUBLIC,
        redirect_uris=["https://expenses.staging.example.com/callback"],
        scopes=["openid", "profile", "email"],
        justification="Finance needs a staging client to test the new expense approval flow.",
    )
    done(wf, "waiting for IAM Engineering")

    # 3. Customer mobile banking app: Engineering approved; Security + Customer Identity pending.
    wf = submit(
        "priya",
        client_id="mobile-banking",
        display_name="Mobile Banking App",
        description="iOS and Android banking app for retail customers.",
        business_owner_email="digital-banking@example.com",
        technical_contact_email="mobile-team@example.com",
        environment="prod",
        data_classification="confidential",
        user_population="customer",
        realm="customer",
        authentication_tree="CustomerMFA",
        application_type="native",
        **PUBLIC,
        grant_types=["authorization_code", "refresh_token"],
        scopes=["openid", "profile", "phone", "offline_access"],
        redirect_uris=["com.example.bank:/oauth/callback"],
        justification="Replace the legacy password login in the banking app with OIDC and MFA.",
    )
    decide("rita", wf, "iam-engineering")
    done(wf, "waiting for Security and Customer Identity")

    # 4. Approved dev machine-to-machine service.
    wf = submit(
        "marco",
        client_id="billing-sync",
        display_name="Billing Sync Service",
        description="Nightly job that syncs invoices between billing and the ledger.",
        business_owner_email="billing-owner@example.com",
        technical_contact_email="integrations@example.com",
        application_type="service",
        grant_types=["client_credentials"],
        pkce_method=None,
        redirect_uris=[],
        scopes=["internal_api"],
        justification="Service access to the internal ledger API for nightly reconciliation.",
    )
    decide("rita", wf, "iam-engineering", reason="Service client, internal_api only.")
    done(wf, "approved by Engineering")

    # 5. Prod analytics SPA with the groups scope: waiting for Engineering and Security.
    wf = submit(
        "chen",
        client_id="insights-dashboard",
        display_name="Data Insights Dashboard",
        description="Analytics dashboards with row-level access based on team membership.",
        business_owner_email="analytics-lead@example.com",
        technical_contact_email="data-eng@example.com",
        environment="prod",
        application_type="spa",
        **PUBLIC,
        authentication_tree="WorkforceMFA",
        scopes=["openid", "profile", "groups"],
        redirect_uris=["https://insights.example.com/callback"],
        justification="Dashboards filter data by the viewer's groups, so groups are required.",
    )
    done(wf, "waiting for Engineering and Security")

    # 6. Partner portal using private_key_jwt: no key-management guidance -> manual review.
    wf = submit(
        "ben",
        client_id="partner-portal",
        display_name="Partner Portal",
        description="Portal where suppliers manage purchase orders and invoices.",
        business_owner_email="procurement@example.com",
        technical_contact_email="partner-dev@example.com",
        environment="prod",
        data_classification="confidential",
        authentication_tree="WorkforceMFA",
        token_endpoint_auth_method="private_key_jwt",
        redirect_uris=["https://partners.example.com/login/callback"],
        justification="Supplier staff need access to purchase orders; confidential pricing data.",
    )
    done(wf, "abstained: no key-management guidance")

    # 7. Policy failures: wildcard redirect, http localhost in prod, non-MFA tree in prod.
    wf = submit(
        "alice",
        client_id="travel-desk",
        display_name="Travel Desk",
        description="Booking tool for business travel.",
        business_owner_email="travel-owner@example.com",
        technical_contact_email="travel-dev@example.com",
        environment="prod",
        redirect_uris=["https://*.travel.example.com/cb", "http://localhost:3000/cb"],
        justification="Employees book flights and hotels through the new travel desk.",
    )
    done(wf, "3 policy issues for the requester to fix")

    # 8. Rejected by IAM Engineering.
    wf = submit(
        "priya",
        client_id="learning-academy",
        display_name="Learning Academy",
        description="Internal training courses and certifications.",
        business_owner_email="learning@example.com",
        technical_contact_email="lms-dev@example.com",
        environment="staging",
        redirect_uris=["https://learn.staging.example.com/callback"],
        justification="Staging client for the new learning platform.",
    )
    decide(
        "rita",
        wf,
        "iam-engineering",
        "reject",
        "The existing lms-portal client already covers this; please reuse it.",
    )
    done(wf, "rejected by Engineering")

    # 9. Cancelled by the requester.
    wf = submit(
        "marco",
        client_id="visitor-wifi",
        display_name="Visitor Wi-Fi Registration",
        description="Captive portal where visitors register for guest Wi-Fi.",
        business_owner_email="facilities@example.com",
        technical_contact_email="network-team@example.com",
        user_population="customer",
        realm="customer",
        authentication_tree="CustomerLogin",
        redirect_uris=["https://wifi.example.org/callback"],
        justification="Visitors should sign in with a customer account for guest Wi-Fi.",
    )
    call(
        "POST",
        f"/workflows/{wf['id']}/cancel",
        "marco",
        {
            "expected_version": wf["version"],
            "reason": "Facilities chose a vendor-hosted portal instead.",
        },
    )
    done(wf, "cancelled by requester")

    # 10. First submission fails, revision 2 passes and waits for approval.
    wf = submit(
        "chen",
        client_id="inventory-scanner",
        display_name="Inventory Scanner",
        description="Handheld app warehouse staff use to scan stock.",
        business_owner_email="warehouse-ops@example.com",
        technical_contact_email="handheld-dev@example.com",
        environment="staging",
        application_type="native",
        redirect_uris=["http://127.0.0.1:49152/callback"],
        justification="Warehouse staff sign in on shared handheld scanners.",
    )
    fixed = request(
        client_id="inventory-scanner",
        display_name="Inventory Scanner",
        description="Handheld app warehouse staff use to scan stock.",
        business_owner_email="warehouse-ops@example.com",
        technical_contact_email="handheld-dev@example.com",
        environment="staging",
        application_type="native",
        **PUBLIC,
        redirect_uris=["http://127.0.0.1:49152/callback"],
        justification="Warehouse staff sign in on shared handheld scanners.",
    )
    call(
        "POST",
        f"/workflows/{wf['id']}/revisions",
        "chen",
        {"expected_version": wf["version"], "request": fixed},
    )
    wf = settle("chen", wf["id"])
    done(wf, "revision 2 after fixing the client type")

    # 11. Support console: Engineering approved, waiting for Security (groups scope, prod).
    wf = submit(
        "alice",
        client_id="support-console",
        display_name="Customer Support Console",
        description="Agent console for handling customer tickets and account lookups.",
        business_owner_email="support-director@example.com",
        technical_contact_email="support-tools@example.com",
        environment="prod",
        authentication_tree="WorkforceMFA",
        scopes=["openid", "profile", "email", "groups"],
        redirect_uris=["https://support.example.com/oidc/callback"],
        justification="Agents need SSO and group-based permissions for tier-1 and tier-2 queues.",
    )
    decide("rita", wf, "iam-engineering")
    done(wf, "waiting for IAM Security")

    # 12. Approved prod service.
    wf = submit(
        "marco",
        client_id="shipment-tracker",
        display_name="Shipment Tracking Service",
        description="Service that polls carrier APIs and updates delivery status.",
        business_owner_email="logistics@example.com",
        technical_contact_email="logistics-dev@example.com",
        environment="prod",
        application_type="service",
        grant_types=["client_credentials"],
        pkce_method=None,
        redirect_uris=[],
        scopes=["internal_api"],
        authentication_tree="WorkforceMFA",
        justification="Updates order status in the internal order API from carrier events.",
    )
    decide("rita", wf, "iam-engineering")
    decide("sam", wf, "iam-security", reason="Service account with least-privilege scope.")
    done(wf, "approved by Engineering and Security")

    width = max(len(name) for _, name, _ in results)
    for ticket, name, status in results:
        print(f"{ticket}  {name.ljust(width)}  {status}")


if __name__ == "__main__":
    main()
