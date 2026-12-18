# Architecture and Workflow Specification (Phase 0 proposal)

Status: **proposed — pending review**. Related documents: [request-schema.md](request-schema.md), [policy-catalogue.md](policy-catalogue.md), [threat-model.md](threat-model.md), [evaluation-plan.md](evaluation-plan.md).

## 1. Components and boundaries

```text
Browser (React)
  |  OIDC access token (Bearer)
  v
FastAPI API ......................... trust boundary: authN, authZ, schema validation
  |
  +-- Workflow service .............. sole owner of state transitions + audit writes
  |     |
  |     +-- PostgreSQL .............. workflows, revisions, step results, decisions, audit_events
  |
  +-- Worker (same codebase) ........ runs pipeline steps from a Postgres-backed job queue
        |
        +-- Policy engine ........... pure functions, policy-v0.1
        +-- IAM Validation Service -> IAMAdapter (READ-ONLY interface; mock by default)
        +-- AI orchestrator
              +-- Retriever ......... RetrievalAdapter (local index by default)
              +-- ModelProvider ..... fake by default; Azure OpenAI only when configured
```

Design decisions:

1. **Only the workflow service can change state.** Every change goes through one `transition(workflow_id, event, actor, expected_version, ...)` function. That function checks the state machine table below, checks the actor's role, writes the new state, and writes the audit event in **one database transaction**.
2. **The IAM adapter interface is read-only in the prototype.** It has lookups (`get_realm`, `list_trees`, `client_exists`, ...) and nothing else. Because there is no `create_client` method, no code path can configure PingAM. This applies to AI code paths and to everything else.
3. **AI steps return data, not actions.** The orchestrator stores step outputs as `StepResult` rows. It then sends a system event to the workflow service, which decides the next state using deterministic logic.
4. **External dependencies sit behind interfaces** (`IAMAdapter`, `RetrievalAdapter`, `ModelProvider`). Each has an in-memory or fake implementation, so the whole workflow runs in tests with no network and no credentials.
5. **Prototype execution model:** a single worker process polls a `jobs` table using `SELECT ... FOR UPDATE SKIP LOCKED`. No message broker is added until one is needed.

## 2. Pipeline

| Stage | State | Kind | Produces |
|---|---|---|---|
| 1. Request validation | `VALIDATING` | deterministic | `REQ`, `OIDC`, `SCOPE`, `URI`, `REALM`, `TREE`, `CLIENT` findings; required approvers (`APR`) |
| 2. Knowledge | `ANALYZING` | retrieval + AI | evidence and cited summary, or abstention |
| 3. Planning | `ANALYZING` | AI | structured task list with citations, plus optional `proposed_settings` |
| 4. Routing proposal | `ANALYZING` | AI | advisory teams with rationale |
| 5. Verification | `VERIFYING` | deterministic | checks AI output (see below) |
| 6. Human approval | `PENDING_APPROVAL` | people | decisions per required team |

Deterministic validation runs **before** any model call. Requests with blocking findings never reach a model, which saves cost and reduces exposure.

Verification (stage 5) checks that:

- every citation in Knowledge, Planning, and Routing refers to a chunk that was actually retrieved for this workflow;
- every `proposed_settings` change, applied to the request, still passes the full policy catalogue and IAM adapter checks;
- all proposed teams are known team identifiers;
- uncited tasks are marked `is_proposal = true`.

Any failure sends the workflow to `NEEDS_REVIEW` with findings attached.

Step execution limits (initial values, adjustable in config): a 30 s timeout per model call, 5 s per adapter call, and at most 2 retries with backoff, only for `timeout` and `unavailable` errors. `invalid_output` is never retried automatically: retrying until the model produces valid-looking output hides failures.

**As implemented (Phase 4).** Each stage is a job: `validation`, then `analysis` (knowledge, planning, routing), then `verification`. The transition that enters a stage enqueues its job in the same transaction. Verification findings use these rule IDs:

| ID | Check |
|---|---|
| VER-001 | Every citation (claims, tasks, proposed settings, team suggestions) refers to a chunk retrieved for this request. |
| VER-002 | A task without citations is marked `is_proposal`. |
| VER-003 | Proposed settings name real request fields and produce a schema-valid request. |
| VER-004 | The request with proposed settings applied passes the full policy and IAM validation. |
| VER-005 | All three analysis steps are present and succeeded. |

Retrieval: a local BM25 index over `backend/corpus/`. Search is scoped to each required topic, and documents whose `access` is not `all-authenticated` are never indexed. The model provider is the deterministic `FakeModelProvider`, whose fault modes (`MODEL_FAKE_FAULTS`) simulate invalid output, abstention, fabricated citations, unsafe proposals, a model that obeys injected instructions, and outages. Each step records provider, model, prompt version and hash, retrieval index version, and corpus document versions.

## 3. Workflow states

```mermaid
stateDiagram-v2
    [*] --> SUBMITTED: submit (requester)
    SUBMITTED --> VALIDATING: start (system)
    VALIDATING --> ANALYZING: passed
    VALIDATING --> VALIDATION_FAILED: blocking findings
    VALIDATING --> ERROR: check incomplete
    VALIDATION_FAILED --> SUBMITTED: revise (requester)
    ANALYZING --> VERIFYING: steps succeeded
    ANALYZING --> NEEDS_REVIEW: abstained / invalid output
    ANALYZING --> ERROR: dependency failed after retries
    VERIFYING --> PENDING_APPROVAL: verified
    VERIFYING --> NEEDS_REVIEW: verification findings
    VERIFYING --> ERROR: check incomplete
    NEEDS_REVIEW --> PENDING_APPROVAL: accept (iam-engineering, reason)
    NEEDS_REVIEW --> REJECTED: reject (iam-engineering, reason)
    PENDING_APPROVAL --> PENDING_APPROVAL: approve (team, not last)
    PENDING_APPROVAL --> FINAL_CHECK: approve (last required team)
    PENDING_APPROVAL --> REJECTED: reject (required team, reason)
    FINAL_CHECK --> APPROVED: revalidation passed
    FINAL_CHECK --> VALIDATION_FAILED: revalidation blocking findings
    FINAL_CHECK --> ERROR: check incomplete
    REJECTED --> SUBMITTED: revise (requester)
    ERROR --> VALIDATING: retry (operator)
    ERROR --> ANALYZING: retry (operator)
    ERROR --> VERIFYING: retry (operator)
    ERROR --> FINAL_CHECK: retry (operator)
    APPROVED --> [*]
    CANCELLED --> [*]
```

Not shown, to keep the diagram readable: `cancel` (requester, own workflow only) is allowed from every non-terminal state to `CANCELLED`.

| State | Terminal? | Notes |
|---|---|---|
| `SUBMITTED` | no | Revision stored; validation job queued. |
| `VALIDATING`, `ANALYZING`, `VERIFYING`, `FINAL_CHECK` | no | System-owned; only system events and `cancel` are accepted. |
| `VALIDATION_FAILED` | for this revision | The requester may submit a new revision. |
| `NEEDS_REVIEW` | no | Manual triage. Accepting moves to approval with the **same deterministic approver set**. Any AI output that failed verification is shown as discarded. |
| `PENDING_APPROVAL` | no | Waits for one decision per required team. |
| `FINAL_CHECK` | no | Re-runs deterministic and IAM adapter checks after the last approval, so the result is not stale (e.g. `client_id` registered by someone else in the meantime). |
| `APPROVED` | yes | The prototype stops here. Provisioning in PingAM is out of scope. |
| `REJECTED` | for this revision | A reason is mandatory. The requester may submit a new revision. |
| `ERROR` | no | Records the failed stage and error class (`unavailable`, `timeout`, `internal_error`). Never counted as success. |
| `CANCELLED` | yes | Late step results for a cancelled workflow are discarded and audited. |

Rules that apply to every transition:

- **Optimistic concurrency:** callers pass `expected_version`. A mismatch returns HTTP 409, which blocks out-of-order or duplicate approvals.
- **Idempotency:** state-changing `POST`s require an `Idempotency-Key` header. Repeating a key with the same body returns the original response. Repeating it with a different body returns HTTP 422.
- **Stale results:** a worker writes a step result only if the workflow is still in the state and revision that queued the job. If not, the result is discarded and audited.
- **Revisions:** `revise` creates revision *n+1*. Decisions and step results are tied to a revision, so approvals never carry over to a new revision (SOD-004).

## 4. Roles and permissions

Roles come from a verified OIDC access-token claim (`AUTH_ROLES_CLAIM`, default `roles`; to be confirmed with PingAM). Locally, tokens come from the `dev-issuer` service, which is never deployed. A forbidden mutation on a workflow the actor can see is recorded as a `DENIED_<EVENT>` audit event. Failed authentication is logged, not audited, because there is no trusted identity to attribute it to.

| Action | requester | reviewer:iam-engineering | reviewer:iam-security | reviewer:customer-identity | operator | auditor |
|---|---|---|---|---|---|---|
| Submit request | yes | yes | yes | yes | no | no |
| View workflow | own only | all | all | all | all | all |
| Revise / cancel | own only | own only | own only | own only | no | no |
| Accept/reject from `NEEDS_REVIEW` | no | yes (not own) | no | no | no | no |
| Approve/reject in `PENDING_APPROVAL` | no | team's requirement (not own) | team's requirement (not own) | team's requirement (not own) | no | no |
| Add AI-suggested team as required (not implemented yet) | no | yes (audited) | no | no | no | no |
| Retry from `ERROR` | no | no | no | no | yes | no |
| Read audit log | own workflows | all | all | all | all | all |

"Not own" means separation of duties (SOD-001): holding a reviewer role never lets a person decide on their own request. Reviewer roles are per team, and one person cannot satisfy two teams' approvals on one revision (SOD-002). Operators can restart failed infrastructure work, but they cannot approve anything.

## 5. Audit trail

Every transition, decision, step start/finish, discarded stale result, idempotent replay, and authorization denial on a workflow action writes an `AuditEvent` (schema in [request-schema.md](request-schema.md#3-workflow-record)).

- `audit_events` and `request_revisions` reject `UPDATE`, `DELETE`, and `TRUNCATE` through database triggers (Phase 1). Phase 7 adds a separate least-privilege application role.
- Each event stores `hash = SHA-256(prev_hash || canonical_json(event))` for each workflow. A verification command finds tampering or gaps.
- Events store the IDs of retrieved chunks and the versions used, not raw model prompts that contain user text. Full prompts, if kept at all, are stored separately and redacted (see threat model).
