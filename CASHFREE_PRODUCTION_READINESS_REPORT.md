# Nextora POS — Cashfree Production Payment Integration Audit & Hardening Report

**Date:** 2026-12-26  
**Repository:** `nx-landing-page`  
**Target Production Domain:** `https://products.nextoracreations.co.in`  
**Configured Domain (in repo/deploy configs):** `https://products.nextoracreations.co.in` *(updated from `pos.nextoracreations.co.in`)*  
**Payment Gateway:** Cashfree Payment Gateway (`x-api-version: 2026-01-01`)  
**Verdict:** **NOT READY FOR LIVE PRODUCTION ACCEPTANCE YET.** All 56/56 discovered automated tests pass inside Python 3.12.16 + Django 5.1.15 (matching the production `Dockerfile`), domains in repo configs match `https://products.nextoracreations.co.in`, migrations are additive, and Ed25519 keys are unchanged. However, local `.env` lacks `CASHFREE_SECRET_KEY`, `.dockerignore` is missing (risking baking secrets into Docker image layers), and live AWS Lightsail state plus Cashfree Dashboard configuration have NOT been verified.

---

## 0. Final Deployment Readiness Matrix (Audit Sign-Off)

### Verified in local code
- **Domain alignment:** Zero active `pos.nextoracreations.co.in` references or filenames remain across code, configs, CI, Nginx, and docs (`CASHFREE_PRODUCTION_READINESS_REPORT.md` line 6 retains only one historical note). Unrelated domains (`support@nextoracreations.co.in`, `nextorapos.in` in local `.env`) were not altered.
- **Cashfree API version & endpoint:** `CASHFREE_ENV=production` selects `https://api.cashfree.com/pg`; `CASHFREE_API_VERSION=2026-01-01`; `can_simulate` is `False`; `validate_config()` fails closed when credentials are missing.
- **Webhook route, payload version & events:** Route `/api/v1/payments/webhook/` (`POST`, CSRF-exempt, no auth) verifies `x-webhook-signature` + `x-webhook-timestamp` on exact raw body via HMAC-SHA256 + Base64 + `hmac.compare_digest`, uses `x-idempotency-key` (`2025-01-01+` webhook header), and handles `PAYMENT_SUCCESS_WEBHOOK` (`SUCCESS` & `PENDING`), `PAYMENT_FAILED_WEBHOOK`, and `PAYMENT_USER_DROPPED_WEBHOOK`.
- **Additive migrations:** `orders.0002_order_idempotency_key` (1 nullable unique `varchar(100)`) and `payments.0002_webhookevent_attempt_count_webhookevent_last_error_and_more` (5 defaulted/indexed fields) contain zero destructive operations (`DropField`, `RenameField`, `RemoveField`, `RunSQL`).
- **Ed25519 signing identity unchanged:** `LICENSING_ED25519_PRIVATE_KEY_B64` (len 44, SHA-256 prefix `dbebfc3fd790`), `LICENSING_ED25519_PUBLIC_KEY_B64`, and `LICENSING_ED25519_FINGERPRINT` (`36b0b75cde4889d662dc080e1161d783784501b0fd2b3b78f6b8a30173f0e6f8`) match `production-env-section.txt` identically (no secret values printed).
- **Local `.env` Cashfree credentials check (no secrets printed):** `CASHFREE_APP_ID` present (`len=34`, digit-prefixed prod format, not `TEST_`); **`CASHFREE_SECRET_KEY` MISSING (`len=0`)**; `CASHFREE_WEBHOOK_URL` and `CASHFREE_RETURN_URL_BASE` empty; `ALLOWED_HOSTS` in local `.env` is `127.0.0.1,localhost,nextorapos.in,www.nextorapos.in` (missing `products.nextoracreations.co.in`).
- **Compose & scripts consistency:** Both `deploy/lightsail/docker-compose.lightsail.yml` and `docker-compose.prod.yml` pass `docker compose config`. Lightsail scripts (`deploy.sh`, `backup-db.sh`, `restore-db.sh`), `.github/workflows/deploy-lightsail.yml`, and rollback instructions consistently reference `deploy/lightsail/docker-compose.lightsail.yml` with container names `nx_postgres` and `nx_web` and image `nx-landing-page-web:latest` / `:previous`. (`docker-compose.prod.yml` uses project `nx-landing-page` with different volume/network names and is referenced only by `deploy/HOSTINGER_DEPLOY.md`.)
- **New audit findings (reported, NOT changed during this read-only audit):**
  - **Missing `.dockerignore`:** `Dockerfile` runs `COPY . .`, so building locally or on CI with `.env`, `production-env-section.txt`, `db.sqlite3`, or `.git/` present would bake secrets/data into Docker image layers.
  - **CI test command scope:** `.github/workflows/deploy-lightsail.yml:36` runs `python manage.py test apps.licensing apps.orders --verbosity=2` (omits `apps.payments`).
  - **Local `docker-compose.lightsail.yml` env gap:** `env_file: ../../.env` injects the host `.env` cleanly while `environment:` overrides `DEBUG: "False"` and `DATABASE_URL`; however, local `.env` lacks `CASHFREE_SECRET_KEY`, `CASHFREE_WEBHOOK_URL`, `CASHFREE_RETURN_URL_BASE`, and `products.nextoracreations.co.in` in `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS`.

### Verified in Python 3.12 Docker tests
Executed in a disposable `python:3.12-slim` container (with `.env`, `production-env-section.txt`, `db.sqlite3`, `.git`, `.agent` excluded):
- **Runtime:** `Python 3.12.16`, `Django 5.1.15`
- `python manage.py check`: **PASS** (`System check identified no issues (0 silenced).`)
- `python manage.py makemigrations --check --dry-run`: **PASS** (`No changes detected`)
- `python manage.py test --verbosity=2`: **PASS — `Found 56 test(s). Ran 56 tests in 2.810s — OK`** (`0` failures, `0` errors)
  - `apps.licensing`: **22/22 passed**
  - `apps.orders`: **9/9 passed** (both template tests pass on Python 3.12)
  - `apps.payments`: **25/25 passed**
- `python manage.py test apps.payments apps.orders --verbosity=1`: **PASS — `Found 34 test(s). Ran 34 tests in 2.021s — OK`**

### Verified on AWS production
- **None.** No SSH access or AWS credentials exist in this environment; no deployment, migration, DB modification, or live HTTP probe was performed.

### Manually pending in Cashfree dashboard
- Confirm Production API Key pair (`CASHFREE_APP_ID` + `CASHFREE_SECRET_KEY`) is active and matches AWS `/opt/nx-landing-page/.env`.
- Whitelist `https://products.nextoracreations.co.in` (HTTPS only, no port).
- Register webhook endpoint `https://products.nextoracreations.co.in/api/v1/payments/webhook/` using webhook payload version **`2025-01-01`** and subscribe to:
  - `PAYMENT_SUCCESS_WEBHOOK`
  - `PAYMENT_FAILED_WEBHOOK`
  - `PAYMENT_USER_DROPPED_WEBHOOK`
- Confirm enabled payment methods (UPI, Cards, NetBanking) and enable API / success-rate alerts.

### Not verified
- Which Compose file (`deploy/lightsail/docker-compose.lightsail.yml` vs `docker-compose.prod.yml`) is actively running inside `/opt/nx-landing-page` on AWS Lightsail.
- Presence and validity of `CASHFREE_SECRET_KEY`, `CASHFREE_WEBHOOK_URL`, `CASHFREE_RETURN_URL_BASE`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `CORS_ALLOWED_ORIGINS`, and `LICENSING_ED25519_*` inside the **running** AWS web container.
- Live PostgreSQL health, applied migrations, HTTPS/SSL cert validity, DNS cutover (`products.nextoracreations.co.in`), Nginx static serving, and public reachability of `/api/v1/payments/webhook/`.
- End-to-end browser checkout modal (no Jest/Playwright harness installed locally).
- Dependency vulnerability scan (`pip-audit` / `osv-scanner` not installed locally).
- Live payment + webhook delivery + test refund validation.

---

## 1. Executive Summary

This audit inspected the complete Nextora POS Cashfree payment pipeline end-to-end: frontend checkout (`checkout.js` + `checkout_modal.html` + `order_confirmation.html`), order creation & verification APIs (`apps/orders/views.py`), Cashfree client & webhook handler (`apps/payments/services/cashfree_service.py`, `apps/payments/views.py`), order/payment data models (`apps/orders/models.py`, `apps/payments/models.py`), Ed25519 licence issuance (`apps/licensing/services/licensing_service.py`), Meta CAPI purchase dispatch (`apps/analytics/services/meta_capi_service.py`), settings, Docker/Nginx configs, and the test suite.

**Key outcomes:**
- **Fixed Django test discovery** (missing `__init__.py` files caused `python manage.py test` to discover 0 tests / fail on namespace packages under Python 3.12). Now discovers all **56 tests**.
- **Discovered and fixed a real Decimal/float bug** in `ProductPackage.base_amount`, `tax_amount`, and `savings_amount` (`apps/products/models.py`).
- **Hardened payment verification** to enforce exact `Decimal` amount matching, currency matching, `order_id` matching, and `cf_order_id` matching, with non-JSON/network failures strictly unverified (`NETWORK_ERROR` / `API_ERROR` / `CONFIG_ERROR`).
- **Hardened webhook idempotency & transaction boundaries**: atomic DB-backed event claiming (`IntegrityError` race safe), row locking (`select_for_update`), external Cashfree API verification moved *outside* DB transactions, HTTP `503` on retryable verification failures so Cashfree retries, HTTP `404` on unknown orders (not silently marked processed), oversized `x-idempotency-key` hashing, and strict protection preventing failed/dropped/pending webhooks from downgrading paid or shipped orders.
- **Hardened order creation**: backend-only pricing, active package & active product validation, `Idempotency-Key` deduplication backed by a nullable unique DB column, Cashfree HTTP call moved outside `transaction.atomic()`, validated Cashfree responses, and PII redaction inside stored `gateway_response` / `WebhookEvent.payload`.
- **Hardened public endpoint security & PII protection**: scoped DRF rate limiting on order create/verify/track/simulate, removed PII from unauthenticated `POST /api/v1/orders/<order_id>/verify/`, session-gated PII display with masked mobile/email on `order_confirmation.html`, removed raw `mobile_number` from tracking links, removed unused `CASHFREE_APP_ID` from global template context, and added `production-env-section.txt` to `.gitignore`.
- **Hardened licence issuance recovery**: `ensure_license_for_paid_order()` now locks the order row and works on post-PAID fulfillment states; added `reconcile_paid_licenses` management command (`--dry-run` supported); existing Ed25519 signing keys and fingerprint were **never modified**.
- **Hardened frontend checkout**: added `isSubmittingCheckout` double-click guard, per-attempt `Idempotency-Key` header, JSON parse guard, CSRF token + inline status feedback on `order_confirmation.html`.
- **Hardened Meta CAPI service**: idempotent duplicate skip, empty `full_name` guard, moved `access_token` out of URL query string into POST JSON body, guarded non-JSON responses.

---

## 2. Existing Architecture

```
Browser (landing.html + checkout_modal.html + static/js/checkout.js)
  │  POST /api/v1/orders/create/  (+ Idempotency-Key)
  ▼
OrderCreateAPIView (apps/orders/views.py)
  ├─ 1. Validates customer/address (OrderCreateSerializer), active ProductPackage + Product
  ├─ 2. Short atomic DB txn: Customer + Order (PENDING_PAYMENT) + Payment (PENDING)
  ├─ 3. Outside DB txn: CashfreeService.create_order_session() -> POST {base_url}/orders
  └─ 4. Stores cf_order_id, payment_session_id, Payment.INITIATED, sanitized response
  │
  ▼  cashfree.checkout({ paymentSessionId, redirectTarget: '_modal' })
Cashfree Hosted Checkout (sdk.cashfree.com/js/v3/cashfree.js)
  │
  ├──► Return URL / Modal completion -> POST /api/v1/orders/<order_id>/verify/
  │      └─ CashfreeService.verify_order_status() -> GET {base_url}/orders/{order_id}
  │         (exact Decimal amount, currency, order_id, cf_order_id)
  │         └─ mark_order_paid() [short atomic txn + select_for_update]
  │            └─ run_post_payment_side_effects() [outside txn]:
  │               ├─ ensure_license_for_paid_order() (Ed25519 Authority)
  │               └─ MetaCAPIService.send_purchase_event()
  │
  └──► Server Webhook -> POST /api/v1/payments/webhook/
         └─ CashfreeWebhookAPIView (apps/payments/views.py)
            ├─ Raw-body HMAC-SHA256 + Base64 + compare_digest verification
            ├─ Atomic DB WebhookEvent claim (unique event_id)
            ├─ Authoritative GET /orders/{order_id} outside DB locks
            ├─ mark_order_paid() / record_non_paid_attempt() (state machine protected)
            └─ Recoverable post-payment side effects outside DB lock
```

---

## 3. Audit Findings (Phase A)

| # | File Path | Function / Class | Severity | Defect Identified | Business / Security Impact |
|---|---|---|---|---|---|
| 1 | `apps/`, `apps/{analytics,orders,payments,products,shipping}/` | Package layout | High | Missing `__init__.py` files made Django apps PEP 420 namespace packages (`__file__ == None`). | `python manage.py test` discovered 0 tests (and fails with `TypeError` on Python 3.12 `unittest.TestLoader.discover`). |
| 2 | `apps/payments/services/cashfree_service.py` | `verify_order_status()` | Critical | Missing `order_currency`, `order_id`, and `cf_order_id` verification; used `float()` and `±0.01` tolerance. | Wrong currency/amount/order ID mismatch could approve payment; floating-point rounding risk. |
| 3 | `apps/payments/services/cashfree_service.py` | `__init__()`, `create_order_session()`, `verify_order_status()` | High | Silent fallback to sandbox on typoed `CASHFREE_ENV`; unguarded `response.json()`; missing `x-idempotency-key` header on order create; no validation of create-order response fields; no config validation helper. | Misconfigured env could hit wrong gateway; HTML 502 responses crashed views; repeated calls risked duplicate gateway orders. |
| 4 | `apps/payments/views.py` | `CashfreeWebhookAPIView.post()` | Critical | Non-atomic `.exists()` + `.create()` idempotency check; `verify_order_status` failure still set `is_processed=True` and returned HTTP 200; unknown order returned 200 leaving ambiguous row; missing `select_for_update()`. | Concurrent duplicate webhooks caused HTTP 500; temporary Cashfree outages permanently dropped paid orders; race conditions could corrupt status. |
| 5 | `apps/payments/views.py` | `CashfreeWebhookAPIView.post()` | Critical | Guard used `order.status != 'PAID'`, which evaluates `True` for `PROCESSING`/`PACKED`/`SHIPPED`/`DELIVERED`. | Late `FAILED`/`USER_DROPPED` webhooks could overwrite a `SUCCESS` payment record on fulfilled orders. |
| 6 | `apps/payments/views.py` | `CashfreeWebhookAPIView.post()` | High | Meta CAPI external HTTP call ran inside `transaction.atomic()` holding DB row locks; oversized `x-idempotency-key` could overflow `max_length=150`. | Slow/stalled HTTP requests exhausted DB connections/locks; oversized keys threw PostgreSQL `DataError`. |
| 7 | `apps/orders/views.py` | `OrderCreateAPIView.post()` | High | Wrapped external `create_order_session()` inside `@transaction.atomic()`; caught exception leaving orphaned order; no `Idempotency-Key` deduplication; did not check `product.is_active` or `promotional_price > 0`. | DB locks held during 15s network calls; double-clicks created duplicate orders; inactive products could still be ordered. |
| 8 | `apps/orders/views.py` | `OrderVerifyPaymentAPIView.post()` | High | Returned full `OrderDetailSerializer` (name, mobile, email, full street address) to unauthenticated callers guessing `order_id`. | Customer PII exposure via order ID enumeration. |
| 9 | `apps/orders/views.py` & `templates/order_confirmation.html` | `OrderConfirmationPageView` | High | Exposed full customer PII and embedded raw `mobile_number` in `/track-order/` link without verifying session ownership; no CSRF/feedback in verify fetch. | Guessing an `order_id` leaked PII and bypassed mobile verification on order tracking. |
| 10 | `apps/orders/views.py` | `_mark_order_paid_from_verification()` | High | Only checked `status == 'PAID'` (not post-paid states); wiped `gateway_response` without preserving `cf_order_id`; ran Meta CAPI inside DB lock; did not self-heal missing licences when already paid. | Potential state regression and unrecovered missing licences. |
| 11 | `apps/licensing/services/licensing_service.py` | `ensure_license_for_paid_order()` | Medium | Only issued licences when `status == 'PAID'`, ignoring `PROCESSING`/`PACKED`/`SHIPPED`/`DELIVERED`; lacked `select_for_update()` on order row; no reconciliation command. | Orders advanced by admin before retry could not self-heal missing licences; concurrent race possible. |
| 12 | `apps/products/models.py` | `ProductPackage.base_amount`, `tax_amount`, `savings_amount` | High | Mixed `Decimal` and `float` (`1 + (self.gst_percentage / 100)`), raising `TypeError` when instantiated with `Decimal` values. | Latent runtime crash and imprecise GST rounding. |
| 13 | `apps/analytics/services/meta_capi_service.py` | `send_purchase_event()` | Medium | Passed `access_token` in URL query string; `full_name.split()[0]` unsafe on empty name; no idempotency check before insert; unguarded `resp.json()`. | Token leakage in URL logs/tracebacks; `IntegrityError` on repeat calls. |
| 14 | `apps/payments/models.py` & `cashfree_service.py` | Audit storage | Medium | Stored raw customer email, phone, UPI ID, and `payment_session_id` in `gateway_response` and `WebhookEvent.payload`. | Unnecessary sensitive-data retention in DB/admin. |
| 15 | `apps/products/context_processors.py` | `product_pricing_context()` | Low | Injected unused `CASHFREE_APP_ID` into every template context. | Unnecessary credential metadata exposure. |
| 16 | `static/js/checkout.js` | `handleProceedToPayment()` | Medium | No in-flight double-click boolean guard; no `Idempotency-Key` header; unguarded `response.json()` and `verifyOrderServerSide()`. | Rapid clicks could submit duplicate order requests. |
| 17 | Repo root | `production-env-section.txt` | Critical | Untracked file containing Ed25519 private key & admin API token was NOT listed in `.gitignore`. | High risk of accidental secret commit to Git. *(Left untouched; added to `.gitignore`.)* |
| 18 | Env / Deploy configs | `.env` | High | Domain strings across codebase/Nginx/settings updated to `products.nextoracreations.co.in`. Local `.env` still has `DEBUG=True`, `CASHFREE_ENV=production`, **empty `CASHFREE_SECRET_KEY`**, empty webhook/return URLs, and old `ALLOWED_HOSTS`. | Production webhooks/redirects/CORS/CSRF will fail until production `.env` and live Nginx/SSL match `products.nextoracreations.co.in`. |

---

## 4. Issues Fixed (Phase B)

All defects #1–#17 above were fixed with minimal, targeted changes while preserving existing UI design, API response contracts (except PII removal on public verify), product pricing logic, and existing Ed25519 signing keys/fingerprint.

---

## 5. Files Changed

### Created
- `apps/__init__.py`
- `apps/analytics/__init__.py`
- `apps/analytics/services/__init__.py`
- `apps/orders/__init__.py`
- `apps/payments/__init__.py`
- `apps/payments/services/__init__.py`
- `apps/products/__init__.py`
- `apps/shipping/__init__.py`
- `apps/payments/services/fulfillment.py` — shared atomic payment state machine & recoverable post-payment side effects helper
- `apps/orders/migrations/0002_order_idempotency_key.py` — nullable unique `idempotency_key` on `Order`
- `apps/payments/migrations/0002_webhookevent_attempt_count_webhookevent_last_error_and_more.py` — retry/audit status fields on `WebhookEvent`
- `apps/licensing/management/commands/reconcile_paid_licenses.py` — idempotent recovery command (`--dry-run`)
- `apps/payments/tests.py` — 25 automated hardening tests
- `CASHFREE_PRODUCTION_READINESS_REPORT.md` — this report

### Modified
- `apps/payments/services/cashfree_service.py` — strict env/API-version validation, `validate_config()`, `sanitize_gateway_payload()`, exact `Decimal` verification, currency/order_id/cf_order_id checks, `x-idempotency-key` header, safe JSON/network handling, hardened HMAC raw-body verification
- `apps/payments/models.py` — added `order_id_ref`, `status`, `attempt_count`, `last_error`, `updated_at` to `WebhookEvent`
- `apps/payments/views.py` — atomic DB webhook claim, `select_for_update()` locking, retryable HTTP `503`, unknown order HTTP `404`, state-machine protection, oversized key hashing, side effects outside DB lock, throttling on simulate endpoint
- `apps/orders/models.py` — added nullable unique `idempotency_key` to `Order`
- `apps/orders/views.py` — active product/package/price validation, `Idempotency-Key` deduplication, external Cashfree call outside DB txn, PII-free verify response, session-gated confirmation PII masking, DRF scoped throttling
- `apps/products/models.py` — fixed `Decimal`/`float` bug in `base_amount`, `tax_amount`, `savings_amount`
- `apps/products/context_processors.py` — removed unused `CASHFREE_APP_ID` from template context
- `apps/licensing/services/licensing_service.py` — row lock & post-PAID status support in `ensure_license_for_paid_order()` (Ed25519 keys untouched)
- `apps/analytics/services/meta_capi_service.py` — idempotency, token moved to JSON body, empty name guard, safe JSON parsing
- `apps/orders/tests.py` — updated `verify_order_status` mock to match strict verification contract
- `nextora_pos/settings.py` — added DRF `DEFAULT_THROTTLE_RATES`
- `static/js/checkout.js` — double-click guard, per-attempt `Idempotency-Key`, safe JSON parse, guarded verification redirect
- `templates/order_confirmation.html` — masked PII for non-owner sessions, removed mobile from track link, CSRF header + inline feedback on verify button
- `.gitignore` — added `production-env-section.txt`

---

## 6. Database Migrations

Both migrations are **purely additive and non-destructive** (safe on existing PostgreSQL production tables):

1. `orders.0002_order_idempotency_key`
   - Adds `idempotency_key` (`CharField(max_length=100, unique=True, null=True, blank=True)`). PostgreSQL allows multiple `NULL` rows in a `UNIQUE` constraint, so zero impact on existing orders.
2. `payments.0002_webhookevent_attempt_count_webhookevent_last_error_and_more`
   - Adds `attempt_count` (`default=1`), `last_error` (`default=''`), `order_id_ref` (`default=''`, indexed), `status` (`default='RECEIVED'`, indexed), `updated_at` (`auto_now=True`).

**Note:** Local `db.sqlite3` and production PostgreSQL were **NOT** modified during this session. Migrations were verified against the ephemeral test database and `makemigrations --check --dry-run` reported `No changes detected`.

---

## 7. Security Improvements

- **Authoritative backend pricing:** Frontend `total_amount`, `amount`, `currency` fields are ignored completely.
- **Exact `Decimal` financial verification:** Amount, currency, `order_id`, and `cf_order_id` must all match Cashfree's `GET /pg/orders/{order_id}` response before fulfilment.
- **Cryptographic webhook auth:** Exact raw HTTP body HMAC-SHA256 + Base64 + `hmac.compare_digest`; rejects missing signature, missing/non-digit timestamp, and invalid signatures (HTTP `400`).
- **Fail-closed production posture:** Missing production credentials return HTTP `503` on order creation and `CONFIG_ERROR` on verification; simulation endpoint strictly returns HTTP `403`.
- **PII minimization:** Sensitive fields redacted in `gateway_response` and `WebhookEvent.payload`; unauthenticated verify returns no PII; confirmation page masks contact/address outside the buyer's session; tracking link no longer leaks raw mobile.
- **Rate limiting:** Scoped DRF throttles configured for `order_create` (`10/min`), `order_verify` (`30/min`), `order_track` (`15/min`), `payment_simulate` (`20/min`).
- **Token hygiene:** Meta CAPI `access_token` moved from URL query string to JSON body; `production-env-section.txt` added to `.gitignore`; no secret values logged or committed.
- **Zero key modification:** Existing Ed25519 signing keys and fingerprint were untouched.

---

## 8. Test Commands and Actual Results (Phase C)

Environment: Windows, **Python 3.14.7**, **Django 5.1.15** (note: `Dockerfile` targets `python:3.12-slim`).

| Command | Result |
|---|---|
| `python manage.py makemigrations --check --dry-run` | **PASS** — `No changes detected` |
| `python manage.py check` | **PASS** — `System check identified no issues (0 silenced).` |
| `python manage.py check --deploy` | **6 expected dev-env warnings** (local `.env` has `DEBUG=True`, so `W004/W008/W009/W012/W016/W018` fire locally; production Compose sets `DEBUG=False`) |
| `node --check static/js/checkout.js` | **PASS** — exit code `0` |
| `python manage.py test apps.payments --verbosity=2` | **PASS** — `Ran 25 tests in 1.025s — OK` |
| `python manage.py test apps.licensing --verbosity=1` | **PASS** — `Ran 22 tests in 0.507s — OK` |
| `python manage.py test apps.orders.tests.NextoraPOSFlowTests.<7 API/webhook tests>` | **PASS** — `Ran 7 tests in 0.187s — OK` |
| `python manage.py test --verbosity=2` (**Docker `python:3.12-slim`**, Python 3.12.16, Django 5.1.15) | **PASS** — `Found 56 test(s). Ran 56 tests in 2.810s — OK` (**22/22** licensing, **9/9** orders, **25/25** payments) |
| `python manage.py test apps.payments apps.orders --verbosity=1` (**Docker `python:3.12-slim`**) | **PASS** — `Found 34 test(s). Ran 34 tests in 2.021s — OK` |
| `python manage.py test --verbosity=1` (local Windows Python 3.14.7) | **56 discovered**: **54 passed, 2 errors** — both (`test_admin_login_and_detail_csv_export`, `test_pages_render_cleanly`) hit Django 5.1.15's known Python 3.14 `BaseContext.__copy__()` incompatibility (`AttributeError: 'super' object has no attribute 'dicts'`); both PASS on Python 3.12.16 above. |
| Direct template render check via `RequestFactory` | **PASS** — `/`, `/track-order/`, `/privacy-policy/`, `/terms-and-conditions/`, `/shipping-policy/`, `/refund-policy/`, `/admin-portal/login/`, `/order-confirmation/` all returned **HTTP 200** |

**Automated Frontend JS Test Harness:** No Jest/Vitest/Playwright runner is installed in this repository; `node --check static/js/checkout.js` syntax check passed. End-to-end browser checkout testing is **NOT VERIFIED**.

---

## 9. Remaining Gaps & `NOT VERIFIED` Items

1. **Missing `CASHFREE_SECRET_KEY` in local `.env`:** `CASHFREE_SECRET_KEY` is empty locally (`CASHFREE_APP_ID` is set, length 34, starts with `14905`). Live credential verification and eligible payment methods check are **NOT VERIFIED**.
2. **Live domain cutover (`products.nextoracreations.co.in`):** All repository configs (`settings.py`, `.env.example`, `.github/workflows/deploy-lightsail.yml`, Nginx configs, and docs) and `deploy/nginx/products.nextoracreations.co.in.conf` have been updated to `products.nextoracreations.co.in`. You still need to update the live server `.env`, DNS/SSL cert (Let's Encrypt), Nginx symlink on Lightsail, and Cashfree domain whitelisting.
3. **Live AWS Lightsail server checks:** This audit ran on the local Windows repository checkout, not over SSH on Lightsail. The following are **NOT VERIFIED**:
   - Running Docker Compose containers & PostgreSQL health
   - Production `.env` loaded inside the running `nx_web` container
   - Applied production migrations
   - Live HTTPS reachability & SSL certificate validity
   - Public reachability of `/api/v1/payments/webhook/`
   - Static asset serving from Nginx
4. **Python 3.12 test run:** **Resolved / Verified** — all **56/56** tests pass inside `python:3.12-slim` (Python 3.12.16, Django 5.1.15).
5. **Missing `.dockerignore` (added finding):** `Dockerfile` runs `COPY . .` without a `.dockerignore`, risking baking `.env`, `production-env-section.txt`, `db.sqlite3`, or `.git/` into image layers. Add `.dockerignore` before the next image build.
6. **Active AWS Compose file confirmation:** Locally, `deploy/lightsail/docker-compose.lightsail.yml` (`nx_postgres`, `nx_web`) matches all Lightsail deploy/backup/restore scripts and GitHub Actions, while `docker-compose.prod.yml` (`nx-landing-page` project) is referenced only by `deploy/HOSTINGER_DEPLOY.md`. Confirm on the AWS server (`docker ps` / running project label) before deploying or rolling back.
7. **Cashfree Dashboard actions (manual):** Domain whitelisting, webhook endpoint registration, enabled payment methods check, and API/SR alerts are **NOT VERIFIED**.
8. **Go-live security checklist status:**
   - Domain whitelisted: **NOT VERIFIED**
   - SDK initialized once per mode: **PASS** (`getCashfreeInstance` in `static/js/checkout.js`)
   - 3-state Promise handling (`error`, `redirect`, `paymentDetails`): **PASS**
   - Backend source of truth (`GET /pg/orders/{order_id}`): **PASS**
   - Webhook signature verified on raw body: **PASS**
   - Webhook idempotency (DB unique + atomic claim): **PASS**
   - Env vars used / no hardcoded keys: **PASS**
   - `production-env-section.txt` untracked file on disk: **WARNING** — now in `.gitignore`; consider removing from workspace root once safely backed up in secrets manager.
   - `return_url` uses HTTPS production domain (no localhost): **PENDING** (verify in prod `.env`)
   - API version pinned consistently (`2026-01-01`): **PASS**
   - Dependency vulnerability scanner (`pip-audit` / `osv-scanner`): **NOT RUN** (not installed locally)

---

## 10. Production Deployment Steps

1. Verify DNS, Let's Encrypt SSL cert, and Nginx site config on Lightsail for `products.nextoracreations.co.in`.
2. Ensure the production `.env` on Lightsail contains:
   ```env
   DEBUG=False
   DJANGO_SECRET_KEY=<strong-random-50+-char-key>
   ALLOWED_HOSTS=<domain>,localhost,127.0.0.1
   CSRF_TRUSTED_ORIGINS=https://<domain>
   CORS_ALLOWED_ORIGINS=https://<domain>
   CASHFREE_APP_ID=<PROD_APP_ID>
   CASHFREE_SECRET_KEY=<PROD_SECRET_KEY>
   CASHFREE_ENV=production
   CASHFREE_API_VERSION=2026-01-01
   CASHFREE_WEBHOOK_URL=https://<domain>/api/v1/payments/webhook/
   CASHFREE_RETURN_URL_BASE=https://<domain>
   ```
   Verify **existing** `LICENSING_ED25519_*` variables remain unchanged.
3. Back up PostgreSQL before deploying (`deploy/lightsail/backup-db.sh`).
4. Build and run the full test suite inside the Python 3.12 Docker image:
   ```bash
   docker compose -f deploy/lightsail/docker-compose.lightsail.yml run --rm web python manage.py test --verbosity=2
   ```
5. Deploy via `deploy/lightsail/deploy.sh` (runs `check`, `migrate --noinput`, `collectstatic --noinput`, static sync, container restart, health check).
6. Verify migration status and check for any unissued paid licences:
   ```bash
   docker compose -f deploy/lightsail/docker-compose.lightsail.yml exec web python manage.py showmigrations orders payments
   docker compose -f deploy/lightsail/docker-compose.lightsail.yml exec web python manage.py reconcile_paid_licenses --dry-run
   ```
7. Verify config inside the running container (without printing secret values):
   ```bash
   docker compose -f deploy/lightsail/docker-compose.lightsail.yml exec web python -c "from apps.payments.services.cashfree_service import CashfreeService; s=CashfreeService(); print('env=',s.env,'configured=',s.is_configured,'issues=',s.validate_config())"
   ```
8. Verify HTTPS, SSL certificate, and webhook route reachability (unauthenticated POST should return HTTP `400 {"error":"Invalid signature"}`, never `404`/`500`):
   ```bash
   curl -i -X POST https://<domain>/api/v1/payments/webhook/ -H 'Content-Type: application/json' -d '{}'
   ```

---

## 11. Cashfree Dashboard Configuration

In **Cashfree Merchant Dashboard (Production) → Payment Gateway → Developers**:

1. **API Keys:** Confirm active Production App ID & Secret Key match server `.env`.
2. **Whitelisting:** Whitelist `https://<domain>` (HTTPS only, no port).
3. **Webhooks → Configuration → Add Webhook Endpoint:**
   - **URL:** `https://products.nextoracreations.co.in/api/v1/payments/webhook/`
   - **Version:** `2025-01-01` *(recommended webhook payload version with `x-idempotency-key`)*
   - **Required event subscriptions:**
     - `PAYMENT_SUCCESS_WEBHOOK`
     - `PAYMENT_FAILED_WEBHOOK`
     - `PAYMENT_USER_DROPPED_WEBHOOK`
   - *(Optional, currently logged as `IGNORED` safely until implemented: `REFUND_STATUS_WEBHOOK`, `SETTLEMENT_INITIATED`, `SETTLEMENT_SUCCESS`, `SETTLEMENT_FAILED`, `SETTLEMENT_REVERSED`.)*
4. **Firewall / IP allowlist (if enabled):** Production Cashfree webhook egress IPs:
   - `52.66.101.190`
   - `3.109.102.144`
   - `18.60.134.245`
   - `18.60.183.142`
   *(Port 443, HTTPS only)*
5. **Payment Methods:** Confirm UPI, Cards, and NetBanking are enabled under **Settings → Payment Gateway → Payment Methods**.
6. **API Alerts:** Enable API & success-rate alerts under **Developers → Rate Limits**.

---

## 12. Live-Payment Validation Checklist

1. Verify `CashfreeService().validate_config()` returns `[]` in prod container.
2. Perform a small controlled live payment (e.g., temporary ₹1 test package or single live order — **never** bypass backend pricing) and verify:
   - Checkout modal opens in `production` mode without domain-whitelisting errors.
   - Payment completes and appears as `PAID` in Cashfree Dashboard.
   - Webhook arrives over HTTPS, passes HMAC signature verification, records `WebhookEvent` with `status='PROCESSED'`, `is_processed=True`.
   - `GET /pg/orders/{order_id}` confirms `PAID`, exact `Decimal` amount, `INR`, and matching `cf_order_id`.
   - `Order.status == 'PAID'`, `Payment.payment_status == 'SUCCESS'`, `Payment.signature_verified == True`, `paid_at` populated.
   - Exactly **one** `License` record is created for the order with existing Ed25519 key identity intact.
   - Replaying the webhook produces `already_processed` (HTTP `200`) with zero duplicate history/licences.
   - Order confirmation page shows confirmed status; unauthenticated check in incognito masks customer PII.
   - Issue a test refund in Cashfree Dashboard and verify settlement/accounting.

---

## 13. Rollback Procedure

1. **Application container rollback:**
   ```bash
   docker tag nx-landing-page-web:previous nx-landing-page-web:latest
   SKIP_ENTRY_MIGRATE=true SKIP_ENTRY_COLLECTSTATIC=true \
     docker compose -f deploy/lightsail/docker-compose.lightsail.yml up -d --no-deps web
   git reset --hard "$(cat /opt/nx-landing-page/.last_good_rollback_sha)"
   ```
2. **Database migrations rollback (only if strictly needed — both new migrations are backward-compatible and safe to leave in place):**
   ```bash
   docker compose -f deploy/lightsail/docker-compose.lightsail.yml exec web python manage.py migrate orders 0001_initial
   docker compose -f deploy/lightsail/docker-compose.lightsail.yml exec web python manage.py migrate payments 0001_initial
   ```
3. **Full DB restore (last resort):** Use `deploy/lightsail/restore-db.sh` with the pre-deploy backup archive. Never drop or reset the production database without a verified backup.
