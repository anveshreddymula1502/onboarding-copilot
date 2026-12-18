# Rollback

Rollback reverts the **application**, never the data. Because migrations are backwards compatible (see [deployment.md](deployment.md)), the previous version runs on the new schema.

## Steps
1. **Decide quickly.** If a release causes 5xx errors, stuck requests, failing logins, or an evaluation-gate regression found after release, roll back first and investigate afterwards.
2. **Undo the Deployments** (each keeps 5 revisions):
   ```sh
   NS=onboarding-staging
   kubectl -n $NS rollout undo deploy/onboarding-api
   kubectl -n $NS rollout undo deploy/onboarding-worker
   kubectl -n $NS rollout undo deploy/onboarding-frontend
   kubectl -n $NS rollout status deploy/onboarding-api --timeout=5m
   ```
   Then restore the previous image tag or digest in the overlay, so the next `apply -k` doesn't re-deploy the bad version.
3. **In-flight work is safe.**
   - Pipeline jobs are leased and retried, and every result is applied only if the workflow version still matches.
   - Requests caught mid-stage either continue or go to `ERROR` for an operator retry. Nothing is approved by a failure.
4. **Check:**
   - `/health/ready` returns 200;
   - workers are online;
   - `python -m app.persistence.verify_audit` passes;
   - requests in `ERROR` are retried by an operator once the cause is fixed.

## Schema rollback (exceptional)
Only if a migration itself is wrong and no data has been written in the new shape: run `alembic downgrade <previous revision>` in a one-off Job as the migrator role, **after taking a backup** ([backup-restore.md](backup-restore.md)). Every migration has a downgrade, and they are exercised in CI (upgrade, downgrade, upgrade). Downgrading migration 0004 drops ticket numbers; never downgrade below 0001 in a shared environment.

**Not yet rehearsed on a cluster.** Run this procedure on staging before the first production release.
