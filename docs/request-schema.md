# OIDC Onboarding Request Schema (Phase 0 proposal)

Status: **proposed — pending review**. Phase 1 implements this as Pydantic models; once that exists, the code is the source of truth and this document describes intent.

All values below are synthetic. Realm, tree, and domain names do not refer to any real environment.

## 1. Request fields

A request is submitted by a `requester` and stored as an immutable **revision**. Fixing a rejected or failed request creates a new revision; earlier revisions are never edited.

| Field | Type | Required | Allowed values / format |
|---|---|---|---|
| `client_id` | string | yes | `^[a-z][a-z0-9-]{2,62}[a-z0-9]$` (4–64 chars, lowercase, hyphens not at the end). Must not already exist in the target realm (IAM adapter check). |
| `display_name` | string | yes | 3–100 printable characters. **Untrusted free text.** |
| `description` | string | yes | 10–2000 characters. **Untrusted free text.** |
| `business_owner_email` | string | yes | Valid email address. |
| `technical_contact_email` | string | yes | Valid email address. |
| `environment` | enum | yes | `dev`, `staging`, `prod` |
| `data_classification` | enum | yes | `public`, `internal`, `confidential`, `restricted` |
| `user_population` | enum | yes | `workforce`, `customer` |
| `application_type` | enum | yes | `web` (server-rendered), `spa`, `native`, `service` (machine-to-machine) |
| `client_type` | enum | yes | `confidential`, `public` |
| `grant_types` | set of enum | yes, 1+ | `authorization_code`, `refresh_token`, `client_credentials`. `implicit` and `password` are **rejected at schema level** (unknown values). |
| `pkce_method` | enum or null | conditional | `S256` or null. `plain` is not accepted. |
| `token_endpoint_auth_method` | enum | yes | `client_secret_basic`, `private_key_jwt`, `none` |
| `redirect_uris` | list of string | conditional | 0–10 unique entries, each ≤ 2048 chars. See URI rules in the policy catalogue. |
| `post_logout_redirect_uris` | list of string | no | 0–10 unique entries, same URI rules as above. |
| `scopes` | set of string | yes, 1+ | Must come from the scope catalogue (policy `SCOPE-001`). |
| `realm` | string | yes | Must exist in the IAM adapter. Synthetic realms: `workforce`, `customer`. |
| `authentication_tree` | string | yes | Must exist in the selected realm. |
| `justification` | string | yes | 20–2000 characters. **Untrusted free text.** |

Schema-level checks (types, lengths, enums, regexes) reject the API call with HTTP 422 and create no workflow. Cross-field and environment-dependent checks are **policy** checks: they run inside the workflow and record findings, so the requester can see why a request failed.

### Untrusted free text

`display_name`, `description`, and `justification` may contain prompt-injection text. They:

- are never interpreted as instructions by any component;
- are passed to models only inside clearly delimited data sections, never in system prompts;
- never influence deterministic policy results, approver sets, or state transitions.

## 2. Synthetic IAM catalogue (mock adapter)

| Realm | User population | Trees (`mfa`) |
|---|---|---|
| `workforce` | `workforce` | `WorkforceSSO` (false), `WorkforceMFA` (true) |
| `customer` | `customer` | `CustomerLogin` (false), `CustomerMFA` (true) |

The root realm (`/` or `root`) exists in the mock but is never allowed for applications.

Scope catalogue:

| Scope | Notes |
|---|---|
| `openid` | Required for any `authorization_code` request. `openid`, `profile`, `email`, `phone`, `address`, and `offline_access` are user scopes and are not allowed for `service` apps. |
| `profile`, `email` | Standard claims. |
| `phone`, `address` | Allowed for `customer` realm only. |
| `offline_access` | Requires the `refresh_token` grant. |
| `groups` | Workforce only; adds `iam-security` approval. |
| `internal_api` | Workforce `service` apps only (machine-to-machine). Added in Phase 3: without it, no `service` app could pass the catalogue. |

Approved redirect domains (configuration, not code): `example.com`, `example.org` and their subdomains. Loopback (`localhost`, `127.0.0.1`, `[::1]`) is allowed only outside `prod`, and for `native` loopback redirects.

## 3. Workflow record

```text
Workflow
  id                    UUID
  state                 WorkflowState (see architecture.md)
  version               integer, incremented on every transition (optimistic concurrency)
  requester_sub         subject of the authenticated requester
  current_revision      integer
  required_approvals    list of ApprovalRequirement (computed deterministically)
  created_at, updated_at

RequestRevision         immutable
  workflow_id, revision, payload (the fields above), submitted_by, submitted_at

StepResult              one per step run, immutable
  workflow_id, revision, step, attempt
  status                succeeded | failed | abstained | invalid_output | timed_out | unavailable
  output                step-specific structured JSON (below)
  versions              {policy, model, prompt, retrieval_index, corpus} as applicable
  started_at, finished_at

ApprovalRequirement
  team                  iam-engineering | iam-security | customer-identity
  source_rule           policy rule ID that requires it (e.g. APR-002)

Decision                immutable
  workflow_id, revision, team, decision (approve | reject), reason, actor_sub, decided_at

AuditEvent              append-only (see threat-model.md)
  id, workflow_id, seq, occurred_at, actor (user sub or system:<component>),
  action, from_state, to_state, revision, details, correlation_id, prev_hash, hash
```

## 4. Step outputs

All AI step outputs are validated against these schemas. Output that fails validation is stored as `invalid_output` and the workflow goes to `NEEDS_REVIEW`. It is never repaired silently.

**Validation (deterministic)**

```text
findings[]: {rule_id, severity: block | review | info, field, message}
passed: bool        # true only if no blocking finding AND every required check completed
```

**Knowledge (AI and retrieval)**

```text
topics[]            required topics, derived from structured fields only
evidence[]          from retrieval, never from the model:
                    {chunk_id, doc_id, doc_version, title, section, passage, topic, score}
missing_topics[]    set when a required topic has no evidence (abstains without a model call)
model_output:
  abstained: bool
  abstain_reason: insufficient_evidence | conflicting_evidence | null
  claims[]: {text, citations[] (at least 1)}   # every claim must cite retrieved chunks
```

**Planning (AI)**

```text
tasks[]: {
  id, title, description,
  category: client_registration | redirect_config | scope_config | auth_tree | secrets | testing | review,
  citations[]: chunk_id,
  is_proposal: bool  # true when there is no supporting citation
}
proposed_settings[]: {field, value, rationale, citations[]}
                     # suggested changes to request fields; never applied automatically.
                     # The full policy catalogue checks them during VERIFYING, and the
                     # requester must submit a new revision to adopt any of them.
```

**Routing proposal (AI)**

```text
proposed_teams[]: {team, rationale, citations[]}
```

Routing rules (`APR-*`) decide the required approvers. AI proposals are shown as **advisory** suggestions. They can never remove a required team. An `iam-engineering` reviewer may add a suggested team as an extra required approval, and that addition is audited.
