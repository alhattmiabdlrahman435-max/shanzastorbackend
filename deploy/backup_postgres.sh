#!/bin/bash
# Automated daily PostgreSQL backup script for SHANZA production server.
# Schedule via cron: 0 3 * * * /opt/shanza/dashboard/deploy/backup_postgres.sh
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/var/backups/shanza}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"

if [ -z "${DATABASE_URL:-}" ]; then
  echo "ERROR: DATABASE_URL is required" >&2
  exit 1
fi

OUT_FILE="$BACKUP_DIR/shanza_${TIMESTAMP}.sql.gz"
pg_dump "$DATABASE_URL" --no-owner --no-privileges | gzip -9 > "$OUT_FILE"
find "$BACKUP_DIR" -name "shanza_*.sql.gz" -mtime +"$RETENTION_DAYS" -delete
echo "Backup written to $OUT_FILE"
