#!/usr/bin/env sh
set -eu

echo "[entrypoint] Running database migrations..."
python manage.py migrate --noinput

echo "[entrypoint] Collecting static files..."
python manage.py collectstatic --noinput

echo "[entrypoint] Running Django deployment check..."
python manage.py check

echo "[entrypoint] Starting Gunicorn..."
exec gunicorn nextora_pos.wsgi:application \
  --bind 0.0.0.0:8000 \
  --workers "${GUNICORN_WORKERS:-3}" \
  --timeout 60 \
  --access-logfile - \
  --error-logfile -
