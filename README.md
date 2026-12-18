# IAM Onboarding Copilot (prototype)

AI-assisted OIDC application onboarding with deterministic validation and human approval. **Prototype only; not approved for production.** Roadmap: [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md). Design: [docs/](docs/README.md).

## Local development

The backend runs in Docker. On this Windows machine, Smart App Control blocks the native extensions of the PostgreSQL driver, so neither the app nor its tests run on host Python.

```sh
docker compose up -d --wait postgres
docker compose up backend                     # API on http://127.0.0.1:8000 (applies migrations, live reload)
```

- OpenAPI UI: http://127.0.0.1:8000/docs
- Dev identity (local/test only, until Phase 2): send `X-Dev-Subject: alice` and `X-Dev-Roles: requester` (comma-separated roles, see `app/auth/actor.py`).
- State-changing `POST`s require an `Idempotency-Key` header (8–128 chars of `[A-Za-z0-9_-]`).

## Checks

```sh
docker compose run --rm --no-deps backend python -m pytest -q
docker compose run --rm --no-deps backend sh -c "python -m ruff check . && python -m ruff format --check . && python -m mypy app"
```

Integration tests reset and migrate the `onboarding_test` database. They never touch `onboarding`.

After changing dependencies in `backend/pyproject.toml`, run `uv lock` on the host and `docker compose build backend`.
