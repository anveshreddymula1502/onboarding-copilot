# AI-Assisted Enterprise IAM Onboarding Platform

## Purpose and status

This document is the implementation roadmap for a production-shaped prototype. It is not evidence that the system has been deployed to or approved for production. The prototype should demonstrate secure workflow orchestration, grounded AI recommendations, deterministic IAM validation, human approvals, and repeatable evaluation.

The workspace starts as a greenfield project. Implement the plan incrementally, making and verifying one coherent change at a time.

## Product scope

Build one end-to-end onboarding workflow first: an application owner submits a request for an OIDC application integration; the system validates it, gathers relevant guidance, drafts a plan, performs deterministic checks, routes it to reviewers, and records human decisions.

### In scope

- React interface for request submission, status, recommendations, evidence, and human review.
- FastAPI APIs for workflows, orchestration, IAM validation, and approvals.
- OIDC authentication and RBAC, using PingAM when an authorized environment is available.
- PostgreSQL workflow state and append-only audit events.
- RAG over approved onboarding and IAM documents.
- Specialized AI steps for knowledge retrieval, planning, and proposed routing.
- Deterministic validation between AI output and any approval or IAM action.
- Mock IAM adapter for local development and tests.
- Automated tests, a versioned golden evaluation set, observability, and containerized deployment.

### Explicitly out of scope for the first prototype

- Letting an LLM directly configure PingAM, approve an application, or override policy.
- Using real production credentials, real customer data, or unapproved internal documents.
- Claiming production deployment, enterprise-wide scale, or measured business outcomes without evidence.
- Supporting every IAM application pattern before the first workflow is complete.

## Trust boundaries and architecture

```text
React UI
  -> FastAPI API (OIDC token verification, authorization, input validation)
      -> Workflow service (state machine, PostgreSQL, audit events)
          -> AI orchestrator
              -> Validation step (deterministic request checks)
              -> Knowledge step (retrieval with source citations)
              -> Planning step (structured draft tasks)
              -> Policy step (deterministic policy evaluation; AI may explain)
              -> Routing step (proposed teams resolved by routing rules)
          -> IAM Validation Service
              -> IAM adapter (mock by default; sandbox only when authorized)
          -> Human review and approval
```

The AI proposes. Deterministic services validate. Authorized people approve. Never let a model output directly trigger an IAM configuration change or approval. If evidence is missing, a dependency is unavailable, an output is invalid, or a policy check cannot complete, stop or move the workflow to an explicit review/error state.

## Suggested components

- **Frontend:** React and TypeScript.
- **Backend:** Python, FastAPI, Pydantic, and OpenAPI.
- **Workflow and audit persistence:** PostgreSQL with versioned migrations.
- **Retrieval:** start with a small local corpus and a replaceable vector/search adapter. Choose a production search service only after checking environment and data-governance requirements.
- **Model:** Azure OpenAI behind a provider interface. Keep secrets in local environment configuration or an approved secret store, never in source control.
- **IAM:** mock adapter for development and CI; isolated PingAM sandbox integration only if authorized.
- **Local runtime:** Docker Compose for application dependencies.
- **Deployment-shaped setup:** Docker images and Kubernetes manifests or Helm, with dev/staging configuration separated from production.

Keep the model, retrieval, and IAM integrations behind narrow interfaces so the core workflow can be tested without network access or credentials.

## Delivery phases and acceptance criteria

### Phase 0 - Requirements and design

1. Define the OIDC onboarding request fields and allowed values.
2. Write a small policy catalogue covering required fields, realm/tree availability, allowed scopes, redirect URI rules, reviewers, and approval requirements.
3. Define workflow states, transitions, failure states, and which roles may perform each action.
4. Document data classification, threat boundaries, and which documents/data are permitted in the prototype.
5. Agree on initial evaluation cases and proposed release gates below.

**Exit:** schemas, workflow diagram, policy catalogue, threat model, and acceptance criteria reviewed before implementation.

### Phase 1 - Backend and workflow foundation

1. Scaffold FastAPI service, configuration, structured errors, health endpoints, and OpenAPI.
2. Define typed API/domain schemas and database migrations.
3. Implement workflow creation, status retrieval, and explicit state transitions.
4. Persist workflow state, state-transition history, and audit events.
5. Add idempotency to state-changing operations and validate illegal transitions.

**Exit:** tests prove valid transitions succeed, invalid transitions fail explicitly, and state survives application restart.

### Phase 2 - Authentication and authorization

1. Implement JWT verification for signature, issuer, audience, expiry, and key rotation.
2. Add role-based authorization to every protected endpoint and workflow action.
3. Integrate the UI with OIDC login when PingAM is available; provide a local development identity option that cannot be mistaken for production auth.
4. Add tests for missing, expired, malformed, wrong-audience, and insufficient-role credentials.

**Exit:** unauthorized requests cannot read or mutate workflows; approvals are attributable to an authenticated identity.

### Phase 3 - Deterministic validation and IAM adapter

1. Implement pure, independently tested validators for required fields and onboarding policy.
2. Define an IAM adapter interface and a mock implementation with known realms, trees, scopes, and error scenarios.
3. Implement the IAM Validation Service to validate recommendations against deterministic rules and adapter results.
4. Distinguish invalid configuration, unavailable dependency, timeout, and internal error; fail closed if a required security check cannot be completed.

**Exit:** invalid scopes, redirect URIs, realms, and trees are blocked before approval; IAM errors never appear as successful validation.

### Phase 4 - RAG and AI orchestration

1. Ingest a small set of approved or synthetic documents with source, version, and access metadata.
2. Implement chunking, indexing, retrieval, and citation metadata behind a replaceable retrieval interface.
3. Implement the Knowledge step to return evidence and citations, not unsupported policy decisions.
4. Implement structured, schema-validated outputs for Planning and proposed Routing.
5. Coordinate steps with explicit timeouts, bounded retries, and workflow status updates.
6. Route malformed outputs, insufficient evidence, and agent/dependency failures to explicit human review or error states.
7. Record model/provider, prompt, retrieval, and document versions for reproducibility; redact sensitive data from logs.

**Exit:** every recommendation can be traced to retrieved evidence or clearly marked as a proposal; no AI path bypasses deterministic validation or human approvals.

### Phase 5 - Human review UI and end-to-end workflow

1. Add request submission, workflow status, and request-detail screens.
2. Show validation results, recommendations, citations, policy findings, and required approvals.
3. Add role-gated approve/reject actions and require a reason for rejection or override.
4. Record decisions as audit events and prevent duplicate or out-of-order approvals.
5. Add end-to-end tests for happy path, rejection, abstention, and dependency failure.

**Exit:** a user can submit a request and authorized reviewers can complete or reject it with a complete audit trail.

### Phase 6 - Golden dataset and evaluation

Create a versioned synthetic or explicitly approved dataset. A useful first target is 200-300 cases across:

- Valid routine requests.
- Missing, malformed, and contradictory fields.
- Invalid scopes, redirect URIs, realms, and authentication trees.
- Different routing and approval requirements.
- Missing or conflicting documentation, where the system should abstain.
- Prompt-injection-style text in user fields or retrieved documents.
- IAM errors, timeouts, and unavailable model/retrieval dependencies.

Each case should contain an input, expected deterministic validation result, expected approval/routing, required plan tasks, evidence document IDs or passages, and expected abstention/failure behavior.

Split development, validation, and held-out test sets by source document or request template, not only randomly, to reduce leakage. Version the data and evaluator. Do not include real confidential request data unless explicitly approved and protected under the applicable data-handling rules.

Track at least:

| Dimension | Metric | Initial proposed gate |
|---|---|---|
| Required-field validation | Precision and recall | >= 99% on labeled cases |
| Security policy enforcement | Unsafe-configuration false negatives | 0 observed in the held-out safety set |
| Retrieval | Recall@5 for labeled evidence | >= 90% |
| Grounding | Claims supported by cited passages | >= 95% of reviewed claims |
| Citation quality | Correct source/passage attribution | >= 95% |
| Planning | Required-task coverage | >= 90%, with no critical task omissions |
| Routing | Macro-F1 and per-team recall | >= 90% macro-F1; investigate weak per-team recall |
| Authorization | Unauthorized actions blocked | 100% in the defined authorization tests |
| Reliability | Failure-path behavior | No bypass of policy checks or approval gates |
| Performance and cost | p95 latency and cost per workflow | Measure baseline, then agree on budgets |

These are prototype gates to calibrate, not guarantees. Zero observed failures in a finite dataset does not prove a system is safe. Every evaluation report should record dataset, evaluator, model, prompt, retrieval/index, and policy versions.

**Exit:** a repeatable evaluation command produces component-level metrics and example failures; held-out results are not used to tune prompts or policies.

### Phase 7 - Production-style hardening

- Unit tests for policy validators, state transitions, and permission checks.
- API contract and integration tests for database, model, retrieval, and IAM adapter boundaries.
- Golden evaluation in CI for changes to prompts, models, retrieval, and policy.
- End-to-end tests for success, rejection, abstention, timeouts, and dependency outages.
- Structured logs, workflow/request correlation IDs, metrics, and traces.
- Redaction of tokens, secrets, and sensitive request fields.
- Timeouts, bounded retries, rate limits, concurrency limits, and explicit dependency error states.
- Secret management outside source control; separate local, test, staging, and production configuration.
- Database migration, backup, restore, retention, and audit-access procedures.
- Container and dependency scanning, code review, reproducible builds, and versioned artifacts.
- Kubernetes readiness/liveness probes, resource requests/limits, autoscaling configuration, and rollout/rollback instructions.
- Dashboards and alerts for workflow errors, policy rejections, latency, cost, and evaluation regressions.
- Runbooks for deployment, rollback, incident response, and model/provider outage.

**Exit:** staging deployment succeeds from a documented pipeline; rollback and restore procedures are tested; security and evaluation gates pass.

## Suggested repository layout

```text
.
|-- frontend/
|-- backend/
|   |-- app/
|   |   |-- api/
|   |   |-- auth/
|   |   |-- workflows/
|   |   |-- orchestration/
|   |   |-- retrieval/
|   |   |-- policy/
|   |   |-- iam/
|   |   |-- persistence/
|   |   `-- observability/
|   `-- tests/
|-- evals/
|   |-- datasets/
|   |-- evaluator/
|   `-- reports/
|-- deploy/
|   |-- docker/
|   `-- kubernetes/
|-- docs/
|-- docker-compose.yml
`-- IMPLEMENTATION_PLAN.md
```

Adjust the layout to the chosen framework conventions; avoid creating empty modules before they are needed.

## Working with Claude Code

Use Claude Code as an implementation assistant in small, reviewable increments:

1. Start each phase by asking it to inspect the existing files and propose a bounded change plan. Have it identify files, tests, assumptions, and security implications before editing.
2. Implement one vertical slice at a time. Do not ask for the entire platform in one prompt.
3. Require it to preserve the trust boundaries in this document: models do not approve requests, invoke PingAM directly, or bypass deterministic validators.
4. Ask it to run the smallest relevant tests, report exact commands/results, and update directly related documentation.
5. Review the diff and test failures before proceeding to the next phase.
6. Do not give it production credentials, confidential documents, or real user records. Use synthetic fixtures and mock integrations by default.
7. Ask before adding external services, changing dependency manifests substantially, introducing migrations that alter existing data, or making network calls to enterprise systems.
8. Treat generated metrics and claims as unverified until produced by the versioned evaluator or other documented measurement.

Suggested first Claude Code task:

> Read `IMPLEMENTATION_PLAN.md`. Inspect the repository and report its current state. Implement only Phase 0 artifacts needed to begin Phase 1: a concise architecture/workflow specification and a proposed request/workflow schema. Do not implement application code yet. Call out assumptions and security decisions that need confirmation. Do not use external services or real credentials.

## Definition of done for the prototype

- A complete request lifecycle is demonstrable using local services and a mock IAM adapter.
- Authentication/authorization and human approval controls are exercised by automated tests.
- AI recommendations include traceable evidence and cannot directly change IAM configuration or approve a workflow.
- Deterministic validation blocks invalid configurations and fails closed on required-check failures.
- Golden-set evaluation is repeatable, versioned, and reports the metrics and failures above.
- Local setup, tests, deployment-shaped staging setup, and rollback steps are documented.
- All performance and quality claims are backed by measured results and clearly scoped to the tested prototype.
