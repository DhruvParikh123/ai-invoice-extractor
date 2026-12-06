#!/usr/bin/env bash
# ==============================================================================
# Media Files Restore Script for AI Invoice Assistant
# Restores media archive to the application media directory.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(dirname "$SCRIPT_DIR")"

if [ "$#" -lt 1 ]; then
    echo "Usage: $0 <path_to_media_backup.tar.gz>"
    echo "Example: $0 backups/media/media_20261007_120000.tar.gz"
    exit 1
fi

BACKUP_FILE="$1"

if [ ! -f "$BACKUP_FILE" ]; then
    echo "Error: Backup file '$BACKUP_FILE' does not exist."
    exit 1
fi

echo "=========================================================="
echo "WARNING: Restoring will overwrite existing files in: ${APP_DIR}/media"
echo "Backup archive: $BACKUP_FILE"
echo "=========================================================="
read -p "Are you sure you want to proceed with media restore? (yes/no): " CONFIRM

if [ "$CONFIRM" != "yes" ]; then
    echo "Restore cancelled by user."
    exit 0
fi

echo "Extracting media files..."
tar -xzf "$BACKUP_FILE" -C "$APP_DIR"

echo "=== Media restore completed successfully ==="
