#!/usr/bin/env bash
# One-time provisioning script for AWS Lightsail Ubuntu 24.04 LTS (2 vCPU / 2 GB RAM / 60 GB SSD)
# Run as root or with sudo: sudo bash setup-lightsail.sh
set -euo pipefail

APP_DIR="/opt/nx-landing-page"
STATIC_DIR="/var/www/nx-static"
MEDIA_DIR="/var/www/nx-media"
BACKUP_DIR="/var/backups/nextora"
LOG_DIR="/var/log/nextora"

echo "[1/7] Updating OS packages..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get upgrade -y
apt-get install -y --no-install-recommends \
  ca-certificates curl gnupg git ufw fail2ban nginx \
  certbot python3-certbot-nginx logrotate cron jq unzip

echo "[2/7] Configuring 2 GB swapfile (critical safety buffer on 2 GB RAM)..."
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  sysctl -w vm.swappiness=10
  echo 'vm.swappiness=10' > /etc/sysctl.d/99-nextora-swap.conf
fi

echo "[3/7] Installing Docker Engine + Compose plugin..."
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  chmod a+r /etc/apt/keyrings/docker.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
fi

echo "[4/7] Installing AWS CLI v2 (for S3 database backups)..."
if ! command -v aws >/dev/null 2>&1; then
  curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
  unzip -q -o /tmp/awscliv2.zip -d /tmp
  /tmp/aws/install --update
  rm -rf /tmp/aws /tmp/awscliv2.zip
fi

echo "[5/7] Creating application directories..."
mkdir -p "${APP_DIR}" "${STATIC_DIR}" "${MEDIA_DIR}" "${BACKUP_DIR}" "${LOG_DIR}" /var/www/certbot
chmod 755 "${STATIC_DIR}" "${MEDIA_DIR}"
chmod 700 "${BACKUP_DIR}"
if id ubuntu >/dev/null 2>&1; then
  usermod -aG docker ubuntu
  chown -R ubuntu:ubuntu "${APP_DIR}" "${LOG_DIR}"
fi

echo "[6/7] Configuring UFW firewall and Fail2Ban..."
ufw --force reset
ufw default deny incoming
ufw default allow outgoing
ufw allow OpenSSH
ufw allow 'Nginx Full'
ufw --force enable

cat > /etc/fail2ban/jail.d/nextora.local <<'EOF'
[sshd]
enabled = true
port    = ssh
maxretry = 5
bantime  = 1h
findtime = 10m

[nginx-http-auth]
enabled = true
EOF
systemctl enable --now fail2ban
systemctl restart fail2ban

echo "[7/7] Configuring logrotate for Nextora logs..."
cat > /etc/logrotate.d/nextora <<'EOF'
/var/log/nextora/*.log {
    daily
    missingok
    rotate 14
    compress
    delaycompress
    notifempty
    copytruncate
}
EOF

echo "=== Lightsail setup complete! ==="
echo "Next steps:"
echo "  1. Also restrict port 22 to your Admin IP in the AWS Lightsail Networking firewall."
echo "  2. Clone repo to ${APP_DIR} and create ${APP_DIR}/.env (chmod 600)."
echo "  3. Add SSH key auth and disable PasswordAuthentication in /etc/ssh/sshd_config."
echo "  4. Schedule cron jobs for backup-db.sh (daily 02:30 IST) and monitor.sh (every 5 min)."
