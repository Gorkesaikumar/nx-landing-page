# `nx-landing-page` — AWS EC2 Deployment Audit

> **Audit date:** 2026-12-25  
> **Repository:** `https://github.com/Gorkesaikumar/nx-landing-page.git` (branch `main`, HEAD `5a08da6`)  
> **Local directory:** `D:\nx-landing-page`

---

## 1. Framework & Runtime Classification

This project is **NOT** a static React / Vite / Next.js frontend. There is **no `package.json`** or Node.js build step required in production.

It is a **server-rendered Python / Django WSGI full-stack application** (**Option B**):

| Property | Actual Finding |
|---|---|
| Framework | Django `5.1.15` + Django REST Framework `3.15.2` |
| WSGI Server | Gunicorn `23.0.0` (`nextora_pos.wsgi:application`) |
| Static Files | WhiteNoise `6.12.0` (`CompressedManifestStaticFilesStorage`) + optional Nginx `/static/` alias |
| Dependencies | [requirements.txt](file:///d:/nx-landing-page/requirements.txt) (13 pinned production packages) |
| Database | SQLite (`db.sqlite3`, gitignored) locally; **PostgreSQL 16** supported via `DATABASE_URL` |
| Templates | Server-rendered Django templates (`templates/`) |
| Node.js Required? | **No** |
| Backend Required? | **Yes** (orders, Cashfree checkout & webhooks, staff admin portal, Ed25519 Central Licence Authority, OTP customer portal) |
| Existing Deploy Assets | `Dockerfile`, `docker-compose.prod.yml`, `deploy/entrypoint.sh`, `deploy/nginx/products.nextoracreations.co.in.conf` |
| Existing CI/CD | None (`.github/workflows/` did not exist before this audit) |

---

## 2. Routes & External Integrations

- **Public & SEO:** `/`, `/robots.txt`, `/sitemap.xml`, `/privacy-policy/`, `/terms-and-conditions/`, `/shipping-policy/`, `/refund-policy/`
- **Orders & Payments (Cashfree PG `2026-01-01`):** `/order-confirmation/`, `/track-order/`, `/api/v1/pricing/`, `/api/v1/orders/create/`, `/api/v1/orders/<order_id>/verify/`, `/api/v1/orders/track/`, `/api/v1/payments/webhook/` (fail-closed HMAC-SHA256)
- **Admin Portals (staff login required):** `/admin-portal/`, `/admin-portal/licensing/`, `/django-admin/`
- **Customer Portal (OTP session required):** `/my-licence/`
- **Central Ed25519 Licensing API:** `/api/licensing/*`, `/api/v1/licensing/*`, `/api/v1/health/`, `/api/v1/licenses/*`
- **Optional Analytics:** Meta Pixel / Conversions API (`META_PIXEL_ID`, `META_ACCESS_TOKEN`)

---

## 3. Environment Variables (No Secrets Committed)

Documented in [.env.example](file:///d:/nx-landing-page/.env.example):
- Core: `DJANGO_SECRET_KEY`, `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `CORS_ALLOWED_ORIGINS`, `SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS`
- Database: `DATABASE_URL` (or `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`)
- Cashfree: `CASHFREE_APP_ID`, `CASHFREE_SECRET_KEY`, `CASHFREE_ENV`, `CASHFREE_API_VERSION`, `CASHFREE_WEBHOOK_URL`, `CASHFREE_RETURN_URL_BASE`
- Central Licensing: `LICENSING_ED25519_PRIVATE_KEY_B64`, `LICENSING_ED25519_PUBLIC_KEY_B64`, `LICENSING_ED25519_FINGERPRINT`, `LICENSING_ADMIN_API_TOKEN`, `LICENSING_OTP_PROVIDER`, `LICENSING_OFFLINE_GRACE_DAYS`, `LICENSING_MAX_REPLACEMENTS_PER_30_DAYS`
- Analytics: `META_PIXEL_ID`, `META_ACCESS_TOKEN`, `META_TEST_EVENT_CODE`

`.gitignore` excludes `.env` and `db.sqlite3`.

---

## 4. Pre-Deployment Verification Snapshot

- `python manage.py collectstatic --dry-run --noinput`: **172 static files copied, 22 unmodified** (0 errors).
- `python manage.py check --deploy` (`DEBUG=False`): **0 errors**; only `security.W009` (synthetic test key used in check) and `security.W021` (`SECURE_HSTS_PRELOAD=False`, intentionally enabled only after live HTTPS verification).
- **AWS Access Check:** `C:\Users\praveen\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe sts get-caller-identity` returned `NoCredentials` (run `aws login` or provide EC2 instance details/SSH key to execute live deployment).
