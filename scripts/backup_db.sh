#!/usr/bin/env bash
# ==============================================================================
# Database Backup Script for AI Invoice Assistant
# Supports MySQL & PostgreSQL with gzip compression and retention management.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(dirname "$SCRIPT_DIR")"
cd "$APP_DIR"
BACKUP_DIR="${APP_DIR}/backups/database"
DATE="$(date +"%Y%m%d_%H%M%S")"
RETENTION_DAYS=14

# Capture any CLI argument 1 or pre-set environment override before sourcing .env
CLI_DB_OVERRIDE="${1:-${DB_NAME:-}}"
CLI_ENGINE_OVERRIDE="${DB_ENGINE:-}"

# Source environment variables if .env exists
if [ -f "${APP_DIR}/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    source "${APP_DIR}/.env"
    set +a
fi

# Restore overrides if specified explicitly
if [ -n "$CLI_DB_OVERRIDE" ]; then
    DB_NAME="$CLI_DB_OVERRIDE"
fi
if [ -n "$CLI_ENGINE_OVERRIDE" ]; then
    DB_ENGINE="$CLI_ENGINE_OVERRIDE"
fi

DB_ENGINE="${DB_ENGINE:-django.db.backends.mysql}"
DB_NAME="${DB_NAME:-ai_invoice_production}"
DB_USER="${DB_USER:-ai_invoice_user}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
DB_PASSWORD="${DB_PASSWORD:-}"

mkdir -p "$BACKUP_DIR"

# Clean up partial or corrupted backup file if script terminates unexpectedly
trap 'if [ $? -ne 0 ] && [ -n "${BACKUP_FILE:-}" ] && [ -f "$BACKUP_FILE" ]; then rm -f "$BACKUP_FILE"; echo "Removed incomplete backup file: $BACKUP_FILE"; fi' EXIT

echo "=== Starting AI Invoice Assistant Database Backup ==="
echo "Timestamp: $DATE"
echo "Target DB: $DB_NAME ($DB_ENGINE on $DB_HOST:$DB_PORT)"

if [[ "$DB_ENGINE" == *"mysql"* ]]; then
    BACKUP_FILE="${BACKUP_DIR}/${DB_NAME}_mysql_${DATE}.sql.gz"
    echo "Dumping MySQL database..."
    MYSQL_PWD="$DB_PASSWORD" mysqldump \
        --host="$DB_HOST" \
        --port="$DB_PORT" \
        --user="$DB_USER" \
        --single-transaction \
        --quick \
        --routines \
        --triggers \
        "$DB_NAME" | gzip -9 > "$BACKUP_FILE"
else
    BACKUP_FILE="${BACKUP_DIR}/${DB_NAME}_postgres_${DATE}.sql.gz"
    echo "Dumping PostgreSQL database..."
    PGPASSWORD="$DB_PASSWORD" pg_dump \
        --host="$DB_HOST" \
        --port="$DB_PORT" \
        --username="$DB_USER" \
        --clean \
        --if-exists \
        "$DB_NAME" | gzip -9 > "$BACKUP_FILE"
fi

# Verify backup archive integrity and non-zero file size
if [ ! -s "$BACKUP_FILE" ] || ! gzip -t "$BACKUP_FILE" 2>/dev/null; then
    echo "ERROR: Backup creation failed or archive is corrupt ($BACKUP_FILE)."
    rm -f "$BACKUP_FILE"
    exit 1
fi

FILE_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
echo "Backup successfully created and verified: $BACKUP_FILE (Size: $FILE_SIZE)"

# Apply retention policy: remove backups older than $RETENTION_DAYS days
echo "Cleaning up backups older than ${RETENTION_DAYS} days..."
find "$BACKUP_DIR" -type f -name "*.sql.gz" -mtime +"$RETENTION_DAYS" -exec rm -f {} \;

echo "=== Database Backup Complete ==="
