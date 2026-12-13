#!/usr/bin/env bash
# Restore a backup made by backup.sh into the running stack.
# Usage:
#   ./scripts/restore.sh <backup_dir> [--yes]
#
# This drops and recreates the public schema in the `netcomply` database
# inside the db container. It is destructive: pass --yes to confirm, or
# type CONFIRM at the prompt.
set -euo pipefail

BACKUP_DIR="${1:?Usage: restore.sh <backup_dir> [--yes]}"
CONFIRM="${2:-}"

if [ ! -f "$BACKUP_DIR/db.sql" ]; then
  echo "No db.sql in $BACKUP_DIR" >&2
  exit 1
fi

if [ "$CONFIRM" != "--yes" ]; then
  read -r -p "Restore $BACKUP_DIR/db.sql into the netcomply database? Type CONFIRM: " answer
  [ "$answer" = "CONFIRM" ] || { echo "Aborted."; exit 1; }
fi

echo "Restoring from $BACKUP_DIR/db.sql ..."
# psql with ON_ERROR_STOP so a bad dump fails loudly instead of half-restoring.
docker compose exec -T db psql -U netcomply -d netcomply -v ON_ERROR_STOP=1 < "$BACKUP_DIR/db.sql"

if [ -f "$BACKUP_DIR/encryption-key.env" ]; then
  echo "IMPORTANT: set NETCOMPLY_SECRET_ENCRYPTION_KEY in .env from $BACKUP_DIR/encryption-key.env (same value as at backup time), then: docker compose up -d --build"
else
  echo "IMPORTANT: no encryption-key.env in backup — ensure .env still has the original NETCOMPLY_SECRET_ENCRYPTION_KEY."
fi
echo "Restore complete."
