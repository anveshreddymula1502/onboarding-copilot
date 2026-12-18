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

1. **No PingAM or Azure OpenAI access.** The mock IAM adapter and a fake model provider are the defaults throughout. ⚑ Phase 4 if a real model is wanted.
2. **Role claim and names.** Roles are read from one token claim, configurable through `AUTH_ROLES_CLAIM` (default `roles`). It may be a list or a space-separated string. Values are `requester`, `reviewer:iam-engineering`, `reviewer:iam-security`, `reviewer:customer-identity`, `operator`, `auditor`; unknown values are ignored. ⚑ Confirm with PingAM. PingAM must also issue **JWT access tokens** (not opaque tokens): token introspection is not implemented.
3. **Local dev identity** (implemented in Phase 2). `dev-issuer` is a separate local-only service that issues signed JWTs; see README. The Phase 1 header identity was removed, so the API has one authentication path. Browser login (authorization code with PKCE) against the dev issuer comes with the UI in Phase 5.
4. **Approver model.** One approval per required team. Any single rejection is final for the revision. AI-suggested teams are advisory, and only `iam-engineering` can make them required.
5. **`FINAL_CHECK` re-validation** (confirmed 2026-12-18). Deterministic and IAM checks are re-run after the last approval. A failure discards the approvals (the requester must revise). The alternative is to skip it and accept stale results.
6. **`NEEDS_REVIEW` ownership.** `iam-engineering` triages abstentions and invalid AI output. Accepting does **not** bypass deterministic validation, which has already passed by that point.
7. **Job execution.** A Postgres-backed job table with a single worker process. No message broker or Celery for the prototype. To be built with the pipeline (Phase 3/4).
8. **Synthetic policy values.** Realms, trees, scopes, and approved domains are invented (see request-schema.md §2) and held in configuration, so they can be replaced later.
9. **Provisioning is out of scope.** `APPROVED` is terminal. Nothing writes to an IAM system.
10. **Tooling** (confirmed 2026-12-18). Python 3.13 managed with uv; FastAPI, async SQLAlchemy 2 with asyncpg, Alembic, structlog; pytest, Ruff, and mypy (strict). The backend and its tests run in a Docker dev container, because Windows Smart App Control blocks native driver DLLs on the host. PostgreSQL 17 runs through Docker Compose. Node LTS and Vite for the frontend (Phase 5).
