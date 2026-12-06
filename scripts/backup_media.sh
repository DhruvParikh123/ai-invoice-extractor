#!/usr/bin/env bash
# ==============================================================================
# Media Files Backup Script for AI Invoice Assistant
# Archives uploaded invoices, receipts, and OCR artifacts with retention.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(dirname "$SCRIPT_DIR")"
MEDIA_DIR="${APP_DIR}/media"
BACKUP_DIR="${APP_DIR}/backups/media"
DATE="$(date +"%Y%m%d_%H%M%S")"
RETENTION_DAYS=14

mkdir -p "$BACKUP_DIR"

if [ ! -d "$MEDIA_DIR" ]; then
    echo "Warning: Media directory '$MEDIA_DIR' does not exist. Nothing to backup."
    exit 0
fi

BACKUP_FILE="${BACKUP_DIR}/media_${DATE}.tar.gz"

echo "=== Starting AI Invoice Media Backup ==="
echo "Source: $MEDIA_DIR"
echo "Target: $BACKUP_FILE"

# Create compressed tar archive
tar -czf "$BACKUP_FILE" -C "$APP_DIR" media

FILE_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
echo "Media backup successfully created: $BACKUP_FILE (Size: $FILE_SIZE)"

# Cleanup backups older than RETENTION_DAYS
echo "Cleaning up media backups older than ${RETENTION_DAYS} days..."
find "$BACKUP_DIR" -type f -name "media_*.tar.gz" -mtime +"$RETENTION_DAYS" -exec rm -f {} \;

echo "=== Media Backup Complete ==="
