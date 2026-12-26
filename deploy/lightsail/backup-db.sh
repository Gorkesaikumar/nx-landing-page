#!/usr/bin/env bash
# Automated PostgreSQL backup script for AWS Lightsail -> local + AWS S3
# Cron example (daily 02:30 IST / 21:00 UTC):
#   0 21 * * * /opt/nx-landing-page/deploy/lightsail/backup-db.sh >> /var/log/nextora/backup.log 2>&1
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/nx-landing-page}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/nextora}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"
ENV_FILE="${APP_DIR}/.env"

if [ -f "${ENV_FILE}" ]; then
  set -a
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
  set +a
fi

DB_NAME="${POSTGRES_DB:-nextora_pos}"
DB_USER="${POSTGRES_USER:-nextora}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DUMP_FILE="${BACKUP_DIR}/${DB_NAME}_${TIMESTAMP}.dump"

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

echo "[backup] Starting pg_dump for ${DB_NAME} at ${TIMESTAMP}..."
docker exec nx_postgres pg_dump -U "${DB_USER}" -d "${DB_NAME}" -Fc --no-owner --no-acl > "${DUMP_FILE}"
chmod 600 "${DUMP_FILE}"

SIZE_BYTES="$(stat -c%s "${DUMP_FILE}")"
if [ "${SIZE_BYTES}" -lt 512 ]; then
  echo "[backup] ERROR: Backup file unexpectedly small (${SIZE_BYTES} bytes)!" >&2
  rm -f "${DUMP_FILE}"
  exit 1
fi

echo "[backup] Local backup saved: ${DUMP_FILE} (${SIZE_BYTES} bytes)"

if [ -n "${S3_BACKUP_BUCKET:-}" ]; then
  S3_DEST="s3://${S3_BACKUP_BUCKET}/postgres-backups/$(basename "${DUMP_FILE}")"
  echo "[backup] Uploading to ${S3_DEST} (AES256 SSE)..."
  aws s3 cp "${DUMP_FILE}" "${S3_DEST}" --sse AES256 --region "${AWS_S3_REGION_NAME:-ap-south-1}"
  echo "[backup] S3 upload complete."
else
  echo "[backup] NOTE: S3_BACKUP_BUCKET not set — skipping offsite upload."
fi

# Clean up local backups older than retention window
find "${BACKUP_DIR}" -name "${DB_NAME}_*.dump" -type f -mtime +"${RETENTION_DAYS}" -delete
echo "[backup] Retention cleanup complete (kept last ${RETENTION_DAYS} days)."
