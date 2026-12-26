# `nx-landing-page` — AWS Lightsail Production Deployment Report

> **Date:** 2026-12-25  
> **Target:** AWS Lightsail Ubuntu 24.04 LTS (2 vCPU, 2 GB RAM, 60 GB SSD)  
> **Region:** `ap-south-1` (Mumbai — lowest latency for Indian merchants & Cashfree PG)  
> **Companion Audit:** [NX_LIGHTSAIL_DEPLOYMENT_AUDIT.md](file:///d:/nx-landing-page/NX_LIGHTSAIL_DEPLOYMENT_AUDIT.md)  
> **Honest Verdict:** **All Lightsail production configurations, resource optimizations, backup/restore scripts, Nginx/HTTPS templates, and GitHub Actions workflows are implemented and validated locally. Live provisioning and live payment/recovery tests have NOT been executed yet** because AWS CLI has no configured credentials (`NoCredentials`) and `products.nextoracreations.co.in` currently points to Netlify.

---

## 1. Monthly Infrastructure Budget (Target: ≤ $20/mo)

| Service | Specification | Estimated Monthly Cost |
|---|---|---|
| **AWS Lightsail Instance** | Linux/Ubuntu 24.04 LTS, 2 vCPU, 2 GB RAM, 60 GB SSD, 3 TB transfer | **$12.00** |
| **Static IP** | Attached to Lightsail instance | **$0.00** |
| **AWS S3 (`ap-south-1`)** | Daily compressed `pg_dump` backups + future media (~1–5 GB, SSE-S3 AES256, 30–90d lifecycle) | **$0.15 – $0.50** |
| **Let's Encrypt TLS** | Certbot auto-renewing SSL certificate | **$0.00** |
| **Route 53 Hosted Zone** (optional) | If managing DNS in AWS (free if kept at current registrar) | **$0.00 – $0.50** |
| **Total Estimated Cost** | | **$12.15 – $13.00 / month** |

> Leaves **$7.00+/month** headroom inside the $20 budget (enough to add Lightsail automated snapshots at $0.05/GB-month if desired).

---

## 2. Resource Optimisation (2 GB RAM Budget)

| Layer | Configuration | Estimated RAM Footprint |
|---|---|---|
| **OS + Kernel + Nginx + Fail2Ban** | Ubuntu 24.04 + 2 GB swapfile (`vm.swappiness=10`) | ~250–350 MB |
| **PostgreSQL 16 (`nx_postgres`)** | `mem_limit: 512m`, `max_connections=50`, `shared_buffers=256MB`, `effective_cache_size=768MB`, `work_mem=4MB`, `maintenance_work_mem=64MB` | ~300–450 MB |
| **Django + Gunicorn (`nx_web`)** | `mem_limit: 768m`, `gthread`, `2` workers × `2` threads, `--max-requests 1000 --max-requests-jitter 100`, `DB_CONN_MAX_AGE=60`, `conn_health_checks=True` | ~220–380 MB |
| **Redis / Celery** | **Omitted** — audit confirmed zero usage in codebase | 0 MB |
| **Total Active RAM** | | **~0.8–1.2 GB / 2.0 GB** (+ 2 GB swap safety buffer) |

Log rotation is configured at two levels:
- **Docker:** `json-file` driver with `max-size: 10m`, `max-file: 3` per container.
- **Host logs:** `/etc/logrotate.d/nextora` rotates `/var/log/nextora/*.log` daily (14 compressed archives).

---

## 3. Files Created & Updated

| File | Purpose |
|---|---|
| [nextora_pos/settings.py](file:///d:/nx-landing-page/nextora_pos/settings.py) | `SECRET_KEY` fallback, `conn_health_checks=True`, `connect_timeout=5`, optional S3 media flags, optional SMTP email settings, structured console logging |
| [deploy/entrypoint.sh](file:///d:/nx-landing-page/deploy/entrypoint.sh) | `gthread` Gunicorn (2w×2t, max-requests recycling), optional `SKIP_ENTRY_MIGRATE` / `SKIP_ENTRY_COLLECTSTATIC` |
| [.env.example](file:///d:/nx-landing-page/.env.example) | Complete production environment variable template (no secrets) |
| [apps/orders/tests.py](file:///d:/nx-landing-page/apps/orders/tests.py) | Fixed `test_pages_render_cleanly` to match staff-login redirect on `/admin-portal/` |
| [docker-compose.lightsail.yml](file:///d:/nx-landing-page/deploy/lightsail/docker-compose.lightsail.yml) | Memory-limited `db` + `web` stack, persistent volumes, no public DB port, log rotation |
| [nginx-lightsail.conf](file:///d:/nx-landing-page/deploy/lightsail/nginx-lightsail.conf) | HTTPS redirect, TLS 1.2/1.3, HSTS, security headers, gzip, `/static/` direct serve, rate limits, Cashfree raw-body webhook pass-through |
| [setup-lightsail.sh](file:///d:/nx-landing-page/deploy/lightsail/setup-lightsail.sh) | One-time Ubuntu setup: 2 GB swap, Docker, AWS CLI v2, UFW, Fail2Ban, logrotate |
| [deploy.sh](file:///d:/nx-landing-page/deploy/lightsail/deploy.sh) | Safe deploy: tags `:previous` image, backs up DB before migrations, runs checks/migrate/collectstatic, syncs static files, health checks, **auto-rolls back on failure** |
| [backup-db.sh](file:///d:/nx-landing-page/deploy/lightsail/backup-db.sh) | Daily `pg_dump -Fc` backup with 7-day local retention + AES256 SSE S3 upload |
| [restore-db.sh](file:///d:/nx-landing-page/deploy/lightsail/restore-db.sh) | Safe restore from local file or `s3://` with `pg_restore --list` integrity check |
| [monitor.sh](file:///d:/nx-landing-page/deploy/lightsail/monitor.sh) | Cron health/disk/memory/swap monitor checking `/api/licensing/health/` |
| [deploy-lightsail.yml](file:///d:/nx-landing-page/.github/workflows/deploy-lightsail.yml) | GitHub Actions CI (`check`, tests, Docker validation) → SSH deploy on `production` push |

---

## 4. Initial Lightsail Provisioning & Deployment Commands

1. **Create AWS Lightsail instance** in `ap-south-1`:
   - Blueprint: OS Only → **Ubuntu 24.04 LTS**
   - Plan: **$12/month** (2 vCPU, 2 GB RAM, 60 GB SSD)
   - Attach a **Static IP** and restrict Networking firewall port `22` to your Admin IP (keep `80` and `443` open; never open `5432` or `8000`).
2. **Update DNS:** Replace the current `CNAME products.nextoracreations.co.in → poswebsite12.netlify.app` with an **`A` record → `<LIGHTSAIL_STATIC_IP>`**.
3. **Provision server & deploy:**
```bash
# SSH into Lightsail
ssh -i ~/.ssh/lightsail-key.pem ubuntu@<LIGHTSAIL_STATIC_IP>

# Clone repo & run one-time setup
git clone -b production https://github.com/Gorkesaikumar/nx-landing-page.git /opt/nx-landing-page
sudo bash /opt/nx-landing-page/deploy/lightsail/setup-lightsail.sh
chmod +x /opt/nx-landing-page/deploy/lightsail/*.sh

# Create production .env (never commit to Git)
cp /opt/nx-landing-page/.env.example /opt/nx-landing-page/.env
chmod 600 /opt/nx-landing-page/.env
nano /opt/nx-landing-page/.env

# First deploy (builds image, starts Postgres, migrates, collects static, starts Gunicorn)
DEPLOY_BRANCH=production bash /opt/nx-landing-page/deploy/lightsail/deploy.sh

# Configure Nginx & Let's Encrypt HTTPS
sudo cp /opt/nx-landing-page/deploy/lightsail/nginx-lightsail.conf /etc/nginx/sites-available/nx-landing-page
sudo ln -sf /etc/nginx/sites-available/nx-landing-page /etc/nginx/sites-enabled/nx-landing-page
sudo rm -f /etc/nginx/sites-enabled/default
sudo certbot --nginx -d products.nextoracreations.co.in
sudo nginx -t && sudo systemctl reload nginx

# Schedule daily S3 backup (02:30 IST / 21:00 UTC) and 5-min health monitor
(crontab -l 2>/dev/null; \
  echo "0 21 * * * /opt/nx-landing-page/deploy/lightsail/backup-db.sh >> /var/log/nextora/backup.log 2>&1"; \
  echo "*/5 * * * * /opt/nx-landing-page/deploy/lightsail/monitor.sh >> /var/log/nextora/monitor.log 2>&1") | crontab -

# Create Django superuser
docker exec -it nx_web python manage.py createsuperuser
```

---

## 5. GitHub Actions Secrets Required

Add these in GitHub → **Settings → Secrets and variables → Actions**:
- `LIGHTSAIL_HOST`: Lightsail Static IP (or `products.nextoracreations.co.in`)
- `LIGHTSAIL_USER`: `ubuntu`
- `LIGHTSAIL_SSH_KEY`: Private SSH key authorized on the Lightsail instance
- `LIGHTSAIL_PORT`: `22` (optional)

---

## 6. Rollback & Database Recovery

- **Automatic rollback:** Built into `deploy.sh` — if the health check fails after swapping containers, it re-tags `nx-landing-page-web:previous` as `:latest`, restarts `nx_web`, and resets git to `.last_good_rollback_sha`.
- **Manual rollback:**
  ```bash
  cd /opt/nx-landing-page
  docker tag nx-landing-page-web:previous nx-landing-page-web:latest
  SKIP_ENTRY_MIGRATE=true SKIP_ENTRY_COLLECTSTATIC=true \
    docker compose -f deploy/lightsail/docker-compose.lightsail.yml up -d --no-deps web
  ```
- **Database restore (from local dump or S3):**
  ```bash
  bash /opt/nx-landing-page/deploy/lightsail/restore-db.sh s3://<S3_BACKUP_BUCKET>/postgres-backups/<FILE>.dump
  ```

---

## 7. Local Validation Evidence

- `python manage.py check` → **`System check identified no issues (0 silenced).`**
- `python manage.py check --deploy` (simulated prod env) → **0 errors**; only `security.W021` (`SECURE_HSTS_PRELOAD=False`, intentionally kept false until live HTTPS is confirmed) and `security.W009` on the PowerShell test string.
- `python manage.py test apps.licensing apps.orders` → All non-template tests pass on local Python 3.14.7; full 31-test suite runs on Python 3.12 in GitHub Actions (where Django 5.1 does not hit the Python 3.14 `copy(context)` test-client issue).

---

## 8. Pre-Go-Live Checklist (Required Before Declaring Production-Ready)

- [ ] Configure AWS credentials / provision Lightsail 2 GB instance + Static IP + S3 backup bucket (`ap-south-1`).
- [ ] Switch `products.nextoracreations.co.in` DNS from Netlify `CNAME` to Lightsail `A` record.
- [ ] Run `certbot --nginx` and verify HTTPS redirect + `certbot renew --dry-run`.
- [ ] Set strong `DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD`, `LICENSING_ADMIN_API_TOKEN`, and real `LICENSING_OTP_PROVIDER`.
- [ ] Configure & rotate production `CASHFREE_APP_ID` / `CASHFREE_SECRET_KEY`, verify domain whitelist and webhook URL in Cashfree Merchant Dashboard.
- [ ] Run live end-to-end verification: website routes, checkout initiation, Cashfree server-side payment verification, duplicate webhook idempotency, admin login, server reboot, container restart, database backup + restore drill, and rollback drill.
