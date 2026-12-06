 #!/usr/bin/env bash
# ==============================================================================
# Database Restore Script for AI Invoice Assistant
# Restores a compressed SQL dump into MySQL or PostgreSQL.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(dirname "$SCRIPT_DIR")"

cd "$APP_DIR"

if [ "$#" -lt 1 ]; then
    echo "Usage: $0 <path_to_backup_file.sql.gz> [target_database]"
    echo "Example: $0 backups/database/ai_invoice_staging_postgres_20261023_120000.sql.gz ai_invoice_restore_test"
    exit 1
fi

BACKUP_FILE="$1"

if [ ! -f "$BACKUP_FILE" ]; then
    echo "Error: Backup file '$BACKUP_FILE' does not exist."
    exit 1
fi

# Verify gzip archive integrity before touching the database
if ! gzip -t "$BACKUP_FILE" 2>/dev/null; then
    echo "FATAL: Backup file '$BACKUP_FILE' is not a valid, intact gzip archive. Aborting restore!"
    exit 1
fi

# Capture explicit target DB or environment override before sourcing .env
CLI_TARGET_OVERRIDE="${2:-${TARGET_DB:-}}"

# Source environment variables
if [ -f "${APP_DIR}/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    source "${APP_DIR}/.env"
    set +a
fi

# Target database selection: argument 2 overrides environment DB_NAME
TARGET_DB="${2:-${CLI_TARGET_OVERRIDE:-${DB_NAME:-ai_invoice_staging}}}"

DB_ENGINE="${DB_ENGINE:-django.db.backends.mysql}"
DB_USER="${DB_USER:-ai_invoice_user}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
DB_PASSWORD="${DB_PASSWORD:-}"

# Production overwrite protection (strictly case-insensitive)
LOWER_TARGET="$(echo "$TARGET_DB" | tr '[:upper:]' '[:lower:]')"
ACTIVE_DB="$(echo "${DB_NAME:-}" | tr '[:upper:]' '[:lower:]')"

# 1. Disposable test mode safeguard: strictly refuses to target active staging or production
if [ -n "${DISPOSABLE_TEST:-}" ]; then
    if [ -z "${2:-}" ]; then
        echo "FATAL: In disposable test mode, an explicit target database name must be provided as argument 2."
        exit 1
    fi
    if [ "$LOWER_TARGET" == "$ACTIVE_DB" ] || [[ "$LOWER_TARGET" == *"prod"* ]] || [[ "$LOWER_TARGET" == "ai_invoice_staging" ]] || [[ "$LOWER_TARGET" == "ai_invoice_db" ]]; then
        echo "FATAL: In disposable test mode, TARGET_DB cannot match the active database ($TARGET_DB). Aborting!"
        exit 1
    fi
elif [[ "$LOWER_TARGET" == *"prod"* ]] || [[ "$LOWER_TARGET" == "ai_invoice_db" ]]; then
    echo "=========================================================="
    echo "CRITICAL SAFETY WARNING: Target database is '$TARGET_DB'!"
    echo "You are about to restore over a PRODUCTION-named database!"
    echo "=========================================================="
    read -p "Type 'RESTORE_OVER_PRODUCTION' to proceed: " PROD_CONFIRM
    if [ "$PROD_CONFIRM" != "RESTORE_OVER_PRODUCTION" ]; then
        echo "Restore cancelled for safety."
        exit 1
    fi
else
    echo "=========================================================="
    echo "WARNING: Restoring will overwrite all data in database: $TARGET_DB"
    echo "Backup file: $BACKUP_FILE"
    echo "Target host: $DB_HOST:$DB_PORT"
    echo "=========================================================="
    if [ -t 0 ] && [ -z "${FORCE_RESTORE:-}" ]; then
        read -p "Are you sure you want to proceed? (yes/no): " CONFIRM
        if [ "$CONFIRM" != "yes" ]; then
            echo "Restore cancelled by user."
            exit 0
        fi
    fi
fi

echo "Restoring database into '$TARGET_DB'..."

if [[ "$DB_ENGINE" == *"mysql"* ]]; then
    gzip -dc "$BACKUP_FILE" | MYSQL_PWD="$DB_PASSWORD" mysql \
        --host="$DB_HOST" \
        --port="$DB_PORT" \
        --user="$DB_USER" \
        "$TARGET_DB"
else
    gzip -dc "$BACKUP_FILE" | PGPASSWORD="$DB_PASSWORD" psql \
        --host="$DB_HOST" \
        --port="$DB_PORT" \
        --username="$DB_USER" \
        --dbname="$TARGET_DB" \
        --set ON_ERROR_STOP=on
fi

echo "=== Database restore into '$TARGET_DB' completed successfully ==="
