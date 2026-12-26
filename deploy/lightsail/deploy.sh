#!/usr/bin/env bash
# Safe AWS Lightsail Docker Compose deploy script with pre-deploy backup,
# image preservation, health check, and automatic rollback on failure.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/nx-landing-page}"
COMPOSE_FILE="${APP_DIR}/deploy/lightsail/docker-compose.lightsail.yml"
BRANCH="${DEPLOY_BRANCH:-production}"
STATIC_DIR="/var/www/nx-static"
HEALTH_URL="http://127.0.0.1:8000/api/licensing/health/"

cd "${APP_DIR}"

if [ ! -f ".env" ]; then
  echo "[deploy] ERROR: ${APP_DIR}/.env is missing. Refusing to deploy." >&2
  exit 1
fi

PREV_SHA="$(git rev-parse HEAD 2>/dev/null || echo '')"
echo "[deploy] Previous commit: ${PREV_SHA:-none}"

# Preserve previous working web image for instant rollback
if docker image inspect nx-landing-page-web:latest >/dev/null 2>&1; then
  docker tag nx-landing-page-web:latest nx-landing-page-web:previous
  echo "[deploy] Tagged current image as nx-landing-page-web:previous"
fi

echo "[deploy] Fetching ${BRANCH}..."
git fetch origin "${BRANCH}"
git checkout "${BRANCH}"
git reset --hard "origin/${BRANCH}"
NEW_SHA="$(git rev-parse HEAD)"
echo "[deploy] Deploying commit: ${NEW_SHA}"

echo "[deploy] Building new Docker image..."
docker compose -f "${COMPOSE_FILE}" build web

echo "[deploy] Ensuring PostgreSQL is running and healthy..."
docker compose -f "${COMPOSE_FILE}" up -d db
sleep 3

# Take a safety backup before applying migrations (best-effort on initial empty DB)
if [ -x "${APP_DIR}/deploy/lightsail/backup-db.sh" ]; then
  echo "[deploy] Running pre-migration DB backup..."
  "${APP_DIR}/deploy/lightsail/backup-db.sh" || echo "[deploy] WARNING: pre-migration backup skipped/failed (continuing if first deploy)."
fi

echo "[deploy] Running Django checks, migrations, and collectstatic..."
docker compose -f "${COMPOSE_FILE}" run --rm \
  -e SKIP_ENTRY_MIGRATE=true \
  -e SKIP_ENTRY_COLLECTSTATIC=true \
  web sh -c "python manage.py check && python manage.py migrate --noinput && python manage.py collectstatic --noinput"

echo "[deploy] Syncing collected static assets to ${STATIC_DIR}..."
mkdir -p "${STATIC_DIR}"
docker run --rm \
  -v nx_staticfiles_data:/from:ro \
  -v "${STATIC_DIR}:/to" \
  alpine sh -c "cp -a /from/. /to/ && chmod -R a+rX /to/"

echo "[deploy] Restarting web container..."
SKIP_ENTRY_MIGRATE=true SKIP_ENTRY_COLLECTSTATIC=true \
  docker compose -f "${COMPOSE_FILE}" up -d --no-deps web

echo "[deploy] Waiting for health check at ${HEALTH_URL}..."
for i in $(seq 1 12); do
  if curl -fsS "${HEALTH_URL}" >/dev/null; then
    echo "[deploy] Health check PASSED on attempt ${i}."
    echo "${PREV_SHA}" > "${APP_DIR}/.last_good_rollback_sha"
    docker image prune -f >/dev/null 2>&1 || true
    exit 0
  fi
  sleep 2
done

echo "[deploy] ERROR: Health check FAILED! Initiating automatic rollback..." >&2
if docker image inspect nx-landing-page-web:previous >/dev/null 2>&1; then
  docker tag nx-landing-page-web:previous nx-landing-page-web:latest
  SKIP_ENTRY_MIGRATE=true SKIP_ENTRY_COLLECTSTATIC=true \
    docker compose -f "${COMPOSE_FILE}" up -d --no-deps web
  echo "[deploy] Rolled back web container to nx-landing-page-web:previous" >&2
fi
if [ -n "${PREV_SHA}" ]; then
  git reset --hard "${PREV_SHA}"
  echo "[deploy] Rolled back git working tree to ${PREV_SHA}" >&2
fi
exit 1
