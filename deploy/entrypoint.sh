#!/usr/bin/env sh
set -eu

if [ "${SKIP_ENTRY_MIGRATE:-false}" != "true" ]; then
  echo "[entrypoint] Running database migrations..."
  python manage.py migrate --noinput
fi

if [ "${SKIP_ENTRY_COLLECTSTATIC:-false}" != "true" ]; then
  echo "[entrypoint] Collecting static files..."
  python manage.py collectstatic --noinput
fi

echo "[entrypoint] Running Django deployment check..."
python manage.py check

echo "[entrypoint] Starting Gunicorn..."
exec gunicorn nextora_pos.wsgi:application \
  --bind 0.0.0.0:8000 \
  --worker-class "${GUNICORN_WORKER_CLASS:-gthread}" \
  --workers "${GUNICORN_WORKERS:-2}" \
  --threads "${GUNICORN_THREADS:-2}" \
  --timeout "${GUNICORN_TIMEOUT:-60}" \
  --keep-alive 5 \
  --max-requests "${GUNICORN_MAX_REQUESTS:-1000}" \
  --max-requests-jitter "${GUNICORN_MAX_REQUESTS_JITTER:-100}" \
  --access-logfile - \
  --error-logfile -
