#!/usr/bin/env bash
# Backup the Postgres volume data (logical dump) + encryption key note.
# Usage:
#   ./scripts/backup.sh [output_dir]     default: ./backups/<timestamp>
# Restore:
#   ./scripts/restore.sh <backup_dir>    see restore.sh
#
# The dump alone is NOT enough: Netcomply encrypts device credentials with
# NETCOMPLY_SECRET_ENCRYPTION_KEY (in .env). Back up that key too, or the
# restored credentials cannot be decrypted.
set -euo pipefail

OUT_DIR="${1:-./backups/$(date +%Y%m%d-%H%M%S)}"
mkdir -p "$OUT_DIR"

echo "Dumping database to $OUT_DIR/db.sql ..."
docker compose exec -T db pg_dump -U netcomply -d netcomply --clean --if-exists > "$OUT_DIR/db.sql"

# Copy the encryption key into a separate, clearly-marked file. The operator
# must move it to safe off-machine storage; never commit it.
if [ -f .env ] && grep -q '^NETCOMPLY_SECRET_ENCRYPTION_KEY=' .env; then
  grep '^NETCOMPLY_SECRET_ENCRYPTION_KEY=' .env > "$OUT_DIR/encryption-key.env"
  chmod 600 "$OUT_DIR/encryption-key.env" || true
  echo "Encryption key written to $OUT_DIR/encryption-key.env (keep OFF this machine, never commit)."
else
  echo "WARNING: NETCOMPLY_SECRET_ENCRYPTION_KEY not found in .env — credentials will be undecryptable after restore."
fi

echo "Backup complete: $OUT_DIR"
ls -lh "$OUT_DIR"
