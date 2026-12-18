-- Least-privilege grants for the application role (API and worker).
--
-- Run as the schema owner (the migrator role) after every migration, with the app role name
-- substituted for __APP_ROLE__, e.g.:
--   sed 's/__APP_ROLE__/onboarding_app/g' deploy/db/grants.sql | psql "$MIGRATOR_DATABASE_URL"
--
-- Roles (created once by a DBA, passwords from the secret store):
--   onboarding_migrator  owns the schema; used only by the migration Job (Alembic)
--   onboarding_app       used by the API and worker; no DDL, no UPDATE/DELETE on records
--
-- The append-only triggers (migrations 0001-0003) stay as a second line of defence.

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO __APP_ROLE__;

-- Mutable workflow state, queue, idempotency and heartbeats.
GRANT SELECT, INSERT, UPDATE ON workflows, jobs, idempotency_records, worker_heartbeats TO __APP_ROLE__;

-- Records that must never change once written: insert and read only.
GRANT SELECT, INSERT ON audit_events, request_revisions, step_results, decisions TO __APP_ROLE__;

-- Ticket numbers.
GRANT USAGE, SELECT ON SEQUENCE workflow_ticket_seq TO __APP_ROLE__;

-- Readiness checks may read the migration version.
GRANT SELECT ON alembic_version TO __APP_ROLE__;
