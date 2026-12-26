# `nx-landing-page` — AWS Lightsail Deployment Audit

> **Audit Date:** 2026-12-25  
> **Repository:** `https://github.com/Gorkesaikumar/nx-landing-page.git` (local branch: `main`)  
> **Target Environment:** AWS Lightsail Ubuntu 24.04 LTS — 2 vCPU, 2 GB RAM, 60 GB SSD (~$12/mo)  
> **Companion Report:** [NX_LIGHTSAIL_DEPLOYMENT_REPORT.md](file:///d:/nx-landing-page/NX_LIGHTSAIL_DEPLOYMENT_REPORT.md)

---

## 1. Framework & Runtime Stack

| Component | Detected Value | Notes |
|---|---|---|
| **Framework** | Django `5.1.15` | Full multi-app web app + DRF REST API (NOT a static site) |
| **API Layer** | Django REST Framework `3.15.2` + `django-cors-headers` `4.9.0` | JSON APIs for pricing, orders, payments, and licensing |
| **Python (Container / CI)** | `3.12-slim` | Defined in [Dockerfile](file:///d:/nx-landing-page/Dockerfile) and GitHub Actions |
| **Python (Local Workstation)** | `3.14.7` | Note: Django 5.1 has a known `copy(context)` test-client issue on Python 3.14; always run CI/prod on Python 3.12 |
| **WSGI Server** | Gunicorn `23.0.0` | Configured via [deploy/entrypoint.sh](file:///d:/nx-landing-page/deploy/entrypoint.sh) |
| **Static Serving** | WhiteNoise `6.12.0` (`CompressedManifestStaticFilesStorage`) | Plus direct Nginx `/static/` alias synced by deploy script |
| **Database Drivers** | `dj-database-url` `3.1.2`, `psycopg2-binary` `2.9.12` | Local dev uses SQLite (`db.sqlite3`); production uses PostgreSQL 16 via `DATABASE_URL` |
| **Crypto / Licensing** | `cryptography` `49.0.0`, `PyNaCl` `1.6.2` | Ed25519 signed device-bound licence certificates |
| **Payment SDK / Client** | `cashfree_pg` `6.0.7`, `requests` `2.33.1` | Server-side REST integration (`2026-01-01` API version) |

---

## 2. Django Applications & Database Schema

| App | Models | Purpose |
|---|---|---|
| `apps.products` | `Product`, `ProductPackage`, `PackageInclusion`, `HardwareSpec`, `SoftwareSpec` | Package pricing, GST calculation, hardware/software specs |
| `apps.orders` | `Customer`, `Order`, `OrderStatusHistory` | Checkout, immutable order snapshots, UTM/Meta attribution, staff admin portal |
| `apps.payments` | `Payment`, `WebhookEvent` | Cashfree order session tracking, idempotent webhook log |
| `apps.shipping` | `Shipment` | Courier tracking (Delhivery, BlueDart, DTDC, IndiaPost, etc.) |
| `apps.analytics` | `MetaConversionEvent` | Meta Conversions API (CAPI) deduplicated `Purchase` event log |
| `apps.licensing` | `License`, `DeviceActivation`, `LicenseRecoveryHistory`, `LicenseEvent`, `LicenseCertificate`, `OtpChallenge` | Central Ed25519 Licence Authority, activation, recovery, OTP, admin API |

---

## 3. Payment Gateway Audit (Cashfree PG)

Inspected [cashfree_service.py](file:///d:/nx-landing-page/apps/payments/services/cashfree_service.py), [apps/payments/views.py](file:///d:/nx-landing-page/apps/payments/views.py), and [apps/orders/views.py](file:///d:/nx-landing-page/apps/orders/views.py):

- **Order Creation:** Computed strictly server-side from `ProductPackage.promotional_price` — never trusts frontend amounts.
- **Payment Verification:** Re-queries `GET /pg/orders/{order_id}` and verifies both `order_status == 'PAID'` and `abs(raw_amount - expected_amount) <= 0.01` inside `transaction.atomic()` with `select_for_update()`.
- **Webhook Security:** `/api/v1/payments/webhook/` verifies HMAC-SHA256 `x-webhook-signature` + `x-webhook-timestamp` on the **raw** request body and fails closed if missing/invalid.
- **Idempotency:** Uses `x-idempotency-key` header (fallback: `event_type + order_id + event_time`) stored in `WebhookEvent(event_id unique=True)`. Duplicate deliveries return `200 {"status": "already_processed"}`.
- **Failed / Dropped / Late Payments:** Explicitly handles `PAYMENT_SUCCESS_WEBHOOK` (`SUCCESS` & `PENDING`), `PAYMENT_FAILED_WEBHOOK`, and `PAYMENT_USER_DROPPED_WEBHOOK`.
- **Simulation Safety:** `SimulatePaymentAPIView` returns `403` whenever `DEBUG=False`, `CASHFREE_ENV='production'`, or live keys are present.
- **Return URL Handling:** `OrderConfirmationPageView` performs server-side verification on redirect return and never trusts URL parameters.
- **Production Action Required:** Confirm production `CASHFREE_APP_ID` / `CASHFREE_SECRET_KEY`, whitelist `https://products.nextoracreations.co.in` in Cashfree Merchant Dashboard, and verify webhook URL `https://products.nextoracreations.co.in/api/v1/payments/webhook/`.

---

## 4. Background Tasks, Redis, Celery & Media

Codebase scan across all `.py` files in `apps/` and `nextora_pos/` returned **zero** usages of:
- `redis` (listed in `requirements.txt` as `redis==5.3.1`, but unused in app code — do **not** run a Redis container on 2 GB RAM).
- `celery` / background task queues.
- `ImageField` / `FileField` / `MEDIA_ROOT` / `MEDIA_URL` (no user file upload fields currently exist).
- `send_mail` / `EMAIL_HOST` (email settings added to `settings.py` as optional env vars for future notifications).
- `boto3` / `django-storages` (S3 is configured via AWS CLI in `backup-db.sh` for offsite PostgreSQL backups, and `settings.py` includes optional S3 media flags for future uploads).

---

## 5. Static Files, Environment Variables & Existing Infra

- **Static files:** Stored in `static/` and collected to `staticfiles/` via WhiteNoise (`CompressedManifestStaticFilesStorage`). On Lightsail, `deploy.sh` also syncs collected assets to `/var/www/nx-static/` for zero-overhead Nginx serving.
- **Environment variables (names inspected in `.env` without exposing values):**
  `DEBUG`, `ALLOWED_HOSTS`, `CASHFREE_APP_ID`, `CASHFREE_SECRET_KEY`, `CASHFREE_ENV`, `CASHFREE_API_VERSION`, `CASHFREE_WEBHOOK_URL`, `CASHFREE_RETURN_URL_BASE`, `LICENSING_ED25519_PRIVATE_KEY_B64`, `LICENSING_ED25519_PUBLIC_KEY_B64`, `LICENSING_ED25519_FINGERPRINT`, `LICENSING_ADMIN_API_TOKEN`, `LICENSING_OTP_PROVIDER`, `LICENSING_OFFLINE_GRACE_DAYS`.
- **`.gitignore`:** Properly excludes `.env`, `.env.*` (except `.env.example`), `db.sqlite3`, `staticfiles/`, `__pycache__/`, and `*.log`.
- **Existing deployment artifacts:** `Dockerfile`, `docker-compose.prod.yml`, `deploy/ec2/*`, `deploy/nginx/products.nextoracreations.co.in.conf`, `.github/workflows/deploy-ec2.yml`.
- **Existing test bug discovered:** `apps/orders/tests.py::test_pages_render_cleanly` asserted HTTP `200` on `/admin-portal/` even though it is staff-login protected (`302` → `/admin-portal/login/`). Fixed in this session.

---

## 6. DNS & AWS Access Findings

- **Live DNS (`products.nextoracreations.co.in`):** Currently resolves as a **`CNAME` → `poswebsite12.netlify.app`** (`13.215.239.219`, `52.74.6.109`). It must be changed to an **`A` record → Lightsail Static IP** before running Certbot TLS issuance.
- **AWS CLI (`2.44.8`):** Installed locally, **no credentials configured** (`NoCredentials`).
- **Docker (`28.5.1`):** Installed locally.
- **Honest Deployment Status:** Because AWS credentials are not configured in this environment, the live Lightsail instance has **not** been provisioned yet. All production-optimized Docker, Nginx, backup/restore, monitoring, and GitHub Actions artifacts are created and ready for one-command deployment.
