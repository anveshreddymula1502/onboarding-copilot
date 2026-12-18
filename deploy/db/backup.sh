#!/usr/bin/env sh
# Logical backup of the onboarding database (custom format, compressed).
#
#   DATABASE_URL=postgresql://user:pass@host:5432/onboarding sh deploy/db/backup.sh backups/
#   sh deploy/db/backup.sh backups/        # local docker compose database
#
# Production: run from a scheduled Job with credentials from the secret store, write to
# versioned, encrypted object storage, and keep backups per docs/runbooks/backup-restore.md.
set -eu
OUT_DIR="${1:-backups}"
mkdir -p "$OUT_DIR"
FILE="$OUT_DIR/onboarding-$(date -u +%Y%m%dT%H%M%SZ).dump"

if [ -n "${DATABASE_URL:-}" ]; then
  pg_dump --format=custom --no-owner --no-privileges --dbname="$(echo "$DATABASE_URL" | sed 's/+asyncpg//')" --file="$FILE"
else
  docker compose exec -T postgres pg_dump -U onboarding --format=custom --no-owner --no-privileges onboarding > "$FILE"
fi
sha256sum "$FILE" > "$FILE.sha256"
echo "backup written: $FILE ($(wc -c < "$FILE") bytes)"
