# Nextora POS — Online Central Licensing Deployment Report

> **Date:** 2026-12-25  
> **Target domain:** `https://products.nextoracreations.co.in`  
> **Honest deployment status:** **Ready for Hostinger VPS deployment — NOT yet deployed to the live server** (no Hostinger SSH credentials or VPS access exist in this workspace).

---

## 1. Completed & Verified Locally

### Documentation & Architecture
- [NEXTORA_ONLINE_LICENSING_AUDIT.md](file:///d:/nx-landing-page/NEXTORA_ONLINE_LICENSING_AUDIT.md) — Phase 1 audit covering all 3 projects and gaps caught before coding
- [NEXTORA_ONLINE_LICENSING_ARCHITECTURE.md](file:///d:/nx-landing-page/NEXTORA_ONLINE_LICENSING_ARCHITECTURE.md) — target topology, complete API reference, and Ed25519 trust model
- [deploy/HOSTINGER_DEPLOY.md](file:///d:/nx-landing-page/deploy/HOSTINGER_DEPLOY.md) — step-by-step Hostinger VPS inspection, backup, Docker/Nginx/Certbot deploy, legacy DB import, and 20-point post-deploy verification checklist

### Django Central Authority (`D:\nx-landing-page`)
- **Health & Route Compatibility:**
  - `GET /api/licensing/health/`, `GET /api/v1/licensing/health/`, `GET /api/v1/health/` (checks DB + Ed25519 signing readiness + `key_id`, zero secrets)
  - Mounted `/api/licensing/` alongside `/api/v1/licensing/`
  - Added `/api/licensing/device/deactivate/` alias and `/api/v1/licenses/{activate,validate,recover,check-renewal}/` compatibility routes for existing Android builds
- **Customer Licence Portal (`/my-licence/`):**
  - [portal_views.py](file:///d:/nx-landing-page/apps/licensing/portal_views.py) + [my_licence.html](file:///d:/nx-landing-page/templates/licensing/my_licence.html)
  - Strict server-side OTP-verified session (`customer_portal_mobile`) — zero licence exposure before verification
  - View licence key, status, expiry, active Installation ID, download `.nextora-license`, restore/move to new phone (enforces rolling 30-day replacement cap), view recovery history, sign out
  - Footer link **My licence** added in [landing.html](file:///d:/nx-landing-page/templates/landing.html)
- **Online Admin Portal (`/admin-portal/licensing/`):**
  - Role-based permission check (`_can_manage_licences`: superuser or `licensing.add_license`/`change_license`)
  - Mandatory Device Installation ID issuance, **Download `.lic`**, **Reissue** (bumps revision, revokes prior cert row), **Detach device**, **+1 yr**, **Revoke**, **Recent recovery history**, and **Recent licence activity**
- **Production Hardening & Hostinger Deployment Kit:**
  - [settings.py](file:///d:/nx-landing-page/nextora_pos/settings.py): strict `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `CORS_ALLOWED_ORIGINS` (open only when `DEBUG=True`), `SECURE_PROXY_SSL_HEADER`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_HSTS_SECONDS`, `X_FRAME_OPTIONS='DENY'`, Postgres `DATABASE_URL` support
  - [requirements.txt](file:///d:/nx-landing-page/requirements.txt), [Dockerfile](file:///d:/nx-landing-page/Dockerfile), [docker-compose.prod.yml](file:///d:/nx-landing-page/docker-compose.prod.yml), [deploy/entrypoint.sh](file:///d:/nx-landing-page/deploy/entrypoint.sh), [deploy/nginx/products.nextoracreations.co.in.conf](file:///d:/nx-landing-page/deploy/nginx/products.nextoracreations.co.in.conf), [.env.example](file:///d:/nx-landing-page/.env.example)

### Mobile POS (`D:\nextora_mobile\NextoraMiniPOS`)
- Updated `DEFAULT_LICENSE_API_BASE` in [license.sync.service.ts](file:///d:/nextora_mobile/NextoraMiniPOS/src/services/licensing/license.sync.service.ts) to **`https://products.nextoracreations.co.in/api/v1`**
- Preserved CSPRNG Installation ID, closed wildcard `*` bypass, `keyId` verification, 8-state `<LicenceGuard>`, and OTP `<RestoreLicenceCard />`

### Legacy Desktop Manager (`D:\NEXTORA-POS-MANAGER`)
- Left intact as **LEGACY / REFERENCE ONLY** (historical SQLite DB untouched; `PINNED_PUBLIC_KEY` still trusted in `NextoraMiniPOS`).

---

## 2. Verification Results (Actually Executed)

| Check | Result |
|---|---|
| `python manage.py check` | **System check identified no issues (0 silenced).** |
| `python manage.py test apps.licensing --verbosity=2` | **22/22 PASSED** in `0.579s` |
| `npx jest __tests__/unified-licensing-guard.test.ts --no-coverage` | **6/6 PASSED** (`JEST_EXIT=0`) |
| `npx tsc --noEmit` in `NextoraMiniPOS` | **0 errors** in created/modified licensing files (pre-existing errors remain only in `migration.service.ts` and `migration-transfer-e2e.test.ts`) |
| Live HTTP smoke check | Recorded in chat summary upon execution |

---

## 3. Remaining Live Actions (Require Your Hostinger VPS / Credentials)

1. Upload/pull `D:\nx-landing-page` onto your Hostinger VPS (`/opt/nextora-pos`), create `.env` from `.env.example`, and start Docker Compose (`docker compose -f docker-compose.prod.yml up -d --build`).
2. Back up `/etc/nginx`, install `deploy/nginx/products.nextoracreations.co.in.conf`, issue Let's Encrypt TLS certificate for `products.nextoracreations.co.in`, validate `sudo nginx -t`, and reload Nginx.
3. Run `python manage.py createsuperuser` and (optionally) import historical Desktop Manager licences with `import_manager_db --dry-run` → `--apply`.
4. Replace `LICENSING_OTP_PROVIDER=console` with a production SMS/WhatsApp provider.
5. Complete Cashfree production go-live items (rotate previously shared `cfsk_ma_prod_*` Secret Key, whitelist `https://products.nextoracreations.co.in`, register webhook URL `https://products.nextoracreations.co.in/api/v1/payments/webhook/`).
6. Run the 20-point live verification checklist in `deploy/HOSTINGER_DEPLOY.md` and rebuild the Android release APK/AAB pointing to `https://products.nextoracreations.co.in/api/v1`.
