# `nx-landing-page` — AWS EC2 Production Deployment Report

> **Date:** 2026-12-25  
> **Repository:** `https://github.com/Gorkesaikumar/nx-landing-page.git` (`main`)  
> **Companion Audit:** [NX_DEPLOYMENT_AUDIT.md](file:///d:/nx-landing-page/NX_DEPLOYMENT_AUDIT.md)  
> **Honest Status:** **All EC2 production artifacts are built and validated locally. Live EC2 provisioning/deployment has NOT been executed yet** because AWS CLI has no configured credentials (`NoCredentials`) and no EC2 host/SSH key has been provided in this environment.

---

## 1. Recommended AWS EC2 Architecture

- **Region:** `ap-south-1` (Mumbai — lowest latency for Indian merchants & Cashfree PG)
- **Instance Type:** `t3.small` (2 vCPU, 2 GB RAM, 20 GB gp3 EBS) — handles Gunicorn (3 workers) + Nginx + PostgreSQL smoothly; `t3.micro` works for low traffic with a 2 GB swapfile
- **OS:** Ubuntu Server 24.04 LTS (64-bit)
- **Public IP:** Elastic IP attached to the EC2 instance
- **Domain:** `products.nextoracreations.co.in` (`A` record → Elastic IP)
- **App Directory:** `/var/www/nx-landing-page` (owned by non-root user `nextora:www-data`)
- **Runtime:** Python 3.12 virtualenv + Gunicorn `23.0.0` (`127.0.0.1:8000`) managed by `systemd`
- **Reverse Proxy:** Nginx (TLS 1.2/1.3 via Let's Encrypt Certbot, gzip, `/static/` 30d immutable cache, rate limits on `/api/` and OTP endpoints, blocks `.env`/`.git`/`*.sqlite3`/`*.pem`/`*.key`)

### Security Group Rules

| Type | Port | Source | Purpose |
|---|---|---|---|
| SSH | `22` | Your Admin IP `/32` ONLY | Administration / GitHub Actions |
| HTTP | `80` | `0.0.0.0/0` | Redirects to HTTPS + ACME Certbot |
| HTTPS | `443` | `0.0.0.0/0` | Public traffic, Cashfree webhooks, Mobile API |

Ports `8000` (Gunicorn) and `5432` (PostgreSQL) are **never** opened publicly.

---

## 2. Deployment Files Created

| File | Purpose |
|---|---|
| [NX_DEPLOYMENT_AUDIT.md](file:///d:/nx-landing-page/NX_DEPLOYMENT_AUDIT.md) | Phase 1 framework, route, env, and AWS access audit |
| [nextora-pos.service](file:///d:/nx-landing-page/deploy/ec2/nextora-pos.service) | `systemd` service running Gunicorn as non-root `nextora` on `127.0.0.1:8000` |
| [setup-ec2.sh](file:///d:/nx-landing-page/deploy/ec2/setup-ec2.sh) | One-time Ubuntu 24.04 provisioning (packages, user, UFW, Fail2Ban) |
| [deploy.sh](file:///d:/nx-landing-page/deploy/ec2/deploy.sh) | Repeatable deploy script with rollback SHA capture & health check |
| [nginx-ec2.conf](file:///d:/nx-landing-page/deploy/ec2/nginx-ec2.conf) | Production Nginx config with gzip, security headers, caching & rate limits |
| [deploy-ec2.yml](file:///d:/nx-landing-page/.github/workflows/deploy-ec2.yml) | GitHub Actions CI (`check` + 22 tests) → SSH deploy to EC2 |
| [requirements.txt](file:///d:/nx-landing-page/requirements.txt) | Pinned production Python dependencies |
| [.env.example](file:///d:/nx-landing-page/.env.example) | Complete env var reference (no secrets) |

---

## 3. Initial EC2 Deployment Commands

After launching your Ubuntu 24.04 LTS EC2 instance, attaching an Elastic IP, and pointing `products.nextoracreations.co.in` → Elastic IP:

```bash
# 1. SSH into EC2 and run one-time provisioning
ssh -i ~/.ssh/your-key.pem ubuntu@<ELASTIC_IP>
curl -fsSL https://raw.githubusercontent.com/Gorkesaikumar/nx-landing-page/main/deploy/ec2/setup-ec2.sh | bash

# 2. Clone repo as non-root user
sudo -u nextora git clone https://github.com/Gorkesaikumar/nx-landing-page.git /var/www/nx-landing-page

# 3. Create production .env (never commit to Git)
sudo cp /var/www/nx-landing-page/.env.example /var/www/nx-landing-page/.env
sudo chown nextora:www-data /var/www/nx-landing-page/.env
sudo chmod 600 /var/www/nx-landing-page/.env
sudo nano /var/www/nx-landing-page/.env

# 4. Run initial deployment (creates .venv, installs deps, migrates, collectstatic)
sudo -u nextora bash /var/www/nx-landing-page/deploy/ec2/deploy.sh

# 5. Install and enable systemd service (survives reboot)
sudo cp /var/www/nx-landing-page/deploy/ec2/nextora-pos.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nextora-pos

# 6. Install Nginx config & enable HTTPS via Certbot
sudo cp /var/www/nx-landing-page/deploy/ec2/nginx-ec2.conf /etc/nginx/sites-available/nx-landing-page
sudo ln -sf /etc/nginx/sites-available/nx-landing-page /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo certbot --nginx -d products.nextoracreations.co.in
sudo nginx -t && sudo systemctl reload nginx

# 7. Create staff admin login
sudo -u nextora /var/www/nx-landing-page/.venv/bin/python /var/www/nx-landing-page/manage.py createsuperuser
```

---

## 4. Operations, Rollback & Troubleshooting Commands

- **Future manual update:** `sudo -u nextora bash /var/www/nx-landing-page/deploy/ec2/deploy.sh`
- **Restart Gunicorn:** `sudo systemctl restart nextora-pos`
- **Validate & reload Nginx:** `sudo nginx -t && sudo systemctl reload nginx`
- **Test SSL auto-renewal:** `sudo certbot renew --dry-run`
- **Inspect Gunicorn logs:** `sudo journalctl -u nextora-pos -n 100 --no-pager`
- **Inspect Nginx errors:** `sudo tail -n 100 /var/log/nginx/error.log`
- **Rollback to previous commit:**
  ```bash
  cd /var/www/nx-landing-page
  PREV=$(cat .last_good_rollback_sha)
  sudo -u nextora git reset --hard "$PREV"
  sudo -u nextora .venv/bin/python manage.py collectstatic --noinput
  sudo systemctl restart nextora-pos
  ```

---

## 5. GitHub Actions Secrets Required

In GitHub → **Settings → Secrets and variables → Actions**, add:
- `EC2_HOST`: Elastic IP or `products.nextoracreations.co.in`
- `EC2_USERNAME`: `ubuntu` (with passwordless sudo for `nextora` deploy & `systemctl restart nextora-pos` / `nginx`)
- `EC2_SSH_PRIVATE_KEY`: private SSH key authorized on the EC2 instance
- `EC2_PORT`: `22` (optional)

---

## 6. Monitoring & Backups

- Enable **CloudWatch** basic CPU/Network/Status checks (plus alarm on `StatusCheckFailed >= 1`).
- Use **Amazon RDS PostgreSQL** or daily `pg_dump` cron to S3 / offsite backup (if using SQLite initially, back up `/var/www/nx-landing-page/db.sqlite3` via `sqlite3 .backup`).
- Set `LICENSING_OTP_PROVIDER` to a real SMS/WhatsApp provider and rotate your Cashfree production Secret Key before taking live orders.
