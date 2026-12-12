#!/bin/sh
# Database backup for the production stack: compressed pg_dump into ./backups, keeping the last 14.
# Schedule it daily (e.g. cron: 15 3 * * * cd /srv/resolveai && ./deploy/backup.sh).
# Uploaded files live in the `storage` volume; back that up with your volume or VM snapshots.
set -eu
cd "$(dirname "$0")/.."
set -a; . ./.env.production; set +a
mkdir -p backups
f="backups/resolveai-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner | gzip > "$f"
ls -1t backups/resolveai-*.sql.gz | tail -n +15 | xargs -r rm --
echo "Backup written: $f"
# Restore: gunzip -c backups/<file>.sql.gz | docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"
