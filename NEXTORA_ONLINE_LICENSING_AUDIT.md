# Nextora POS — Online Central Licence Management Audit

> **Audit date:** 2026-12-25  
> **Target production domain:** `https://products.nextoracreations.co.in`  
> **Role of `D:\NEXTORA-POS-MANAGER`:** LEGACY / REFERENCE ONLY (database preserved read-only; no longer required for production licence issuance)

---

## 1. Codebase Verification Summary

### 1.1 Project A — `D:\NEXTORA-POS-MANAGER` (Legacy / Reference Only)
- Electron 34.5.8 + Next.js 15.1.7 + Drizzle ORM + `better-sqlite3`.
- Historical SQLite DB (`%APPDATA%\nextora-license-manager\license-manager.db`) holds `36` customers, `2` products (`NXMP`, `NXMV`), `40` licences, `52` activations (`52/52` with Installation IDs).
- Ed25519 public key fingerprint: `b079818a...` (pinned in `NextoraMiniPOS` as `PINNED_PUBLIC_KEY_FINGERPRINT` so historical licences stay valid during transition).
- Status: **Preserved untouched** as historical reference; `import_manager_db --dry-run` verified read-only import readiness (flagging `NM-M-3E35-8E5D-3B48` active on licence IDs `[9, 18, 28]`).

### 1.2 Project B — `D:\nextora_mobile\NextoraMiniPOS`
- React Native 0.87.1 (`com.nextora.pos.mini`).
- Already upgraded with: CSPRNG Installation ID fallback, wildcard `*` bypass closed, `keyId` prefix validation, canonical 8-state `<LicenceGuard>` wrapping all protected POS routes, and `<RestoreLicenceCard />` (OTP recovery).
- **Critical gaps found in `src/services/licensing/license.sync.service.ts`:**
  1. `DEFAULT_LICENSE_API_BASE` points to old domain `https://license.nextoracreations.co.in/api/v1` instead of `https://products.nextoracreations.co.in/api/v1`.
  2. Mobile methods call plural `/licenses/activate/`, `/licenses/validate/`, `/licenses/recover/`, `/licenses/check-renewal/`, `/health/`, whereas Django mounted only `/api/v1/licensing/` (singular) without `/health/`, `/api/licensing/`, or `/licenses/*` compatibility aliases!

### 1.3 Project C — `D:\nx-landing-page` (Authoritative Central Platform)
- Django 5.1.15 + DRF 3.15.2 + WhiteNoise 6.12.0 + Gunicorn 23.0.0 + `cryptography` 49.0.0 + `PyNaCl` 1.6.2 + `dj-database-url` 3.1.2 + `psycopg2-binary` 2.9.12 + `cashfree_pg` 6.0.7.
- Existing landing page (`/`), order confirmation, tracking (`/track-order/`), Cashfree checkout & webhooks (`/api/v1/payments/webhook/`), staff order portal (`/admin-portal/`), and central licensing (`apps/licensing/`).
- **Critical gaps found:**
  1. **Missing routes & health check:** No `/api/licensing/` alias, no `GET /api/licensing/health/` (or `/api/v1/licensing/health/`), no `POST /api/licensing/device/deactivate/`, and no `/api/v1/licenses/*` compatibility aliases for existing installed Android clients.
  2. **Missing Customer Licence Portal (`/my-licence/`):** No OTP-authenticated self-service page where buyers can view licence status, bound Installation IDs, expiry, recovery history, download `.nextora-license`, or request device replacement.
  3. **Incomplete `/admin-portal/licensing/` controls:** Missing interactive **Licence Detail** modal (customer info, device list with **Deactivate device**, **Reissue certificate**, audit events log, recovery history) and role-based permission checks (`is_staff` / `is_superuser` / `licensing.*` perms).
  4. **Missing production hardening in `nextora_pos/settings.py`:** `CORS_ALLOW_ALL_ORIGINS = True` unconditionally, no `CSRF_TRUSTED_ORIGINS` (would break HTTPS POST forms behind Nginx!), no `SECURE_PROXY_SSL_HEADER`, no `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` / `SECURE_HSTS_SECONDS` when `DEBUG=False`.
  5. **Missing deployment artifacts:** No `requirements.txt`, `Dockerfile`, `docker-compose.prod.yml`, `deploy/entrypoint.sh`, Nginx reverse-proxy config, or Hostinger VPS deployment runbook.

### 1.4 Infrastructure Access Constraint
- No Hostinger VPS SSH credentials or server access exist in this workspace.
- Therefore, **all application code, migrations, APIs, portals, mobile integration, tests, and production Docker/Nginx deployment configs** will be built and verified locally, and live deployment steps will be packaged in `deploy/HOSTINGER_DEPLOY.md` so you can deploy directly on your Hostinger VPS and run the 20-point live verification checklist.

---

## 2. Implementation Plan

1. **Django API & Routes (`apps/licensing/`, `nextora_pos/urls.py`):**
   - Add `GET health/` (DB check + signing key readiness + keyId, zero secrets).
   - Mount `/api/licensing/` AND keep `/api/v1/licensing/`.
   - Add `/device/deactivate/` alias and `/api/v1/licenses/{activate,validate,recover,check-renewal}/` compatibility routes for existing Android clients.
   - Add `reissue_certificate()` service + `admin_views.py` action (`action='reissue'`) + role-based permission guard.
2. **Customer Licence Portal (`/my-licence/`):**
   - Create `apps/licensing/portal_views.py` + `templates/licensing/my_licence.html` (forest green `#123B2A` + warm receipt paper `#F6F5F0`), session-bound OTP auth, download `.nextora-license`, and OTP device replacement.
   - Add **My licence** link in `templates/landing.html` footer.
3. **Admin Portal Upgrade (`/admin-portal/licensing/`):**
   - Add interactive **Details** drawer/modal showing customer details, registered devices + **Deactivate**, **Reissue cert**, audit event timeline, recovery history, and pending activations count.
4. **Mobile Integration (`D:\nextora_mobile\NextoraMiniPOS`):**
   - Update `DEFAULT_LICENSE_API_BASE` to `https://products.nextoracreations.co.in/api/v1`.
   - Update `license.sync.service.ts` `testConnection()` & `recoverOnline()` / `activateOnline()` / `syncOnline()` to work seamlessly against `products.nextoracreations.co.in/api/v1` (with `/licensing/health/`, `/licensing/activate/`, `/licensing/verify/`, `/licensing/recover/`, `/licensing/otp/send/`).
5. **Production Hardening & Hostinger Deployment Kit:**
   - Harden `nextora_pos/settings.py` (HTTPS/proxy/CSRF/cookie/CORS settings gated on `DEBUG=False`, Postgres via `DATABASE_URL`).
   - Add `requirements.txt`, `Dockerfile`, `docker-compose.prod.yml`, `deploy/entrypoint.sh`, `deploy/nginx/products.nextoracreations.co.in.conf`, `deploy/HOSTINGER_DEPLOY.md`, and update `.env.example`.
6. **Verification & Documentation:**
   - Expand Django test suite covering health check, `/api/licensing/` aliases, `/my-licence/` OTP session flow, reissue, and deactivate.
   - Verify `NextoraMiniPOS` Jest tests & `tsc --noEmit`.
   - Write `NEXTORA_ONLINE_LICENSING_ARCHITECTURE.md` and `NEXTORA_ONLINE_LICENSING_DEPLOYMENT_REPORT.md`.
