#!/usr/bin/env bash
# Safe, repeatable EC2 deployment script with rollback tracking & health check
# Run from /var/www/nx-landing-page as user `nextora` (or via GitHub Actions)
set -euo pipefail

APP_DIR="/var/www/nx-landing-page"
BRANCH="${DEPLOY_BRANCH:-main}"
cd "${APP_DIR}"

if [ ! -f ".env" ]; then
  echo "ERROR: ${APP_DIR}/.env is missing. Refusing to deploy." >&2
  exit 1
fi

PREV_SHA="$(git rev-parse HEAD 2>/dev/null || echo '')"
echo "[deploy] Previous commit: ${PREV_SHA:-none}"

echo "[deploy] Fetching latest ${BRANCH}..."
git fetch origin "${BRANCH}"
git checkout "${BRANCH}"
git reset --hard "origin/${BRANCH}"

NEW_SHA="$(git rev-parse HEAD)"
echo "[deploy] Deploying commit: ${NEW_SHA}"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

.venv/bin/pip install --upgrade pip --quiet
.venv/bin/pip install -r requirements.txt --quiet

.venv/bin/python manage.py check
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py collectstatic --noinput

echo "[deploy] Restarting nextora-pos systemd service..."
sudo systemctl restart nextora-pos

echo "[deploy] Waiting for health check..."
for i in 1 2 3 4 5 6; do
  if curl -fsS http://127.0.0.1:8000/api/licensing/health/ >/dev/null; then
    echo "[deploy] Health check PASSED on attempt ${i}."
    echo "${PREV_SHA}" > .last_good_rollback_sha
    exit 0
  fi
  sleep 2
done

echo "[deploy] ERROR: Health check FAILED!" >&2
if [ -n "${PREV_SHA}" ]; then
  echo "[deploy] Rollback command: git reset --hard ${PREV_SHA} && sudo systemctl restart nextora-pos" >&2
fi
exit 1
