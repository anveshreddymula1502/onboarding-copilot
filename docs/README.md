# Design Documents

Phase 0 outputs for the IAM onboarding prototype. Roadmap: [../IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md).

| Document | Contents |
|---|---|
| [architecture.md](architecture.md) | Components, trust boundaries, pipeline, workflow state machine, roles and permissions, audit design |
| [request-schema.md](request-schema.md) | OIDC request fields and allowed values, synthetic IAM catalogue, workflow records, AI step output schemas |
| [policy-catalogue.md](policy-catalogue.md) | Deterministic rules (`policy-v0.1`), approval routing, separation of duties |
| [threat-model.md](threat-model.md) | Data classification, trust boundaries, threats and mitigations |
| [evaluation-plan.md](evaluation-plan.md) | Golden case format, seed cases, evaluator outputs, per-phase acceptance |

## Assumptions and decisions needing confirmation

Each item lists the current default in this document set. Phase 1 can start with these defaults. The items marked ⚑ should be confirmed before the phase that relies on them.

1. **No PingAM or Azure OpenAI access** (confirmed for Phase 4). The mock IAM adapter and the deterministic fake model provider are used throughout, and both are refused in production. An Azure OpenAI provider can be added behind `ModelProvider` (`app/orchestration/llm.py`) once an approved endpoint exists; the fake's outputs show the pipeline mechanics but say nothing about real model quality.
2. **Role claim and names.** Roles are read from one token claim, configurable through `AUTH_ROLES_CLAIM` (default `roles`). It may be a list or a space-separated string. Values are `requester`, `reviewer:iam-engineering`, `reviewer:iam-security`, `reviewer:customer-identity`, `operator`, `auditor`; unknown values are ignored. ⚑ Confirm with PingAM. PingAM must also issue **JWT access tokens** (not opaque tokens): token introspection is not implemented.
3. **Local dev identity** (implemented in Phases 2 and 5). `dev-issuer` is a separate local-only service that issues signed JWTs; see README. The Phase 1 header identity was removed, so the API has one authentication path. The UI signs in through the dev issuer's authorization-code + PKCE flow (persona picker, exact redirect-URI allowlist, single-use 60 s codes), behind a red "local development" banner.
4. **Approver model** (implemented in Phase 5). One approval per required team per revision, by a reviewer of that team. One person decides for at most one team per revision (SOD-002). Any single rejection is final for the revision, and a reason is required. Required teams come from the validation result of the current revision. AI-suggested teams are shown as advisory. Letting `iam-engineering` promote a suggested team to required is **not implemented yet**.
5. **`FINAL_CHECK` re-validation** (confirmed 2026-12-18). Deterministic and IAM checks are re-run after the last approval. A failure discards the approvals (the requester must revise). The alternative is to skip it and accept stale results.
6. **`NEEDS_REVIEW` ownership.** `iam-engineering` triages abstentions and invalid AI output. Accepting does **not** bypass deterministic validation, which has already passed by that point.
7. **Job execution** (implemented in Phase 3). A Postgres-backed `jobs` table claimed with `SKIP LOCKED`, and a worker process (`app/orchestration/worker.py`). Jobs are enqueued in the same transaction as the state change that needs them. Crashed jobs are reclaimed when their lease expires, and after 3 attempts the workflow fails closed to `ERROR`. No message broker.
8. **Synthetic policy values.** Realms, trees, scopes, and approved domains are invented (see request-schema.md §2) and held in configuration, so they can be replaced later.
9. **Mock IAM adapter guard.** The mock is the only adapter, so a `production` configuration is refused, and `staging` needs `ALLOW_MOCK_IAM=true`. A PingAM sandbox adapter needs authorization first. ⚑ Before any staging or production work.
10. **AI operations dashboard** (added after Phase 5). A read-only `admin` role, plus operators and auditors, can see aggregate metrics: agent health from worker heartbeats (migration 0005), outcome rates, latency, estimated tokens and cost, hallucination proxies from the verification guard, retrieval coverage, and human-oversight figures. These are proxies, not measured factual accuracy; that needs the Phase 6 evaluation set.
11. **Provisioning is out of scope.** `APPROVED` is terminal. Nothing writes to an IAM system.
12. **Tooling** (confirmed 2026-12-18). Python 3.13 managed with uv; FastAPI, async SQLAlchemy 2 with asyncpg, Alembic, structlog; pytest, Ruff, and mypy (strict). The backend and its tests run in a Docker dev container, because Windows Smart App Control blocks native driver DLLs on the host. PostgreSQL 17 runs through Docker Compose. Node LTS and Vite for the frontend (Phase 5).
