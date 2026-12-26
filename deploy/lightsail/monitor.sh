#!/usr/bin/env bash
# Lightweight health, memory & disk monitor for AWS Lightsail (2 GB RAM / 60 GB SSD)
# Cron example (every 5 minutes):
#   */5 * * * * /opt/nx-landing-page/deploy/lightsail/monitor.sh >> /var/log/nextora/monitor.log 2>&1
set -euo pipefail

HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/api/licensing/health/}"
DISK_THRESHOLD="${DISK_THRESHOLD:-85}"
MEM_THRESHOLD="${MEM_THRESHOLD:-90}"
NOW="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

DISK_PCT="$(df -P / | awk 'NR==2 {gsub("%",""); print $5}')"
MEM_PCT="$(free | awk '/Mem:/ {printf("%d", ($3/$2)*100)}')"
SWAP_USED="$(free -m | awk '/Swap:/ {print $3}')"

HTTP_OK="OK"
if ! curl -fsS --max-time 5 "${HEALTH_URL}" >/dev/null; then
  HTTP_OK="FAIL"
fi

echo "${NOW} health=${HTTP_OK} disk=${DISK_PCT}% mem=${MEM_PCT}% swap=${SWAP_USED}MB"

if [ "${HTTP_OK}" != "OK" ]; then
  echo "${NOW} ALERT: Health check failed at ${HEALTH_URL}" >&2
  exit 1
fi
if [ "${DISK_PCT}" -ge "${DISK_THRESHOLD}" ]; then
  echo "${NOW} ALERT: Disk usage ${DISK_PCT}% >= ${DISK_THRESHOLD}%" >&2
fi
if [ "${MEM_PCT}" -ge "${MEM_THRESHOLD}" ]; then
  echo "${NOW} ALERT: Memory usage ${MEM_PCT}% >= ${MEM_THRESHOLD}%" >&2
fi
