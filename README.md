# IAM Onboarding Copilot (prototype)

AI-assisted OIDC application onboarding with deterministic validation and human approval. **Prototype only; not approved for production.** Roadmap: [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md). Design: [docs/](docs/README.md).

## Quick start: the UI

```sh
docker compose up -d --wait postgres
docker compose up -d backend worker frontend   # also starts dev-issuer
```

Open **http://localhost:5173**, click **Sign in**, and choose a test persona on the dev login page:

| Persona | Role | Try |
|---|---|---|
| alice | requester | Submit a request (prod web app, `WorkforceMFA`) and watch it move through the pipeline |
| rita | reviewer:iam-engineering | Approve or reject for IAM engineering; triage `NEEDS_REVIEW` |
| sam | reviewer:iam-security | Approve or reject for IAM security (needed for prod) |
| carla | reviewer:customer-identity | Customer-facing apps |
| olivia | operator | Retry a step that failed with `ERROR` |
| audrey | auditor | Read-only view of everything |
| adam | admin | **AI operations** dashboard: agent health, quality and hallucination proxies, retrieval, human oversight, queue and workers |

Sign out and back in as another persona to switch roles. For example, if the token endpoint auth is `private_key_jwt`, the system abstains (there is no key-management guidance in the corpus), and rita can triage the request.

### AI operations dashboard

Admins, operators and auditors see **AI operations** in the sidebar (`GET /api/v1/admin/metrics?window=1h|24h|7d|30d|all`). Every number is computed from the pipeline's own records: step results, audit events, jobs and worker heartbeats.

"Hallucination" is reported through measurable proxies, each defined on the page:
- **Grounded-claim rate:** claims whose citations all refer to retrieved passages.
- **Fabricated-citation rate** (VER-001), **unsupported-task rate** (VER-002) and **unsafe-suggestion rate** (VER-004).
- **Hallucination proxy rate:** runs with VER-001 or VER-002.

True factual accuracy needs the labelled evaluation set (Phase 6). Token counts are estimates (characters ÷ 4). Cost uses `MODEL_COST_PER_1K_INPUT_USD` / `MODEL_COST_PER_1K_OUTPUT_USD`, which default to 0 for the fake model. To watch the quality numbers move, run the worker with `MODEL_FAKE_FAULTS` (see above) and submit a few requests.

### Demo data

`backend/devtools/seed_demo.py` creates 12 distinct synthetic requests through the real API and worker. Together they cover approved, waiting for one or more teams, manual review, validation failed, rejected, cancelled, and a second revision. To start again from a clean local database:

```sh
docker compose exec -T postgres psql -U onboarding -d onboarding -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
docker compose restart backend && docker compose up -d --force-recreate --no-deps worker
python backend/devtools/seed_demo.py     # host Python is fine: standard library only
```

This only touches the local `onboarding` database; tests use `onboarding_test`.

## Local development

The backend runs in Docker. On this Windows machine, Smart App Control blocks the native extensions of the PostgreSQL driver, so neither the app nor its tests run on host Python.

```sh
docker compose up -d --wait postgres
docker compose up backend worker   # API :8000 (migrations, live reload), dev-issuer :8001, pipeline worker
```

The worker validates each submitted request against the policy catalogue and the mock IAM adapter. Results are at `GET /api/v1/workflows/{id}/steps`. To simulate an IAM outage, restart the worker with a fault, then use `POST /api/v1/workflows/{id}/retry` with an `operator` token:

```sh
IAM_MOCK_FAULTS='{"get_realm": "unavailable"}' docker compose up -d --force-recreate --no-deps worker
```

Faults: `unavailable`, `timeout`, `internal_error`, `hang`, on `get_realm`, `list_trees`, or `client_exists`.

After validation, the worker runs the AI steps against the synthetic corpus in `backend/corpus/`: knowledge (cited guidance), planning (tasks), and routing (suggested teams). It then runs deterministic verification. A workflow ends in `PENDING_APPROVAL`, or in `NEEDS_REVIEW` if the system abstains, gets invalid output, or verification finds a problem. The model is a deterministic fake. To simulate a misbehaving model:

```sh
MODEL_FAKE_FAULTS='{"planning": "follow_injection"}' docker compose up -d --force-recreate --no-deps worker
```

Steps: `knowledge`, `planning`, `routing`. Faults: `invalid_json`, `schema_violation`, `abstain`, `abstain_conflicting`, `cite_unretrieved`, `uncited_task`, `propose_invalid_setting`, `follow_injection`, `timeout`, `unavailable`, `hang`. The worker has no live reload; run `docker compose restart worker` after code changes.

- OpenAPI UI: http://127.0.0.1:8000/docs
- State-changing `POST`s require an `Idempotency-Key` header (8–128 chars of `[A-Za-z0-9_-]`).

### Getting a token (local only)

The `dev-issuer` service stands in for PingAM. It signs real JWTs, and the API verifies them through its published JWKS, exactly as it would verify PingAM tokens. It hands out a token for **any** subject and role without authentication. It refuses to start unless `APP_ENV` is `local` or `test`, and it prefixes subjects with `dev:`.

```sh
curl -s -X POST http://127.0.0.1:8001/token -H "Content-Type: application/json" \
  -d '{"subject": "alice", "roles": ["requester"]}'
# -> {"access_token": "...", "token_type": "Bearer", "expires_in": 900}
curl -H "Authorization: Bearer <access_token>" http://127.0.0.1:8000/api/v1/workflows
```

Roles: `requester`, `reviewer:iam-engineering`, `reviewer:iam-security`, `reviewer:customer-identity`, `operator`, `auditor`. `POST :8001/rotate` rotates the signing key. The issuer keeps the previous key published, and its keys are regenerated on restart.

## Operations (Phase 7)

| Area | Where |
|---|---|
| CI | `.github/workflows/ci.yml`: lint, types, backend and frontend tests, evaluation gates on every split, manifest and alert validation, production image build and vulnerability scan, dependency audits |
| Production images | `deploy/docker/backend.prod.Dockerfile` (API, worker and migrations; non-root, no dev code) and `frontend.prod.Dockerfile` (static files on unprivileged nginx with CSP) |
| Kubernetes | `deploy/kubernetes/`: kustomize base plus `dev`/`staging`/`prod` overlays (probes, limits, autoscaling, PodDisruptionBudget, NetworkPolicies, migration Job). Validate with `sh deploy/kubernetes/validate.sh`. **prod refuses to start until real IAM and model integrations exist.** |
| Metrics and alerts | API `/metrics` (cluster-only), worker `:9100`; `deploy/observability/alerts.yaml` (12 rules, each linked to a runbook) and `grafana-dashboard.json` |
| Logs | JSON lines with `correlation_id`, `actor_sub`, `workflow_id` and `ticket`; secrets redacted |
| Abuse limits | Per-user change rate (`RATE_LIMIT_MUTATIONS_PER_MINUTE`, default 60) and open requests per requester (`MAX_OPEN_REQUESTS_PER_REQUESTER`, default 50) |
| Database | Least-privilege app role (`deploy/db/grants.sql`, tested); backups (`deploy/db/backup.sh`); restore drill (`deploy/db/restore-drill.sh`); audit verifier (`python -m app.persistence.verify_audit`) |
| Runbooks | `docs/runbooks/`: deployment, rollback, incident response, model-provider outage, backup/restore/retention/audit access |

## Checks

Frontend (Vitest component and logic tests, TypeScript):

```sh
docker compose run --rm --no-deps frontend sh -c "npm install && npx tsc --noEmit && npm test"
```

Backend:

```sh
docker compose run --rm --no-deps backend python -m pytest -q
docker compose run --rm --no-deps backend sh -c "python -m ruff check . && python -m ruff format --check . && python -m mypy app dev_issuer"
```

Golden-set evaluation (Phase 6). Details are in [`evals/README.md`](evals/README.md):

```sh
MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps backend python /evals/evaluator/run_eval.py --split dev
MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps backend python -m pytest /evals/tests -q
```

Integration tests reset and migrate the `onboarding_test` database. They never touch `onboarding`.

After changing dependencies in `backend/pyproject.toml`, run `uv lock` on the host and `docker compose build backend`.
