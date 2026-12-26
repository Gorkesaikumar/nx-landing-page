# Nextora POS — Online Central Licensing Architecture

Production domain: **`https://products.nextoracreations.co.in`**

## 1. Topology

```
Customer / Admin / Nextora POS Android App
                 │
                 ▼ (HTTPS TLS 1.2/1.3)
      Hostinger VPS — Nginx Reverse Proxy
      (rate limits OTP/API, HSTS, X-Frame-Options)
                 │
                 ▼ (loopback 127.0.0.1:8000)
    Gunicorn — Django 5.1 + DRF (nextora_pos)
       ├── /                        → Landing page & Cashfree checkout
       ├── /track-order/            → Order tracking
       ├── /my-licence/             → OTP-authenticated customer portal
       ├── /admin-portal/           → Orders & members dashboard (staff)
       ├── /admin-portal/licensing/ → Online licence authority portal (staff/RBAC)
       ├── /api/licensing/          → Central Licensing API (primary)
       ├── /api/v1/licensing/       → Central Licensing API (v1 alias)
       ├── /api/v1/licenses/*       → Compatibility routes for installed APKs
       └── /api/v1/payments/webhook/→ Cashfree HMAC-SHA256 webhook
                 │
                 ▼ (Docker internal network only)
           PostgreSQL 16
```

## 2. API Reference

| Method | Route | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/licensing/health/` | Public | DB + Ed25519 signing readiness + `key_id` |
| `GET` | `/api/licensing/public-key/` | Public | Public Ed25519 verification key + fingerprint (never private) |
| `POST` | `/api/licensing/otp/send/` | Public (rate-limited) | Enumeration-safe OTP challenge for recovery |
| `POST` | `/api/licensing/activate/` | Licence key + Installation ID | Activate an `UNUSED` order entitlement on a device |
| `POST` | `/api/licensing/verify/` | Licence ref + Installation ID | Online verification, revocation check, revision sync |
| `POST` | `/api/licensing/recover/` | Device ID (same phone) OR Mobile + OTP (new phone) | Reinstall & replacement recovery with 30-day cap |
| `POST` | `/api/licensing/check-renewal/` | Licence ref + Installation ID | Check renewal status & fetch fresh cert |
| `POST` | `/api/licensing/device/register/` | Licence key + Installation ID | Device registration/heartbeat |
| `POST` | `/api/licensing/device/deactivate/` | Bearer admin token OR owning OTP | Deactivate binding, preserving history |
| `POST` | `/api/licensing/renew/` | Bearer admin token | Extend expiry & bump `license_revision` |
| `GET` | `/api/licensing/status/` | Query params | Status lookup by device / licence |
| `GET` | `/api/licensing/admin/summary/` | Bearer admin token | Dashboard KPI counters |
| `GET` | `/api/licensing/admin/licenses/` | Bearer admin token | Search/list licences + devices |
| `POST` | `/api/licensing/admin/licenses/issue/` | Bearer admin token | Authoritative device-bound issuance (Installation ID mandatory) |
| `POST` | `/api/licensing/admin/installation/validate/` | Bearer admin token | Pre-flight format, product & conflict check |
| `GET` | `/api/licensing/admin/licenses/<uuid>/certificate/` | Bearer admin token | Byte-identical `.nextora-license` download |
| `POST` | `/api/licensing/admin/licenses/<uuid>/revoke/` | Bearer admin token | Revoke licence + cascade certificates |
| `GET` | `/api/licensing/admin/licenses/<uuid>/events/` | Bearer admin token | Audit log timeline |

Compatibility aliases also active at `/api/v1/licensing/*`, `/api/v1/health/`, and `/api/v1/licenses/{activate,validate,recover,check-renewal}/`.

## 3. Signing & Trust Model

- **Single online issuer:** Ed25519 private key lives exclusively in server env (`LICENSING_ED25519_PRIVATE_KEY_B64`).
- **Canonical payload:** Sorted-key UTF-8 JSON signed with Ed25519, carrying `schemaVersion`, `licenseId`, `licenseKey`, `activationId`, `productCode`, `installationId`, `licenseType`, `issuedAt`, `expiresAt`, `licenseRevision`, `entitlements`, and `keyId` (first 16 hex chars of SHA-256 SPKI PEM fingerprint).
- **Backward compatibility:** `NextoraMiniPOS` keeps `PINNED_PUBLIC_KEY` (`b079818a...`) pinned alongside `CENTRAL_PUBLIC_KEY` (`36b0b75c...`) so the 40 historical Desktop Manager licences remain valid offline during migration.
- **No wildcard bypass:** Wildcard `*` Installation IDs are rejected for all commercial/subscription/trial/perpetual licences.
