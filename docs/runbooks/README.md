# Runbooks

| Runbook | Use when |
|---|---|
| [deployment.md](deployment.md) | Releasing a new version to dev, staging or production |
| [rollback.md](rollback.md) | A release misbehaves and must be reverted |
| [incident-response.md](incident-response.md) | An alert fires, or users report failures |
| [model-provider-outage.md](model-provider-outage.md) | AI agents fail, time out, or produce bad output |
| [backup-restore.md](backup-restore.md) | Backups, restore drills, retention, audit verification |

**Status of procedures (prototype).**
- **Tested locally:** the backup and restore drill (`deploy/db/restore-drill.sh`), audit-chain verification, the least-privilege database role (automated tests), worker and API health and metrics, and the production images.
- **Validated but not exercised on a cluster:** the Kubernetes manifests (schema-validated in CI), and rollout and rollback commands. Rehearse them on the first staging cluster before relying on them.
- **Production cannot start yet by design:** it requires an authorized PingAM adapter and an approved model provider (see `deploy/kubernetes/overlays/prod`).

All alerts are in `deploy/observability/alerts.yaml`; the dashboard is `deploy/observability/grafana-dashboard.json`.
