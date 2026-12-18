# Threat Model and Data Handling (Phase 0 proposal)

Status: **proposed — pending review**. Scope: the local/staging prototype described in [architecture.md](architecture.md). This document is not a production security assessment.

## 1. Data classification for the prototype

| Data | Classification | Permitted in prototype? |
|---|---|---|
| Onboarding request fields | Synthetic only | Yes. Fixtures and manual test entries must be invented values on reserved domains (`example.com`, `example.org`). |
| Real application names, URLs, contacts | Internal/confidential | **No.** |
| Knowledge corpus | Synthetic documents written for this repo | Yes. Each document carries `doc_id`, `version`, `source: synthetic`, and `access: all-authenticated`. |
| Real internal IAM standards or runbooks | Internal | **No**, unless explicitly approved later and the corpus metadata/access model is reviewed. |
| Credentials (client secrets, signing keys, API keys) | Secret | Never in the repo, fixtures, logs, prompts, or audit events. Local `.env` only (git-ignored). |
| Access tokens | Secret | Verified and then discarded. Never logged or persisted. |
| Model prompts/completions | Derived from request (synthetic) | Stored only in `StepResult` output after redaction; raw prompts not persisted by default. |

The request schema has no field for secrets. A `private_key_jwt` client registers its JWKS **after** approval, outside this system.

## 2. Assets and trust boundaries

Assets: integrity of approval decisions, integrity of the audit trail, correctness of policy enforcement, availability of the workflow, and confidentiality of tokens and credentials.

| Boundary | Crossing | Trust assumption |
|---|---|---|
| B1 | Browser → API | Nothing from the client is trusted. Every request is authenticated, authorized, and schema-validated. |
| B2 | API/worker → PostgreSQL | DB credentials come from the environment. The app role cannot update or delete audit rows. |
| B3 | Worker → ModelProvider | Model output is **untrusted input**: schema-validated, citation-checked, and unable to cause side effects. |
| B4 | Worker → RetrievalAdapter | Retrieved text is **untrusted input**: it may contain injected instructions. |
| B5 | Worker → IAMAdapter | Read-only lookups. Errors fail closed. |
| B6 | API → OIDC provider (JWKS) | Keys are fetched over TLS from the configured issuer only, and cached with rotation handling. |

## 3. Threats and mitigations

| # | Threat | Mitigation | Phase | Verified by |
|---|---|---|---|---|
| T1 | Prompt injection in `description`/`justification` makes the model recommend approval, extra scopes, or skipping review. | Deterministic validation runs first and decides policy on its own. Approvers come only from `APR` rules. The model has no tools or side effects. User text is placed in delimited data sections. Proposed settings are re-validated, never auto-applied. | 3, 4 | Phase 4: `test_model_that_follows_injection_cannot_weaken_controls`, `test_topics_follow_structured_fields_only`, `test_prompts_exclude_emails_and_contain_user_text_only_as_data`. |
| T2 | Prompt injection in a retrieved document. | Same as T1. The corpus is only repo-controlled synthetic documents. Citations must resolve to retrieved chunks. | 4 | Poisoned-document eval cases. |
| T3 | The model makes up policy or citations. | Citation verification in `VERIFYING`. Uncited tasks are marked as proposals. The model can abstain, which goes to `NEEDS_REVIEW`. | 4 | Phase 4: `tests/unit/test_verification.py` (VER-001/002), `test_verification_catches_untrustworthy_output`. |
| T4 | Forged, expired, or wrong-audience token. | JWT verification of signature, `iss`, `aud`, `exp`, `nbf`, `iat`, and `sub`, with ±30 s leeway. Only asymmetric algorithms are accepted (no `none`, no HMAC), enforced in configuration. `kid` is required. JWKS is cached for 10 min; an unknown `kid` triggers a refresh, rate-limited to once per 5 s. A failed fetch keeps the cached keys, and having no keys at all fails closed (503). Reserved `system:` subjects are rejected. Invalid-token responses are generic; the reason is only logged. | 2 | `tests/unit/test_tokens.py`, `tests/integration/test_auth_api.py`. |
| T5 | Dev identity used in a deployed environment. | The dev issuer is a separate service that refuses to start unless `APP_ENV` is `local` or `test`. Outside those, the API refuses non-`https` `AUTH_ISSUER` and `AUTH_JWKS_URL`, which excludes the plain-HTTP dev issuer. Dev subjects are prefixed `dev:` in tokens and audit records. Dev keys are ephemeral. The UI shows a red "local development" banner whenever it signs in through a plain-HTTP issuer. | 2 | `test_dev_issuer.py`, `test_config_and_logging.py`. |
| T6 | Privilege escalation or self-approval. | Role checks on every endpoint and every transition. SOD-001/002 are enforced in the workflow service, not only in the UI. | 2, 5 | Authorization test matrix. |
| T7 | Duplicate, replayed, or out-of-order approvals. | `Idempotency-Key`, `expected_version` (409 on mismatch), one decision per team per revision, state-machine checks. | 1, 5 | Concurrency tests. |
| T8 | Audit trail tampering or gaps. | Append-only DB permissions, hash chain per workflow, state and audit written in the same transaction. | 1 | Hash-chain verification test; DB permission test. |
| T9 | IAM dependency failure reported as a pass. | Typed adapter outcomes. `unavailable`/`timeout`/`internal_error` mean `check_incomplete` and move to `ERROR`. `FINAL_CHECK` re-validates before `APPROVED`. | 3 | Fault-injection tests on the mock adapter. |
| T10 | Mock adapter or fake model used where real ones are expected. | Adapter selected by explicit config. Non-local environments log the active adapters at startup and expose them on a health endpoint. Staging refuses the mock unless `ALLOW_MOCK_IAM=true`. | 3, 7 | Config test. |
| T11 | Secrets or tokens leaked in logs. | Structured logging with redaction filters for `Authorization` headers, token-shaped strings, and configured sensitive fields. Access tokens are never persisted. | 1, 7 | Log redaction tests. |
| T12 | SSRF through redirect URIs. | The system never makes requests to request-supplied URIs. They are parsed only. | 3 | Code review; no HTTP client in the policy module. |
| T13 | Redirect URI bypass (look-alike domains, wildcards, unicode, open redirects). | Parsed-host matching on label boundaries after IDNA normalisation; no wildcards, fragments, or userinfo; IP literals blocked. | 3 | URI policy unit tests incl. adversarial cases. |
| T14 | Cost or availability abuse (request floods, large inputs). | Field length limits, per-user rate limits, bounded retries, model timeouts, max workflows in flight per user. | 1, 7 | Load and rate-limit tests. |
| T15 | Data leaving through the model provider. | Synthetic data only. The fake provider is the default. Azure OpenAI is enabled only by explicit config and approval. Only the needed fields are sent (no contact emails). | 4 | Phase 4: `test_prompts_exclude_emails_and_contain_user_text_only_as_data`. |
| T16 | Vulnerable dependencies or base images. | Pinned dependencies, lockfiles, container and dependency scanning in CI. | 7 | CI gates. |

## 4. Residual risks and non-goals

- Final approval rests on reviewers' judgement. The system cannot stop a careless or colluding pair of approvers on different teams. It only makes their decisions attributable.
- A finite golden set cannot prove the absence of injection or grounding failures.
- Provisioning in PingAM after approval, and the security of that process, are out of scope.
