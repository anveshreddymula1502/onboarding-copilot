# Policy Catalogue (Phase 0 proposal)

Status: **implemented in Phase 3** (`backend/app/policy/`, `backend/app/iam/validation_service.py`). Version: `policy-v0.1`. The code is the source of truth, and each rule has positive and negative unit tests.

Every rule is deterministic, has a stable ID, and is implemented as a pure function. Each rule is tested on its own and does not depend on a model. Every workflow records the policy version used to evaluate it.

Severity:

- **block**: the request cannot reach `PENDING_APPROVAL`.
- **review**: does not block, but adds a required approval or shows a reviewer a finding they must acknowledge.
- **info**: shown only, with no effect on flow.

**Fail-closed rule:** if a rule cannot be evaluated (for example, the IAM adapter is unavailable or times out), the result is `check_incomplete`, not "pass". The workflow moves to `ERROR`.

## Request completeness and format

| ID | Rule | Severity |
|---|---|---|
| REQ-001 | All required fields are present and not blank. | block |
| REQ-002 | Contact emails are syntactically valid. `business_owner_email` and `technical_contact_email` may be the same only outside `prod`. | block |

Schema violations (wrong types, unknown enum values such as `implicit`) are rejected at the API with HTTP 422 and never become workflows. These rules cover what the schema cannot express.

## OIDC client configuration

| ID | Rule | Severity |
|---|---|---|
| OIDC-001 | `application_type` and `client_type` must be consistent: `spa` and `native` are `public`; `web` and `service` are `confidential`. | block |
| OIDC-002 | `authorization_code` requires `pkce_method = S256`, for **all** client types. | block |
| OIDC-003 | `public` clients must use `token_endpoint_auth_method = none` and must not request `client_credentials`. | block |
| OIDC-004 | `confidential` clients must not use `none`. | block |
| OIDC-005 | `prod` confidential clients handling `confidential` or `restricted` data must use `private_key_jwt`. | block |
| OIDC-006 | `service` applications may only use `client_credentials`, must have no redirect URIs, and must not request `openid`, `profile`, `email`, `phone`, `address`, or `offline_access`. | block |
| OIDC-007 | `authorization_code` requests must include the `openid` scope. | block |
| OIDC-008 | `offline_access` requires the `refresh_token` grant, and `refresh_token` requires `authorization_code`. | block |
| OIDC-009 | Non-`service` applications must have at least one redirect URI. | block |

## Scopes

| ID | Rule | Severity |
|---|---|---|
| SCOPE-001 | Every scope is in the scope catalogue. | block |
| SCOPE-002 | Scope not allowed for the request's population or app type: `phone`/`address` are for customer apps only; `groups` and `internal_api` are for workforce apps only; `internal_api` is for `service` apps only; user scopes are never allowed for `service` apps. | block |
| SCOPE-003 | `groups` scope requested. | review (adds `iam-security`) |

## Redirect URIs

These apply to both `redirect_uris` and `post_logout_redirect_uris`. **The system never fetches redirect URIs.** It only parses them, so these rules create no SSRF surface.

| ID | Rule | Severity |
|---|---|---|
| URI-001 | Absolute URI with no fragment, no wildcard (`*`) anywhere, and no userinfo (`user@host`). | block |
| URI-002 | Scheme is `https`. Exceptions: `http` to a loopback host outside `prod` (URI-004), and a private-use scheme for `native` apps (URI-005). | block |
| URI-003 | `prod` hosts must be an approved domain or a subdomain of one. Matching is on the parsed, lowercased, IDNA-normalised host label boundary, so `evilexample.com` does not match `example.com`. | block |
| URI-004 | Loopback hosts (`localhost`, `127.0.0.1`, `[::1]`) are allowed only in `dev`/`staging`, or for `native` apps in any environment (RFC 8252 loopback redirect). Other IP literals are always blocked. | block |
| URI-005 | Private-use schemes are allowed only for `native` apps and must be reverse-domain names under an approved domain (e.g. `com.example.app:/callback`). | block |
| URI-006 | No duplicates after normalisation; at most 10 URIs; each ≤ 2048 characters. | block |
| URI-007 | A query string is present. | review |

URIs with no host and no valid private-use form (e.g. `javascript:`, `data:`) fail URI-001. URI-003 applies to non-loopback hosts in `prod` only; lower environments may use any host.

## Realm, tree, and client registration (IAM adapter checks)

| ID | Rule | Severity |
|---|---|---|
| REALM-001 | The realm exists in the IAM adapter. | block |
| REALM-002 | The root realm is never allowed. | block |
| REALM-003 | `user_population` matches the realm's population. | block |
| TREE-001 | The authentication tree exists in the selected realm. | block |
| TREE-002 | An MFA tree (`mfa = true`) is required for `prod` workforce apps and for any `confidential` or `restricted` data. | block |
| CLIENT-001 | `client_id` is not already registered in the realm. | block |

Adapter errors map to explicit outcomes: `invalid` means the configuration was checked and is wrong, so a block finding is recorded. `unavailable`, `timeout`, and `internal_error` are `check_incomplete` and send the workflow to `ERROR`. None of them ever count as a pass.

## Approval and routing

These rules compute the **required** approvers. AI routing proposals are advisory only (see `request-schema.md` §4).

| ID | Rule | Required team |
|---|---|---|
| APR-001 | Every request. | `iam-engineering` |
| APR-002 | `environment = prod`. | `iam-security` |
| APR-003 | `data_classification = restricted`, or SCOPE-003 triggered. | `iam-security` |
| APR-004 | `user_population = customer`. REALM-003 guarantees this matches the realm. | `customer-identity` |

The approver set is the union of the triggered rules, with no duplicate teams.

## Separation of duties

| ID | Rule |
|---|---|
| SOD-001 | The requester can never approve or reject their own request, even if they hold a reviewer role. |
| SOD-002 | One decision per required team per revision. One person cannot satisfy two teams' approvals on the same revision. |
| SOD-003 | Any rejection moves the workflow to `REJECTED`. The rejection reason is mandatory. |
| SOD-004 | A new revision invalidates all decisions on previous revisions. |
