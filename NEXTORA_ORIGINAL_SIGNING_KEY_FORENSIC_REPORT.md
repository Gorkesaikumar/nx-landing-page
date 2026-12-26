# NEXTORA ORIGINAL SIGNING KEY FORENSIC REPORT

> **Audit date:** 2026-12-25  
> **Audit mode:** Strictly read-only forensic recovery  
> **Secret exposure policy:** Zero private-key bytes, seeds, or Base64 private values were printed, logged, or included in this report.

---

## A. Executive Summary

- **Was the original private key found?** **YES.**
- **Location:** `D:\nx-landing-page\.env` (`LICENSING_ED25519_PRIVATE_KEY_B64`), alongside matching `LICENSING_ED25519_PUBLIC_KEY_B64` and `LICENSING_ED25519_FINGERPRINT`.
- **Was its authenticity cryptographically verified?** **YES.** The 32-byte raw Ed25519 private key derives the exact public key and full 64-character SHA-256 PEM SubjectPublicKeyInfo fingerprint pinned as `CENTRAL_PUBLIC_KEY` in `NextoraMiniPOS`.
- **Git exposure check:** **Clean.** `.env` is ignored by `.gitignore`, is not tracked in Git, and the private key value does **not** appear in any commit in `D:\nx-landing-page` Git history.
- **No production files or keys were modified.** No replacement key was generated.

**Final Status:** `ORIGINAL_KEY_RECOVERED_AND_VERIFIED`

---

## B. Repository Investigation

### 1. Directories Examined

All 12 Nextora-related directories discovered under `D:\` were scanned (excluding generated/vendor folders such as `node_modules`, `.git` internals, `build`, `dist`, `out`, `.next`, `__pycache__`, `.venv`, `venv`, `staticfiles`, and Gradle caches):

1. `D:\nx-landing-page` (Django Central Licensing Authority)
2. `D:\NEXTORA-POS-MANAGER` (Electron/Next.js Desktop Licence Manager)
3. `D:\nextora_mobile` (`NextoraMiniPOS`, `nextora_license_server`, `docs`, `releases`)
4. `D:\Nextora Mini POS Legacy`
5. `D:\Nextora Print Service`
6. `D:\NEXTORA-INVOICE-GENERATOR`
7. `D:\nextora-pos-electron`
8. `D:\nextora-pos-owner`
9. `D:\NEXTORA-SECURE` (Android APK release keystore only — not a licensing Ed25519 key)
10. `D:\NEXTORA-WEBSITE`
11. `D:\nextora-whatsapp`
12. `D:\NEXTORA_POS`

Additionally, the public key file at `%APPDATA%\nextora-license-manager\keys\nextora-public-key.pem` was inspected read-only.

### 2. Relevant Implementation Files

| File | Role |
|---|---|
| `D:\nx-landing-page\apps\licensing\services\signing_service.py` | Central Ed25519 signing, public-key derivation, SHA-256 PEM SPKI fingerprinting, `keyId` (`fingerprint[:16]`), `sign_license_envelope()`, `get_public_key_info()` |
| `D:\nx-landing-page\.env` | Local environment file containing the **original Central Authority private key**, public key, and fingerprint (values not reproduced here) |
| `D:\nx-landing-page\.env.example` | Template showing blank `LICENSING_ED25519_*` placeholders |
| `D:\nx-landing-page\NEXTORA_LICENSING_ARCHITECTURE_AUDIT.md` | Architecture audit documenting the 4 trusted Ed25519 public keys |
| `D:\nextora_mobile\NextoraMiniPOS\src\services\licensing\license.validator.ts` | Mobile POS verifier pinning all 4 trusted Ed25519 public keys and SHA-256 fingerprints |
| `D:\nextora_mobile\nextora_license_server\keys\ed25519_private.pem` | Secondary **legacy** Ed25519 private key (PKCS#8 PEM) — **not** the Central Authority key |
| `D:\NEXTORA-POS-MANAGER\src\main\crypto\signing-key-store.ts` | Desktop Manager key store implementation |
| `D:\NEXTORA-POS-MANAGER\src\main\crypto\signing.ts` | Desktop Manager signing logic |

### 3. Git-History Investigation Results

| Repository | `.git` Present | `.env` Tracked | `LICENSING_ED25519_PRIVATE_KEY_B64` Refs | Private Key Value Found in History |
|---|---|---|---|---|
| `D:\nx-landing-page` | Yes | No (`.gitignore:2:.env`) | Commit `5a08da6` (variable name in `.env.example`, `signing_service.py`, docs) | **No (`False`)** |
| `D:\NEXTORA-POS-MANAGER` | Yes | No (`.env.example` only) | None | **No** |
| `D:\nextora_mobile\NextoraMiniPOS` | No | N/A | N/A | N/A |
| `D:\nextora_mobile\nextora_license_server` | No | N/A | N/A | N/A |

Other Nextora `.env` files checked (`NEXTORA-INVOICE-GENERATOR`, `nextora-pos-owner`, `NEXTORA-WEBSITE`, `nextora-whatsapp`, `nextora-whatsapp\backend`, `NEXTORA_POS`) contained **no** `ED25519` or `LICENSING_ED25519` references.

Git remote in `D:\nx-landing-page`: `origin https://github.com/Gorkesaikumar/nx-landing-page.git`. Because the private key value is absent from all commits and `.env` is ignored, there is no evidence of Git-based key leakage.

---

## C. Key Findings

### 1. Recovered Original Central Authority Private Key (Match)

- **Location:** `D:\nx-landing-page\.env` → `LICENSING_ED25519_PRIVATE_KEY_B64` (contents withheld)
- **Key type & format:** Ed25519 raw 32-byte private key seed, Base64-encoded (44 characters)
- **Derived raw public key (Base64):** `21j4bXDPaZG/YiQ2q3/fe+bMg3JL11Fy6ooDsZCPaNg=`
- **Matches `LICENSING_ED25519_PUBLIC_KEY_B64` in `.env`:** `True`
- **Full SHA-256 fingerprint (PEM SPKI, normalized UTF-8):** `36b0b75cde4889d662dc080e1161d783784501b0fd2b3b78f6b8a30173f0e6f8`
- **Matches `LICENSING_ED25519_FINGERPRINT` in `.env`:** `True`
- **Key ID (`fingerprint[:16]`):** `36b0b75cde4889d6`
- **Embedded public key match:** **EXACT 100% match** to `CENTRAL_PUBLIC_KEY_BASE64` and `CENTRAL_PUBLIC_KEY_FINGERPRINT` in `D:\nextora_mobile\NextoraMiniPOS\src\services\licensing\license.validator.ts`

### 2. Other Candidate Private Key Located (Do Not Use for Central Authority)

- **Location:** `D:\nextora_mobile\nextora_license_server\keys\ed25519_private.pem` (contents withheld)
- **Key type & format:** Ed25519 PKCS#8 PEM (`119` bytes)
- **Derived raw public key (Base64):** `onRE4Aov9c5caEtNncz1fPJ2YFABj5OLauXl6AT+7hM=`
- **Full SHA-256 fingerprint:** `2897cdcadb11d42041315d33e45f9e050279f71c66b56614c351f1cdc77cfba5`
- **Key ID:** `2897cdcadb11d420`
- **Embedded public key match:** Matches `LEGACY_PUBLIC_KEY` (`2897cdca...`) — **NOT** the Central Authority key (`36b0b75c...`)

### 3. All Four Trusted Public Keys in `NextoraMiniPOS`

Every embedded public key in `D:\nextora_mobile\NextoraMiniPOS\src\services\licensing\license.validator.ts` was verified for internal consistency (derived PEM SPKI SHA-256 equals hardcoded fingerprint):

| Key Name | Purpose | Key ID | Full SHA-256 Fingerprint | Private Key Found? |
|---|---|---|---|---|
| `CENTRAL_PUBLIC_KEY` | Django Central Authority (`/opt/nx-landing-page`) | `36b0b75cde4889d6` | `36b0b75cde4889d662dc080e1161d783784501b0fd2b3b78f6b8a30173f0e6f8` | **YES** (`D:\nx-landing-page\.env`) |
| `PINNED_PUBLIC_KEY` | Desktop Manager Primary Authority | `b079818a4fb0f5b1` | `b079818a4fb0f5b149b9455ef81c7abc8197d9c3071d9b48fd5d6864f0ca8b72` | Public key verified at `%APPDATA%\nextora-license-manager\keys\nextora-public-key.pem` (`signing-key.json` not present at that path) |
| `MANAGER_PUBLIC_KEY` | Desktop Secondary Authority | `d0d00019ecc5a25a` | `d0d00019ecc5a25a674f1933081f3d72ced180290d413765eef219fcd22124ea` | Not located in scanned repos |
| `LEGACY_PUBLIC_KEY` | Legacy License Server | `2897cdcadb11d420` | `2897cdcadb11d42041315d33e45f9e050279f71c66b56614c351f1cdc77cfba5` | **YES** (`D:\nextora_mobile\nextora_license_server\keys\ed25519_private.pem`) |

---

## D. Compatibility Assessment

- **Existing Mobile POS (`NextoraMiniPOS`):** **100% compatible.** `CENTRAL_PUBLIC_KEY_BASE64` (`21j4bXDPaZG/YiQ2q3/fe+bMg3JL11Fy6ooDsZCPaNg=`) and `CENTRAL_PUBLIC_KEY_FINGERPRINT` (`36b0b75cde4889d662dc080e1161d783784501b0fd2b3b78f6b8a30173f0e6f8`) already trust this exact recovered key. No app update or rebuild is required.
- **Existing Desktop Manager (`NEXTORA-POS-MANAGER`):** **Compatible.** Desktop Manager routes new device-bound issuance to the Central Django Authority and does not require any key change.
- **Existing customer licences:** **Fully preserved.** Licences signed with `b079818a...`, `d0d00019...`, `36b0b75c...`, or `2897cdca...` continue verifying offline without disruption.
- **Key rotation required?** **NO.** The original private key was never committed to Git and matches the expected public key exactly.

---

## E. Final Result

`ORIGINAL_KEY_RECOVERED_AND_VERIFIED`

---

## F. Recommended Next Action

1. **Securely copy** the three existing `LICENSING_ED25519_*` values directly from `D:\nx-landing-page\.env` into the production server's `/opt/nx-landing-page/.env` (over SSH/SCP or a secret manager — do **not** paste them into chat, tickets, or Git).
2. **Restart** the Django service/container at `/opt/nx-landing-page` so the updated environment variables load.
3. **Verify** via `get_public_key_info()` / the public key endpoint on production that it reports:
   - `keyId`: `36b0b75cde4889d6`
   - `fingerprint`: `36b0b75cde4889d662dc080e1161d783784501b0fd2b3b78f6b8a30173f0e6f8`
   - `publicKeyBase64`: `21j4bXDPaZG/YiQ2q3/fe+bMg3JL11Fy6ooDsZCPaNg=`
4. **Back up** the three `LICENSING_ED25519_*` values in an encrypted offline password manager or secret vault so the local `.env` is never the sole copy.
5. **Do not** rotate or overwrite the key, and do **not** use the legacy key from `nextora_license_server\keys\ed25519_private.pem` in Django.
