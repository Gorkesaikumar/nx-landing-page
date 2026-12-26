#!/usr/bin/env bash
# One-time provisioning script for AWS EC2 Ubuntu Server 24.04 LTS
# Run as ubuntu/sudo user: bash deploy/ec2/setup-ec2.sh
set -euo pipefail

APP_DIR="/var/www/nx-landing-page"
APP_USER="nextora"

echo "[1/7] Updating Ubuntu packages..."
sudo apt-get update -y
sudo DEBIAN_FRONTEND=noninteractive apt-get upgrade -y

echo "[2/7] Installing system packages (Python, Nginx, Certbot, Git, Fail2Ban, UFW, PostgreSQL client)..."
sudo apt-get install -y --no-install-recommends \
  git curl nginx certbot python3-certbot-nginx \
  python3 python3-venv python3-pip libpq-dev \
  ufw fail2ban

echo "[3/7] Creating non-root application user..."
if ! id -u "${APP_USER}" >/dev/null 2>&1; then
  sudo useradd --system --create-home --shell /bin/bash --groups www-data "${APP_USER}"
fi

echo "[4/7] Preparing application directory ${APP_DIR}..."
sudo mkdir -p "${APP_DIR}"
sudo chown -R "${APP_USER}:www-data" "${APP_DIR}"
sudo chmod 750 "${APP_DIR}"

echo "[5/7] Configuring UFW firewall (22, 80, 443 only)..."
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw --force enable

echo "[6/7] Enabling Fail2Ban for SSH protection..."
sudo systemctl enable --now fail2ban

echo "[7/7] Setup complete."
echo "Next steps:"
echo "  1. Clone repo as ${APP_USER}: sudo -u ${APP_USER} git clone https://github.com/Gorkesaikumar/nx-landing-page.git ${APP_DIR}"
echo "  2. Create ${APP_DIR}/.env (chmod 600, chown ${APP_USER}:www-data)"
echo "  3. Install venv & run initial deploy: sudo -u ${APP_USER} bash ${APP_DIR}/deploy/ec2/deploy.sh"
echo "  4. Install systemd unit: sudo cp ${APP_DIR}/deploy/ec2/nextora-pos.service /etc/systemd/system/ && sudo systemctl enable --now nextora-pos"
echo "  5. Install Nginx config & obtain TLS via Certbot (see NX_AWS_DEPLOYMENT_REPORT.md)"
