# Nextora POS — Unified Licensing Implementation Report

> **Date:** 2026-12-25  
> **Companion Audit:** [NEXTORA_LICENSING_ARCHITECTURE_AUDIT.md](file:///d:/nx-landing-page/NEXTORA_LICENSING_ARCHITECTURE_AUDIT.md)

---

## 1. Executive Summary

All three Nextora POS codebases have been upgraded into one consistent, central-authority licensing ecosystem enforcing the core commercial rules:

- **NO INSTALLATION ID = NO DEVICE-BOUND LICENCE ISSUANCE** (enforced in Central Django API, Admin Portal modal, Desktop Manager UI, and Zod/Python validators).
- **NO CENTRAL AUTHORISATION = NO NEW LICENCE ISSUANCE** (Desktop Manager `LicenseCreateModal` routes exclusively through `central:issueDeviceBoundLicense` and fails closed when the central server is offline or unauthenticated).
- **NO VALID SIGNED LICENCE = NO POS ACTIVATION** (Mobile `LicenceValidator` verifies Ed25519 signature, `keyId` prefix, product code, strict Installation ID binding with wildcard `*` bypass closed, status, clock rollback, and expiry; single `<LicenceGuard>` blocks all protected POS modules for every non-`ACTIVE` state).
- **Existing customers preserved:** All 40 live Desktop Manager licences (`%APPDATA%\nextora-license-manager\license-manager.db`) and `PINNED_PUBLIC_KEY` (`b079818a...`) remain untouched; read-only dry-run migration command (`import_manager_db`) audits every record and flags duplicates before import.

---

## 2. Files Created & Modified

### Central Licence Authority — `D:\nx-landing-page`
- **Created:**
  - `NEXTORA_LICENSING_ARCHITECTURE_AUDIT.md` — full Phase 1 audit report
  - `apps/licensing/services/installation_id.py` — Crockford Base32 classifier mirroring `NEXTORA-POS-MANAGER`
  - `apps/licensing/management/commands/import_manager_db.py` — read-only (`mode=ro`) `--dry-run` / `--apply` importer for Desktop Manager SQLite DB
  - `apps/licensing/migrations/0002_license_signing_key_id_alter_licenseevent_event_type_and_more.py` — safe additive migration (`LicenseCertificate` + `License.signing_key_id` + new event types)
  - `NEXTORA_UNIFIED_LICENSING_IMPLEMENTATION_REPORT.md` — this report
- **Modified:**
  - `apps/licensing/models.py` — added `LicenseCertificate`, `License.signing_key_id`, `CERTIFICATE_ISSUED` / `DEVICE_REPLACED` events
  - `apps/licensing/services/signing_service.py` — embedded `keyId` (first 16 hex chars of SHA-256 fingerprint) + `entitlements`, added `verify_device_bound_certificate()`
  - `apps/licensing/services/licensing_service.py` — added `validate_installation_id_for_issuance()`, `find_conflicting_active_binding()`, `issue_device_bound_license()`, `export_certificate_file()`, cross-licence active binding check on `activate_license()`, rolling 30-day OTP replacement cap (`LICENSING_MAX_REPLACEMENTS_PER_30_DAYS=3`), and certificate revocation cascade on `revoke_license()`
  - `apps/licensing/views.py` & `apps/licensing/urls.py` — hardened `POST /api/v1/licensing/admin/licenses/issue/` to require `installation_id` (unless explicit `mode='ORDER_ENTITLEMENT'`); added `POST /admin/installation/validate/` and `GET /admin/licenses/<license_id>/certificate/`
  - `apps/licensing/admin_views.py` & `templates/admin/licensing_dashboard.html` — mandatory Installation ID field in Issue modal, bound Installation ID column, `Download .lic` action, search by device ID, and recent recovery history panel
  - `apps/licensing/admin.py` — registered `LicenseCertificate`
  - `nextora_pos/settings.py` — added `LICENSING_MAX_REPLACEMENTS_PER_30_DAYS`
  - `apps/licensing/tests.py` — expanded to 17 automated tests

### Desktop Licence Manager — `D:\NEXTORA-POS-MANAGER`
- **Created:**
  - `src/components/settings/central-authority-panel.tsx` — Settings panel for Central API URL, write-only `KeyProtector`-encrypted Bearer token, live status & key ID
  - `tests/central-authority-binding.test.ts` — 5 Vitest tests enforcing mandatory Installation ID and encrypted central config
- **Modified:**
  - `src/main/services/central-sync.service.ts` — `KeyProtector` config persistence, `getStatus()`, `validateInstallation()`, `issueDeviceBoundLicense()` (fails closed offline / missing ID)
  - `src/shared/validation.ts` — added `validateInstallationSchema`, `issueDeviceBoundLicenseSchema`, `updateCentralConfigSchema`, `exportCentralCertificateSchema`
  - `src/shared/ipc.ts` — added 6 typed `central:*` channels to contract + compile-time verified allowlist
  - `src/main/app-context.ts` & `src/main/ipc/router.ts` — wired `CentralSyncService` in main process; `central:issueDeviceBoundLicense` authorizes centrally FIRST, mirrors result into local SQLite, and supports native `.nextora-license` export
  - `src/components/licenses/license-form.tsx` — replaced unbound `LicenseCreateModal` with Installation ID-mandatory Central issuance workflow + pre-flight **Verify ID** button + offline block notice + copyable `NXA1` code & `.nextora-license` export
  - `src/app/settings/page.tsx` — mounted `<CentralAuthorityPanel />`
  - `src/lib/mock-bridge.ts` — added browser-preview stubs for `central:*`

### Mobile POS Application — `D:\nextora_mobile\NextoraMiniPOS`
- **Created:**
  - `src/services/licensing/access-state.ts` — canonical 8-state `LicenceAccessState` model (`NO_LICENCE`, `PENDING_ACTIVATION`, `ACTIVE`, `EXPIRED`, `REVOKED`, `DEVICE_MISMATCH`, `INVALID_SIGNATURE`, `SERVER_VERIFICATION_REQUIRED`)
  - `src/components/license/LicenceGuard.tsx` — centralized activation gate showing exact Installation ID + Copy button + state-specific recovery CTA
  - `__tests__/unified-licensing-guard.test.ts` — 6 Jest tests covering binding, wildcard bypass closure, `keyId` mismatch, tampering, and all 8 guard states
- **Modified:**
  - `src/services/licensing/device.service.ts` — replaced `Math.random()` fallback with CSPRNG `generateSecureRandomBytes()`
  - `src/services/licensing/license.validator.ts` — closed wildcard `*` bypass for non-reviewer licences; added `keyId` ↔ fingerprint prefix validation
  - `src/navigation/RootNavigator.tsx` — wrapped all protected POS routes in `withLicenceGuard(...)` and tightened navigation redirect so only `ACTIVE` accesses protected screens
  - `src/screens/activation/ActivationScreen.tsx` — updated Device Installation ID label, Copy button, and live licence status readout

---

## 3. Verification & Test Evidence (Executed)

| Repository | Command | Result |
|---|---|---|
| `D:\nx-landing-page` | `python manage.py makemigrations licensing; python manage.py migrate; python manage.py check` | **OK** — `licensing.0002` applied, `0` issues |
| `D:\nx-landing-page` | `python manage.py import_manager_db --db "...\license-manager.db" --dry-run` | **OK** — read-only audit: `36 customers, 2 products, 40 licences, 52 activations`; flagged duplicate active Installation ID `NM-M-3E35-8E5D-3B48` across licence IDs `[9, 18, 28]` |
| `D:\nx-landing-page` | `python manage.py test apps.licensing --verbosity=2` | **17/17 PASSED** in `0.412s` |
| `D:\NEXTORA-POS-MANAGER` | `npm run typecheck` (`tsc --noEmit && tsc -p tsconfig.electron.json --noEmit`) | **PASSED (exit 0)** |
| `D:\NEXTORA-POS-MANAGER` | `npx vitest run tests/central-authority-binding.test.ts` | **5/5 PASSED** in `3.08s` |
| `D:\nextora_mobile\NextoraMiniPOS` | `npx jest __tests__/unified-licensing-guard.test.ts --no-coverage` | **6/6 PASSED** in `6.513s` |
| `D:\nextora_mobile\NextoraMiniPOS` | `npx tsc --noEmit` | **0 errors** in all created/modified licensing files. Pre-existing unrelated TS errors remain in `__tests__/migration-transfer-e2e.test.ts` and `src/services/migration/migration.service.ts` (untouched). |

---

## 4. Security Highlights

1. **Private Ed25519 key isolation:** Never bundled into Android, never exposed over API or IPC; lives strictly in Central Django environment (`LICENSING_ED25519_PRIVATE_KEY_B64`).
2. **Wildcard `*` device-binding bypass closed:** Only `GOOGLE_PLAY_REVIEW_ACCESS` passes may omit Installation ID matching.
3. **Encrypted Desktop admin token:** `CentralSyncService` stores the Bearer token encrypted via `KeyProtector` (DPAPI on Windows) and never returns it to the Electron renderer.
4. **Crockford Base32 strictness:** Installation ID validator rejects ambiguous characters (`I`, `L`, `O`, `U`), empty strings, wildcards, and desktop↔mobile product mismatches.
5. **Cross-licence active collision & replacement caps:** Transactional checks prevent binding an active Installation ID to two active licences for the same product, and OTP replacements are capped at `LICENSING_MAX_REPLACEMENTS_PER_30_DAYS` (default `3`).
6. **CSPRNG ID fallback:** Replaced `Math.random()` in `DeviceService` with `generateSecureRandomBytes()`.
7. **Known client-side limitation:** No local verification scheme can make a repackaged/modified Android APK mathematically impossible to bypass; server-authoritative activation, revocation reconciliation, and signed certificate binding provide defence in depth.

---

## 5. Deployment & Remaining Checklist

1. **Deploy Central Django Authority (`D:\nx-landing-page`) over HTTPS** with PostgreSQL/managed DB, `DEBUG=False`, strong `LICENSING_ADMIN_API_TOKEN`, and `LICENSING_ED25519_PRIVATE_KEY_B64` stored in server secrets. (Note: AWS Amplify Gen 3 does not natively run Django WSGI.)
2. **Configure real SMS/WhatsApp OTP provider** in place of `LICENSING_OTP_PROVIDER=console`.
3. **Backup & import live Desktop DB:** Back up `db.sqlite3`, resolve duplicate dev/test binding `NM-M-3E35-8E5D-3B48` (licence IDs `9, 18, 28`) if desired, then run `python manage.py import_manager_db --db "<path>" --apply`.
4. **Configure Desktop Manager:** Open **Settings → Central Licence Authority**, enter the HTTPS central URL and `LICENSING_ADMIN_API_TOKEN`, and click **Save & test connection**.
5. **Rebuild release artifacts** when ready to ship (`npm run desktop:build` in `NEXTORA-POS-MANAGER` and Android release APK/AAB in `NextoraMiniPOS`).
6. **Review pre-existing Desktop/Mobile items:** Port collision if Desktop Manager's optional LAN HTTP server (`0.0.0.0:8000`) runs simultaneously with Django dev server (`8000`); pre-existing TS errors in `NextoraMiniPOS` `migration.service.ts` / `migration-transfer-e2e.test.ts`; pending Cashfree go-live items (rotate previously shared prod Secret Key, whitelist HTTPS domain, register prod webhook).
7. **Git:** Changes across all three repositories remain uncommitted until you ask to commit/push.
