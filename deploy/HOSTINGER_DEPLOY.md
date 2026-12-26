# Nextora POS — Hostinger VPS Production Deployment Guide

Target domain: **`https://products.nextoracreations.co.in`**

> **Safety notice:** Always inspect and back up existing Nginx sites, SSL certificates, and databases before applying changes on your Hostinger VPS.

## 1. Inspect the Hostinger VPS First

```bash
lsb_release -a
free -h && df -h
docker --version && docker compose version
docker ps
sudo ls -la /etc/nginx/sites-enabled/
sudo certbot certificates
sudo ufw status
```

## 2. Back Up Existing Config & Data

```bash
sudo cp -r /etc/nginx /etc/nginx.backup.$(date +%Y%m%d%H%M)
mkdir -p ~/nextora-backups
```

## 3. Configure DNS & Firewall

- Ensure an `A` record points `products.nextoracreations.co.in` to your Hostinger VPS public IPv4.
- Keep only `22` (SSH), `80` (HTTP), and `443` (HTTPS) open in UFW:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

Never open port `5432` (PostgreSQL), `6379` (Redis), or `8000` (Gunicorn) publicly.

## 4. Prepare `.env` on the Server (Never Commit to Git)

Copy `.env.example` to `.env` inside `/opt/nextora-pos` and set:
- `DEBUG=False`
- Strong random `DJANGO_SECRET_KEY`
- `ALLOWED_HOSTS=products.nextoracreations.co.in`
- `CSRF_TRUSTED_ORIGINS=https://products.nextoracreations.co.in`
- `CORS_ALLOWED_ORIGINS=https://products.nextoracreations.co.in`
- `POSTGRES_DB`, `POSTGRES_USER`, strong `POSTGRES_PASSWORD`
- `LICENSING_ED25519_PRIVATE_KEY_B64` (keep strictly private — **back it up encrypted offline!**)
- `LICENSING_ADMIN_API_TOKEN` (strong random 32+ char token)
- `LICENSING_OTP_PROVIDER=<production_sms_or_whatsapp_provider>` (do NOT leave `console` in production!)
- Rotated production `CASHFREE_APP_ID` / `CASHFREE_SECRET_KEY` / `CASHFREE_ENV=production` / `CASHFREE_WEBHOOK_URL=https://products.nextoracreations.co.in/api/v1/payments/webhook/`

Restrict file permissions:

```bash
chmod 600 /opt/nextora-pos/.env
```

## 5. Start Production Containers

```bash
cd /opt/nextora-pos
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser
```

## 6. (Optional) Migrate Historical Desktop SQLite Licences

Upload a read-only copy of `license-manager.db` to `/opt/nextora-pos/legacy/license-manager.db`, run a dry-run audit first, and back up Postgres before applying:

```bash
docker compose -f docker-compose.prod.yml exec db pg_dump -U nextora nextora_pos > ~/nextora-backups/pre-import.sql
docker compose -f docker-compose.prod.yml exec web python manage.py import_manager_db --db /app/legacy/license-manager.db --dry-run
# Review any duplicate bindings (e.g. NM-M-3E35-8E5D-3B48), then:
docker compose -f docker-compose.prod.yml exec web python manage.py import_manager_db --db /app/legacy/license-manager.db --apply
```

## 7. Configure Nginx & TLS Certificate

```bash
sudo cp deploy/nginx/products.nextoracreations.co.in.conf /etc/nginx/sites-available/products.nextoracreations.co.in
sudo ln -sf /etc/nginx/sites-available/products.nextoracreations.co.in /etc/nginx/sites-enabled/
sudo certbot --nginx -d products.nextoracreations.co.in
sudo nginx -t && sudo systemctl reload nginx
```

## 8. 20-Point Post-Deployment Live Verification Checklist

1. `https://products.nextoracreations.co.in/` loads over valid HTTPS.
2. Existing landing page assets, pricing (`₹5,499`), and checkout modal work.
3. `curl https://products.nextoracreations.co.in/api/licensing/health/` returns HTTP `200` (`"status": "ok"`, `"database": "ok"`, `"signing": "ready"`).
4. Unauthenticated `GET /admin-portal/licensing/` redirects (`302`) to `/admin-portal/login/`.
5. Admin login succeeds over HTTPS (CSRF cookie works).
6. Issuing a licence **without** an Installation ID is blocked.
7. Issuing a device-bound licence with a valid `NM-M-XXXX-XXXX-XXXX` succeeds and generates a signed Ed25519 certificate.
8. `.nextora-license` certificate downloads cleanly.
9. Matching Android device accepts the certificate.
10. Different Android device rejects the certificate (`DEVICE_MISMATCH`).
11. Tampered certificate fails signature check.
12. Expired licence is blocked by `<LicenceGuard>`.
13. Revoked licence is rejected on online reconciliation.
14. `/my-licence/` requires OTP before revealing any licence record.
15. Customer recovers licence after uninstall/reinstall via OTP.
16. Customer cannot view or recover another customer's licence.
17. Device limits & rolling 30-day replacement cap enforce properly.
18. Offline POS billing/KOT/printing continue working under valid local certificate.
19. `docker compose -f docker-compose.prod.yml restart` preserves all Postgres records.
20. `docker compose -f docker-compose.prod.yml logs web` contains zero secrets, private keys, or OTP codes.
