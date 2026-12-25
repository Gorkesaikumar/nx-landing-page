# Nextora POS — Unified Licensing Architecture Audit

> **Audit date:** 2026-12-25  
> **Scope:** Complete pre-implementation audit of:
> 1. **Desktop Licence Manager:** `D:\NEXTORA-POS-MANAGER` (Electron 34.5.8 + Next.js 15.1.7 + Drizzle ORM + `better-sqlite3`)
> 2. **Mobile POS Application:** `D:\nextora_mobile\NextoraMiniPOS` (React Native 0.87.1, package `com.nextora.pos.mini`)
> 3. **Central Licence Web Authority:** `D:\nx-landing-page` (Django 5.2 + DRF, `apps/licensing/`)
>
> All findings below are sourced directly from inspecting the actual source files and read-only SQLite metadata. No private signing keys were read, logged, or printed.

---

## 1. Existing Architecture & Split-Brain Topology

Currently the three projects operate as **two disconnected licensing authorities** plus a mobile app that accepts certificates from **four independent Ed25519 public keys**:

```
[Desktop: NEXTORA-POS-MANAGER v1.4.2]
   ├── Own SQLite DB (%APPDATA%\nextora-license-manager\license-manager.db — 40 real licences)
   ├── Own Ed25519 private key (signing-key.json, encrypted via safeStorage / KeyProtector)
   │     Public fingerprint: b079818a... (= PINNED_PUBLIC_KEY in NextoraMiniPOS)
   ├── Own LAN HTTP server on 0.0.0.0:8000 (collides with Django dev server port 8000)
   └── CentralSyncService (written, NOT wired into app-context.ts, IPC, or UI)

[Central Web Portal: D:\nx-landing-page (apps/licensing/)]
   ├── Own SQLite DB (db.sqlite3 — 1 licence: NXMV-J68S-7YAS-VET6, 0 activations, 2 orders)
   ├── Own Ed25519 private key (env LICENSING_ED25519_PRIVATE_KEY_B64)
   │     Public fingerprint: 36b0b75c... (= CENTRAL_PUBLIC_KEY in NextoraMiniPOS)
   ├── Auto-issues UNUSED licences on Cashfree PAID orders (expected: buyer has no device ID yet)
   └── Admin portal (/admin-portal/licensing/) + Bearer-protected /api/v1/licensing/admin/*

[Mobile: NextoraMiniPOS v1.3.1 (com.nextora.pos.mini)]
   ├── Trusts 4 Ed25519 public keys simultaneously:
   │     1. PINNED_PUBLIC_KEY   (b079818a...)  <-- verified LIVE Desktop Manager key
   │     2. MANAGER_PUBLIC_KEY  (d0d00019...)  <-- secondary Desktop authority key
   │     3. CENTRAL_PUBLIC_KEY  (36b0b75c...)  <-- Django central authority key
   │     4. LEGACY_PUBLIC_KEY   (2897cdca...)  <-- legacy server key
   ├── Multi-layer local storage: Android Keystore + dedicated files + SQLite
   ├── AndroidManifest android:allowBackup="false" (wipes local data on uninstall)
   └── Enforces requireActiveLicense() in all 7 write repositories + partial RootNavigator redirect
```

---

## 2. Live Database Findings (Read-Only Inspection)

### 2.1 Desktop Production DB (`%APPDATA%\nextora-license-manager\license-manager.db`)

- **Size:** `393,216` bytes (`WAL` active; migration journal at `4` entries — repo contains migrations `0000`–`0005`, so live DB is behind `0004`/`0005` and missing `licenses.original_activated_at`; **do not overwrite blindly**).
- **Row counts:**
  - `licenses`: **40**
    - `ACTIVE / PERPETUAL`: 12
    - `ACTIVE / SUBSCRIPTION`: 15
    - `ACTIVE / TRIAL`: 6
    - `DELETED / SUBSCRIPTION`: 4
    - `REVOKED / SUBSCRIPTION`: 1
    - `UNUSED / PERPETUAL`: 2
  - `customers`: **36**
  - `products`: **2** (`id=1`: `NXMP` / *Nextora mini POS* desktop; `id=2`: `NXMV` / *Nextora POS mobile*)
  - `activations`: **52** (**52/52** have non-empty `installation_id`)
    - `ACTIVE`: 35
    - `REVOKED_IN_RECORDS`: 10
    - `DISCONNECTED`: 4
    - `TRANSFERRED`: 3
  - `device_transfers`: 3 | `license_renewals`: 6 | `audit_logs`: 281 | `orders`: 1 | `plans`: 1 | `admin_users`: 2
- **Anomalies discovered in live data:**
  - **Duplicate active Installation ID across licences:** `NM-M-3E35-8E5D-3B48` is currently `ACTIVE` across **3 distinct licences** (must be reported explicitly during migration, not silently dropped).
  - **Legacy/non-standard Installation ID prefixes:** 5 activation rows use `NXMV-ZZ9...`, 3 use `NXD-MOB-...`, 7 use desktop `NM-XXXX-...`, and the remaining rows use `NM-M-...`.
- **Live public key verification:** `keys/nextora-public-key.pem` hashes to `b079818a4fb0f5b149b9455ef81c7abc8197d9c3071d9b48fd5d6864f0ca8b72`, matching `PINNED_PUBLIC_KEY_FINGERPRINT` in `NextoraMiniPOS`.

### 2.2 Central Django DB (`D:\nx-landing-page\db.sqlite3`)

- `licensing_license`: **1** (`NXMV-J68S-7YAS-VET6`, customer `gorke`, `status='UNUSED'`, `0/1` devices — issued via Admin Portal modal **without an Installation ID**).
- `licensing_deviceactivation`: **0**
- `licensing_licenserecoveryhistory`: **0**
- `licensing_licenseevent`: **1**
- `orders_order`: **2**

---

## 3. File-by-File Findings

### 3.1 `D:\NEXTORA-POS-MANAGER`
- `electron/main.ts` & `electron/preload.ts`: Strong Electron security (`contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, single whitelisted `nextora:invoke` channel).
- `src/main/security/permissions.ts`: All privileged IPC channels require an unlocked admin session.
- `src/main/database/schema.ts`: Clean Drizzle schema with partial unique index `uq_activations_active_device` on `(license_id, installation_id) WHERE status IN ('ACTIVE', 'TRANSFER_PENDING')`.
- `packages/license-core/installation-id.ts`: Well-structured classifier supporting `NM-M-...`, `NXD-MOB-...`, `NM-D-...`, `NM-...`, and generic `PREFIX-XXXX-XXXX-XXXX`.
- `src/components/licenses/license-form.tsx` + `src/shared/validation.ts` (`createLicenseSchema`) + `src/main/services/license.service.ts` (`create()`): **NO Installation ID field or validation** — creates `UNUSED` licences purely locally without contacting the central server.
- `src/main/services/activation.service.ts`: Signs `.nextora-license` certificates **locally** using `SigningService` (no central authorization).
- `src/main/services/central-sync.service.ts`: Exists with Bearer auth client methods, **NOT wired into `src/main/app-context.ts`, `src/shared/ipc.ts`, `src/main/ipc/router.ts`, or any UI component**.
- `src/main/server/license-http-server.ts`: LAN HTTP server on `0.0.0.0:8000` (port collision risk with Django). `verifyWebhookSignature` already patched to fail closed (`401` when secret missing).

### 3.2 `D:\nx-landing-page\apps\licensing\`
- `models.py`: Has `License`, `DeviceActivation` (`uq_active_device_per_license`), `LicenseRecoveryHistory`, `LicenseEvent`, `OtpChallenge`. **Missing:** `LicenseCertificate` table (stored signed certificate ledger) and `signing_key_id` column on `License`.
- `services/signing_service.py`: Clean Ed25519 signing using `LICENSING_ED25519_PRIVATE_KEY_B64` from env, canonical JSON matching Node/RN, produces `LicenseEnvelope` schema v1. **Missing:** `keyId` field in payload and certificate verification helper by product/installation ID.
- `services/licensing_service.py`:
  - `issue_manual_license()` creates `UNUSED` licences **without requiring an Installation ID**.
  - `activate_license()` checks `max_devices` within the *same* licence, but **does NOT check whether the Installation ID is already actively bound to another active licence for the same product**.
  - `recover_with_verified_mobile()` allows device replacement with **no rolling replacement rate limit**.
  - `revoke_license()` does not mark `LicenseCertificate.is_revoked=True` (table missing).
  - No byte-identical `.nextora-license` export helper from stored certificate record.
- `views.py` / `urls.py`:
  - `LicensingAdminIssueAPIView` accepts requests **without `installation_id`**.
  - Missing pre-flight Installation ID validation endpoint (`/admin/installation/validate/`).
  - Missing stored certificate download endpoint (`/admin/licenses/<license_id>/certificate/`).
- `admin_views.py` / `templates/admin/licensing_dashboard.html`:
  - Issue licence modal has **no Installation ID field** (caused `NXMV-J68S-7YAS-VET6` to be issued unbound).
  - Licence table does not display bound Installation IDs, certificate download actions, or recent recovery logs.

### 3.3 `D:\nextora_mobile\NextoraMiniPOS`
- `android/.../NextoraSqliteModule.kt` (lines 56–64): `getMobileInstallationId()` computes `SHA-256("nextora-mobile:" + Settings.Secure.ANDROID_ID)` truncated to 12 hex chars → `NM-M-XXXX-XXXX-XXXX`. Does not use IMEI/serial. Consistent across normal restarts (and same-device reinstall on same signing key); changes on factory reset or new phone.
- `src/services/licensing/device.service.ts` (lines 48–62): **Uses `Math.random()`** (non-CSPRNG) as JS fallback if native module is unavailable.
- `src/services/licensing/license.validator.ts`:
  - Correctly verifies Ed25519 signature via `tweetnacl`, canonical JSON, product code (`NEXTORA_MINI_POS`, `NXMV`, `NEXTORA_MOBILE`), device binding, administrative status, clock rollback (24h tolerance), and expiry.
  - **CRITICAL BUG (lines 234–239):** `normLicenseDevId === '*'` sets `isReviewerPass = true` for **any** `licenseType`, bypassing Installation ID binding if a certificate were ever signed with `installationId: "*"`.
  - **Minor gap:** Does not check `keyId` metadata when present or expose a structured single-source `LicenceAccessState`.
- `src/services/licensing/require-active.ts`: Thoroughly integrated across all 7 write repositories (`business`, `customer`, `inventory`, `kot`, `menu`, `order`, `printer`).
- `src/navigation/RootNavigator.tsx` (lines 258–272):
  - **Gap:** Redirect skips `status === 'EXPIRED'`, letting expired apps enter `Main` behind a modal instead of blocking at a single centralized `<LicenceGuard>`.
  - Missing explicit enforcement for all 8 canonical access states (`NO_LICENCE`, `PENDING_ACTIVATION`, `ACTIVE`, `EXPIRED`, `REVOKED`, `DEVICE_MISMATCH`, `INVALID_SIGNATURE`, `SERVER_VERIFICATION_REQUIRED`).
- `src/screens/activation/ActivationScreen.tsx`: Already supports manual code entry, `.nextora-license` file import, transfer code, and `<RestoreLicenceCard />` (OTP recovery). Needs clearer prominent Installation ID card with status badge (`Awaiting activation` / state-specific message).

---

## 4. Security Vulnerability Matrix

| # | Severity | Finding | Location | Planned Fix |
|---|---|---|---|---|
| 1 | **Critical** | Split-brain dual authority: Desktop signs valid licences offline with zero central authorization | `NEXTORA-POS-MANAGER` `activation.service.ts` + `NextoraMiniPOS` 4 pinned keys | Route new device-bound issuance exclusively through Central Django Authority via Bearer-authenticated API |
| 2 | **Critical** | Manual licence issuance permitted without mandatory Installation ID | `license-form.tsx`, `validation.ts`, `apps/licensing/admin_views.py`, `LicensingAdminIssueAPIView` | Enforce mandatory Installation ID on all manual/device-bound issuance paths (separate Cashfree paid-order entitlements clearly as `UNUSED` awaiting activation) |
| 3 | **Critical** | Wildcard `installationId: "*"` bypasses device binding for non-reviewer licences | `NextoraMiniPOS/src/services/licensing/license.validator.ts:234–239` | Restrict wildcard bypass exclusively to `licenseType === 'GOOGLE_PLAY_REVIEW_ACCESS'` |
| 4 | **High** | Cross-licence active Installation ID collisions not blocked centrally | `apps/licensing/services/licensing_service.py` | Transactional `select_for_update()` check blocking active binding on another active non-expired licence for the same product |
| 5 | **High** | No centralized 8-state `<LicenceGuard>`; `EXPIRED` can enter `Main` route | `NextoraMiniPOS/src/navigation/RootNavigator.tsx` | Add `access-state.ts` + `<LicenceGuard>` wrapping all protected POS routes |
| 6 | **High** | No `LicenseCertificate` table, `keyId`, or byte-identical certificate download | `apps/licensing/models.py`, `signing_service.py` | Add `LicenseCertificate` model (migration `0002`), include `keyId`, add `/certificate/` download endpoint |
| 7 | **Medium** | Unlimited OTP device replacements possible over time | `apps/licensing/services/licensing_service.py` | Add rolling 30-day replacement cap (`LICENSING_MAX_REPLACEMENTS_PER_30_DAYS`, default `3`) |
| 8 | **Medium** | Non-CSPRNG `Math.random()` fallback for Installation ID | `NextoraMiniPOS/src/services/licensing/device.service.ts` | Use `generateSecureRandomBytes()` CSPRNG fallback |
| 9 | **Medium** | Desktop `CentralSyncService` not connected to IPC/Settings/UI | `NEXTORA-POS-MANAGER` `app-context.ts`, `ipc/router.ts`, `settings` | Wire `CentralSyncService` in main process with `KeyProtector`-encrypted token storage and IPC channels |
| 10 | **Medium** | Live Desktop DB (`0003`) has `NM-M-3E35-8E5D-3B48` active on 3 licences & `NXMV-ZZ9...` test rows | `%APPDATA%\nextora-license-manager\license-manager.db` | Add read-only `--dry-run` import command (`import_manager_db`) flagging duplicates; keep `PINNED_PUBLIC_KEY` trusted during transition |

---

## 5. Compatibility & Migration Strategy

1. **Preserve all 40 live Desktop licences:** Never alter or delete `%APPDATA%\nextora-license-manager\license-manager.db` or `signing-key.json`.
2. **Keep `PINNED_PUBLIC_KEY` (`b079818a...`) trusted** in `NextoraMiniPOS` during migration so existing active customers continue working offline without interruption.
3. **Import safely with dry-run first:** Provide `python manage.py import_manager_db --db "<path>" --dry-run` (opens SQLite `mode=ro`), reports every row, duplicate active Installation ID, and legacy prefix before `--apply`.
4. **Separate two legitimate states cleanly:**
   - **Device-bound issuance (Desktop Manager / Admin Portal):** MUST require a valid Installation ID, MUST be authorized and Ed25519-signed by Central Django Authority, and immediately persists a `LicenseCertificate` + `DeviceActivation` (`status='ACTIVE'`).
   - **Cashfree e-commerce purchase (`source='CASHFREE_ORDER'`):** Buyer pays before installing the APK, so record is saved as `status='UNUSED'` ("Awaiting first device activation") until the buyer supplies their Installation ID inside the Android app.

---

## 6. Target Unified Architecture

```
NEXTORA LICENSE MANAGER (Desktop)
  │  Requires: Customer + Product + Mandatory Installation ID
  │  Bearer-authenticated HTTPS (main process only)
  ▼
CENTRAL LICENCE AUTHORITY (Django apps/licensing/)
  ├── Validates Installation ID format, product compatibility & cross-licence conflicts
  ├── Transactional DB write (License + DeviceActivation + LicenseCertificate + LicenseEvent)
  ├── Signs canonical payload with Ed25519 private key (env-only, includes keyId)
  └── Returns signed .nextora-license envelope + NXA1 activation code
  ▼
NEXTORA POS MOBILE (React Native / Android)
  ├── Generates/persists Installation ID (NM-M-XXXX-XXXX-XXXX)
  ├── Verifies Ed25519 signature, keyId/fingerprint, productCode, installationId, expiry
  ├── Single <LicenceGuard> enforcing all 8 access states across protected POS routes
  ├── Offline-first POS operation within signed validity / grace policy
  └── Online OTP recovery with device-replacement cap for reinstalls & new phones
```
