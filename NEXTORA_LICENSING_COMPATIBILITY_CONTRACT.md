# Nextora Central Licensing Compatibility Contract (v1)

This specification defines the single deterministic licensing contract shared by:

1. **nx-landing-page** — Central Licensing Authority & Admin Portal (`apps/licensing/`)
2. **nextora_mobile** — Nextora Mini POS Android/iOS client (`NextoraMiniPOS/src/services/licensing/`)
3. **nextora-pos-manager** — Windows Desktop License Manager (`packages/license-core/`)

## 1. Authoritative Central Signing Identity

- **Algorithm:** `Ed25519` (detached signature, base64-encoded 64-byte raw signature)
- **Key ID:** First 16 lowercase hex characters of `publicKeyFingerprint`: `36b0b75cde4889d6`
- **Public Key Fingerprint (SHA-256 of trimmed LF-normalized SPKI PEM):**
  `36b0b75cde4889d662dc080e1161d783784501b0fd2b3b78f6b8a30173f0e6f8`
- **Private Key Distribution:** Strictly server-side (`LICENSING_ED25519_PRIVATE_KEY_B64`). Never embedded in Android APKs/AABs or Windows installers.

## 2. File Format & Extension

- **Canonical extension:** `.nextora-license` (legacy `.nextora-licence` also accepted)
- **Encoding:** UTF-8 JSON (no BOM)
- **Download header:** `Content-Type: application/json`, `X-Content-Type-Options: nosniff`, `Content-Disposition: attachment; filename="NEXTORA_<KEY>_<DEVICE_ID>.nextora-license"`
- **Offline activation code:** `NXA1-<base64(canonicalize_json(envelope))>`
- **Download invariant:** Server downloads MUST return the persisted `LicenseCertificate.envelope_json` byte-for-byte without re-signing.

## 3. Envelope Schema (`schemaVersion: 1`)

| Field | Type | Required | Description |
|---|---|---|---|
| `schemaVersion` | integer (`1`) | Yes | Outer envelope schema version |
| `payload` | object | Yes | Un-mutated signed claim payload |
| `signature` | string (base64) | Yes | Detached Ed25519 signature over `canonicalizeJson(payload)` UTF-8 bytes |
| `algorithm` | string (`"Ed25519"`) | Yes | Signature algorithm |
| `keyId` | string (16 hex) | Recommended | Must match first 16 chars of `publicKeyFingerprint` |
| `publicKeyFingerprint` | string (64 hex) | Yes | SHA-256 hex digest of trimmed LF-normalized SPKI PEM |

## 4. Payload Schema (`schemaVersion: 1`, `licenseVersion: 1`)

### Required fields
- `schemaVersion`: `1`
- `licenseId`: UUID string
- `licenseKey`: string (e.g. `NXMV-XXXX-XXXX-XXXX`)
- `activationId`: UUID string
- `productCode`: `NEXTORA_MINI_POS` | `NXMV` | `NEXTORA_MOBILE` (mobile) or `NEXTORA_DESKTOP` | `NXMP` (desktop)
- `customerName`: non-empty string
- `installationId`: normalized device identifier (e.g. `NM-M-XXXX-XXXX-XXXX`)
- `licenseType`: `SUBSCRIPTION` | `PERPETUAL` | `TRIAL` | `COMMERCIAL` | `GOOGLE_PLAY_REVIEW_ACCESS` | `microsoft-store-certification`
- `issuedAt`: ISO-8601 UTC timestamp (`...Z`)
- **Entitlements (at least one non-empty string array required):**
  - `entitlements`: e.g. `["ALL"]` (Central Authority canonical field)
  - `features`: e.g. `["ALL"]` (Legacy Manager & older APK compatibility field)
  - Newly issued Central Authority certificates emit **both** `entitlements` and `features`.

### Optional / Recommended fields
- `licenseVersion`: `1`
- `productId`: `NEXTORA_MINI_POS` | `NEXTORA_MOBILE` | `NEXTORA_DESKTOP`
- `planCode` / `plan`: e.g. `NEXTORA_POS_1_YEAR`
- `status`: `ACTIVE` | `UNUSED` | `PENDING` | `EXPIRING` (rejected if `REVOKED`, `SUSPENDED`, or unknown)
- `activatedAt`, `originalActivationDate`: ISO-8601 UTC timestamps
- `expiresAt`: ISO-8601 UTC timestamp (required for non-perpetual licences)
- `licenseRevision`: positive integer (monotonically incremented on reissue/renewal/device replacement)
- `offlineGraceDays`: integer (default `30`)
- `keyId`: 16-char lowercase hex prefix matching envelope fingerprint
- `nonce`: unique string (UUID; emitted for new certificates, optional on verification for legacy Central Authority certs)
- `previousDeviceId`, `transferId`: included on device replacement transfers

## 5. Canonical JSON & Signing Rules

1. Sort object keys lexicographically at every nesting level.
2. Serialize with no insignificant whitespace (`{` `,` `:` `}` `[` `]`).
3. Preserve raw UTF-8 characters (`ensure_ascii=False` in Python; standard `JSON.stringify` in JS/TS).
4. **Never mutate the parsed payload prior to signature verification** (do NOT apply schema defaults such as `features: ["ALL"]` before canonicalizing for signature verification).
5. Encode canonical JSON as UTF-8 bytes and sign/verify with Ed25519 (no pre-hashing).

## 6. Key ID & Fingerprint Derivation

```text
publicKeyPem = trim(spkiPem).replace("\r\n", "\n")
publicKeyFingerprint = lowercase_hex(SHA-256(UTF8(publicKeyPem)))
keyId = publicKeyFingerprint[0:16]
```

## 7. Validation & Backward-Compatibility Rules

- **Product equivalence:** `NEXTORA_MINI_POS` ≡ `NXMV` ≡ `NEXTORA_MOBILE` (mobile); `NEXTORA_DESKTOP` ≡ `NXMP` (desktop).
- **Device binding:** Normalize by trimming, uppercasing, and stripping whitespace. Strict equality required except for signed `GOOGLE_PLAY_REVIEW_ACCESS` / `microsoft-store-certification` licences.
- **Expiry:** Compared in UTC epoch milliseconds (`nowMs >= expiryMs` → expired).
- **Status:** Only `ACTIVE`, `UNUSED`, `PENDING`, `EXPIRING` (or omitted for legacy certs) are accepted. `REVOKED` → rejected; `SUSPENDED` → rejected; any other status → rejected.
- **Reissue:** Increments `licenseRevision`, revokes prior stored certificate records, preserves `installationId` and `originalActivationDate`.
- **Backward compatibility:**
  - Verifiers accept certificates carrying `entitlements` only, `features` only, or both.
  - Verifiers accept certificates with or without `nonce`, `plan`, `planCode`, `keyId`, or `offlineGraceDays`.
  - Newly issued Central Authority certificates emit `features`, `entitlements`, `plan`, `planCode`, and `nonce` so older installed APKs (v1.2.x–v1.3.0), v1.3.1, and Windows License Manager v1.4.3 all verify them natively.

## 8. Error Diagnostic Categories

Clients map failures internally to explicit diagnostic categories while keeping user-facing messages safe (never logging private keys, full licence keys, signatures, or customer PII):

- `FILE_ACCESS_ERROR` / `FILE_EMPTY` / `FILE_TOO_LARGE`
- `INVALID_JSON` / `UNRECOGNIZED_SCHEMA`
- `UNSUPPORTED_SCHEMA_VERSION`
- `MISSING_PAYLOAD_FIELDS`
- `UNSUPPORTED_ALGORITHM`
- `UNKNOWN_KEY_ID`
- `PUBLIC_KEY_MISMATCH`
- `SIGNATURE_INVALID`
- `PRODUCT_MISMATCH`
- `DEVICE_MISMATCH`
- `LICENSE_EXPIRED`
- `LICENSE_REVOKED`
- `LICENSE_SUSPENDED`
- `INVALID_LICENCE_STATUS`
