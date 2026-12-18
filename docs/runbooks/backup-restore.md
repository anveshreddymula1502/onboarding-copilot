# Backup, restore, retention and audit access

## Backups
- **Command:** `deploy/db/backup.sh <dir>` writes a compressed custom-format `pg_dump` plus a SHA-256 checksum. Set `DATABASE_URL` for a remote database; without it, it uses the local compose database.
- **Production:** run it daily from a scheduled Job (or use the managed database's point-in-time recovery), writing to versioned, encrypted object storage in a separate account. Keep 35 daily and 12 monthly copies.
- **Restore drill:** `deploy/db/restore-drill.sh` backs up, restores into a scratch database, compares row counts for every table, verifies every audit hash chain on the restored copy, then drops the scratch database. **Run it monthly and after every migration.**

Last drill (local, December 2026): passed. 16 workflows, 105 audit events, all 8 tables matched, all chains verified.

## Restore (real incident)
1. **Stop writes.** Scale the API and worker to 0: `kubectl scale deploy/onboarding-api deploy/onboarding-worker --replicas=0`.
2. **Restore into a new database first,** never over the live one:
   ```sh
   createdb onboarding_restored
   pg_restore --no-owner --exit-on-error -d onboarding_restored <backup>.dump
   ```
3. **Verify the restore:**
   - `DATABASE_URL=<restored> python -m app.persistence.verify_audit` must report all chains verified;
   - row counts must look sane.
4. **Switch over.** Point the `database-url` and `migrator-database-url` secrets at the restored database, re-apply `deploy/db/grants.sql`, and scale back up.
5. **Tell users about work since the backup.** Requests submitted after the backup point are lost; list them from the logs (`ticket` and `workflow_id`) and ask requesters to resubmit.

## Retention (proposal; confirm with records management)

| Data | Keep | Why |
|---|---|---|
| Workflows, revisions, decisions, audit events | 7 years | Access-governance evidence; append-only by design |
| Step results (AI outputs, findings) | 2 years | Reproduce and explain recommendations |
| Jobs (done), idempotency records | 30 days | Operational only |
| Worker heartbeats | 7 days | Operational only |
| Application logs | 90 days (hot), 1 year (archive) | Investigation |

Purging the append-only tables needs a reviewed, logged maintenance procedure run by the migrator role (the app role cannot delete). It is **not automated yet**.

## Audit access
- **Who:** auditors use the UI (read-only; the Activity tab on every request) or read-only SQL access.
- **Integrity:** `python -m app.persistence.verify_audit` checks every workflow's hash chain (exit code 1 if any break). Run it after restores, migrations, and on a schedule.
- **Example query (one ticket):**
  ```sql
  SELECT a.seq, a.occurred_at, a.actor_sub, a.action, a.from_state, a.to_state
  FROM audit_events a JOIN workflows w ON w.id = a.workflow_id
  WHERE w.ticket_number = 1015 ORDER BY a.seq;
  ```
- **Protection:** the database role used by the app cannot `UPDATE` or `DELETE` audit, decision, revision or step rows (`deploy/db/grants.sql`, tested), and triggers reject such changes even for the owner.
