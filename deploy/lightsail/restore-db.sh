#!/usr/bin/env bash
# Safe PostgreSQL restore script from local .dump file or S3 path
# Usage:
#   ./restore-db.sh /var/backups/nextora/nextora_pos_20261225T210000Z.dump
#   ./restore-db.sh s3://your-bucket/postgres-backups/nextora_pos_20261225T210000Z.dump
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "Usage: $0 <local-dump-path | s3://bucket/key.dump>" >&2
  exit 1
fi

SOURCE_ARG="$1"
APP_DIR="${APP_DIR:-/opt/nx-landing-page}"
ENV_FILE="${APP_DIR}/.env"

if [ -f "${ENV_FILE}" ]; then
  set -a
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
  set +a
fi

DB_NAME="${POSTGRES_DB:-nextora_pos}"
DB_USER="${POSTGRES_USER:-nextora}"
TEMP_FILE=""

cleanup() {
  if [ -n "${TEMP_FILE}" ] && [ -f "${TEMP_FILE}" ]; then
    rm -f "${TEMP_FILE}"
  fi
}
trap cleanup EXIT

if [[ "${SOURCE_ARG}" == s3://* ]]; then
  TEMP_FILE="$(mktemp /tmp/nx_restore_XXXXXX.dump)"
  echo "[restore] Downloading ${SOURCE_ARG}..."
  aws s3 cp "${SOURCE_ARG}" "${TEMP_FILE}" --region "${AWS_S3_REGION_NAME:-ap-south-1}"
  DUMP_FILE="${TEMP_FILE}"
else
  DUMP_FILE="${SOURCE_ARG}"
fi

if [ ! -f "${DUMP_FILE}" ]; then
  echo "[restore] ERROR: Dump file not found: ${DUMP_FILE}" >&2
  exit 1
fi

echo "[restore] Verifying archive integrity with pg_restore --list..."
docker exec -i nx_postgres pg_restore --list < "${DUMP_FILE}" >/dev/null
echo "[restore] Archive integrity OK."

read -r -p "WARNING: This will overwrite database '${DB_NAME}'. Continue? (yes/no): " CONFIRM
if [ "${CONFIRM}" != "yes" ]; then
  echo "[restore] Cancelled."
  exit 0
fi

echo "[restore] Stopping web container briefly..."
docker stop nx_web >/dev/null 2>&1 || true

echo "[restore] Restoring ${DUMP_FILE} into ${DB_NAME}..."
docker exec -i nx_postgres pg_restore -U "${DB_USER}" -d "${DB_NAME}" \
  --clean --if-exists --no-owner --no-acl < "${DUMP_FILE}"

echo "[restore] Restarting web container..."
docker start nx_web >/dev/null
sleep 3
curl -fsS http://127.0.0.1:8000/api/licensing/health/ >/dev/null
echo "[restore] Restore complete and health check PASSED."
