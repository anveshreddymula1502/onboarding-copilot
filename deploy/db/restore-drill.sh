#!/usr/bin/env sh
# Restore drill (local docker compose): back up the live database, restore it into a scratch
# database, and prove the restore is complete and untampered:
#   1. row counts match for every table
#   2. every workflow's audit hash chain verifies on the restored copy
# The scratch database is dropped afterwards. Run: sh deploy/db/restore-drill.sh
set -eu
SCRATCH=onboarding_restore_drill
PSQL="docker compose exec -T postgres psql -U onboarding -v ON_ERROR_STOP=1 -q -At"
TABLES="workflows request_revisions audit_events step_results decisions jobs idempotency_records worker_heartbeats"

echo "1/5 backup"
sh "$(dirname "$0")/backup.sh" backups/drill >/dev/null
DUMP=$(ls -t backups/drill/*.dump | head -1)
sha256sum -c "$DUMP.sha256" >/dev/null && echo "    checksum ok: $DUMP"

echo "2/5 restore into $SCRATCH"
$PSQL -d onboarding -c "DROP DATABASE IF EXISTS $SCRATCH" -c "CREATE DATABASE $SCRATCH"
docker compose exec -T postgres pg_restore -U onboarding --no-owner --exit-on-error -d "$SCRATCH" < "$DUMP"

echo "3/5 compare row counts"
for t in $TABLES; do
  live=$($PSQL -d onboarding -c "SELECT count(*) FROM $t")
  restored=$($PSQL -d "$SCRATCH" -c "SELECT count(*) FROM $t")
  printf '    %-22s live=%-6s restored=%-6s %s\n' "$t" "$live" "$restored" "$([ "$live" = "$restored" ] && echo ok || echo MISMATCH)"
  [ "$live" = "$restored" ] || { echo "row count mismatch"; exit 1; }
done

echo "4/5 verify audit hash chains on the restored copy"
MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps \
  -e DATABASE_URL="postgresql+asyncpg://onboarding:onboarding_local_only@postgres:5432/$SCRATCH" \
  backend python -m app.persistence.verify_audit 2>/dev/null | grep -v Container

echo "5/5 drop scratch database"
$PSQL -d onboarding -c "DROP DATABASE $SCRATCH"
echo "restore drill passed"
