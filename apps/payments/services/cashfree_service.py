import base64
import hashlib
import hmac
import logging
import re
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import requests
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

_QUANT_TWO_DP = Decimal('0.01')
_API_VERSION_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SENSITIVE_KEYS = frozenset({
    'customer_email',
    'customer_phone',
    'customer_name',
    'email',
    'phone',
    'mobile',
    'mobile_number',
    'upi_id',
    'upi_payer_account_number',
    'card_number',
    'cvv',
    'authorization',
    'x-client-secret',
    'client_secret',
    'secret_key',
    'secret',
    'password',
    'access_token',
    'payment_session_id',
})


def _to_decimal(value):
    """Safely converts a numeric/string value to a 2-decimal-place Decimal."""
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = Decimal(str(value).strip())
        if not dec.is_finite():
            return None
        return dec.quantize(_QUANT_TWO_DP, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return None


def sanitize_gateway_payload(obj):
    """
    Returns a copy of a Cashfree JSON payload with sensitive customer/payment
    fields redacted while preserving IDs, statuses, amounts, currencies,
    error codes, payment_group, and timestamps for auditing.
    """
    if isinstance(obj, dict):
        cleaned = {}
        for key, val in obj.items():
            key_lower = str(key).lower()
            if key_lower in _SENSITIVE_KEYS:
                cleaned[key] = '[REDACTED]' if val not in (None, '') else val
            else:
                cleaned[key] = sanitize_gateway_payload(val)
        return cleaned
    if isinstance(obj, list):
        return [sanitize_gateway_payload(item) for item in obj]
    return obj


class CashfreeService:
    VALID_ENVS = ('sandbox', 'production')
    SUPPORTED_API_VERSIONS = frozenset({'2026-01-01', '2025-01-01', '2023-08-01'})

    def __init__(self):
        self.app_id = (getattr(settings, 'CASHFREE_APP_ID', '') or '').strip()
        self.secret_key = (getattr(settings, 'CASHFREE_SECRET_KEY', '') or '').strip()
        self.env = (getattr(settings, 'CASHFREE_ENV', 'sandbox') or '').strip().lower()
        self.api_version = (getattr(settings, 'CASHFREE_API_VERSION', '2026-01-01') or '').strip()
        self.webhook_url = (getattr(settings, 'CASHFREE_WEBHOOK_URL', '') or '').strip()
        self.return_url_base = (getattr(settings, 'CASHFREE_RETURN_URL_BASE', '') or '').strip().rstrip('/')

        if self.env not in self.VALID_ENVS:
            raise ValueError(
                f"Invalid CASHFREE_ENV configuration: expected one of {self.VALID_ENVS}."
            )
        if not _API_VERSION_RE.match(self.api_version):
            raise ValueError("Invalid CASHFREE_API_VERSION format: expected YYYY-MM-DD.")

        if self.env == 'production':
            self.base_url = "https://api.cashfree.com/pg"
        else:
            self.base_url = "https://sandbox.cashfree.com/pg"

    @property
    def is_configured(self):
        return bool(self.app_id and self.secret_key)

    @property
    def can_simulate(self):
        """Simulation is strictly forbidden in production or when live keys are configured."""
        return bool(
            getattr(settings, 'DEBUG', False)
            and self.env != 'production'
            and not self.is_configured
        )

    def validate_config(self):
        """Returns a list of non-secret configuration issues (empty when healthy)."""
        issues = []
        if self.env == 'production' and not self.is_configured:
            issues.append("CASHFREE_CONFIG_MISSING: Production credentials are not configured.")
        if self.env == 'production' and self.app_id.startswith('TEST_'):
            issues.append("CASHFREE_ENV_KEY_MISMATCH: Sandbox App ID configured in production mode.")
        if self.env == 'sandbox' and self.app_id.startswith('PROD_'):
            issues.append("CASHFREE_ENV_KEY_MISMATCH: Production App ID configured in sandbox mode.")
        if self.api_version not in self.SUPPORTED_API_VERSIONS:
            issues.append(f"CASHFREE_API_VERSION_UNRECOGNIZED: {self.api_version}")
        if self.env == 'production' and self.webhook_url and not self.webhook_url.startswith('https://'):
            issues.append("CASHFREE_WEBHOOK_URL_INSECURE: Must use HTTPS in production.")
        if self.env == 'production' and self.return_url_base and not self.return_url_base.startswith('https://'):
            issues.append("CASHFREE_RETURN_URL_INSECURE: Must use HTTPS in production.")
        return issues

    def _get_headers(self, idempotency_key=None):
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Connection': 'keep-alive',
            'x-client-id': self.app_id,
            'x-client-secret': self.secret_key,
            'x-api-version': self.api_version,
            'x-request-id': str(uuid.uuid4()),
        }
        if idempotency_key:
            headers['x-idempotency-key'] = str(idempotency_key)[:100]
        return headers

    def get_eligible_payment_methods(self, amount=5499):
        """Fetches activated payment methods from Cashfree for the given amount."""
        if not self.is_configured:
            return []
        dec_amount = _to_decimal(amount)
        if dec_amount is None or dec_amount <= 0:
            return []
        url = f"{self.base_url}/eligibility/payment_methods"
        payload = {"queries": {"amount": float(dec_amount)}}
        try:
            response = requests.post(url, headers=self._get_headers(), json=payload, timeout=15)
            data = response.json()
            if response.status_code == 200 and isinstance(data, list):
                return [
                    item.get('entity_value')
                    for item in data
                    if isinstance(item, dict) and item.get('eligibility') is True
                ]
            logger.error("Cashfree eligibility check failed: HTTP %s", response.status_code)
            return []
        except (requests.RequestException, ValueError):
            logger.exception("Cashfree eligibility API error")
            return []

    def create_order_session(self, order, return_url, idempotency_key=None):
        """
        Creates a Cashfree PG order session server-side using authoritative order.total_amount.
        Returns dict: { payment_session_id, cf_order_id, is_simulation, cf_environment, raw_response }.
        """
        dec_amount = _to_decimal(order.total_amount)
        if dec_amount is None or dec_amount <= Decimal('0.00'):
            logger.error("CASHFREE_INVALID_AMOUNT: Refusing to create order %s with invalid amount.", order.order_id)
            raise ValueError("Order amount must be greater than zero.")

        order_currency = (order.currency or 'INR').strip().upper()

        if not self.is_configured:
            if not self.can_simulate:
                logger.error("CASHFREE_CONFIG_MISSING: Cannot create session for %s in env=%s", order.order_id, self.env)
                raise RuntimeError(
                    "Payment gateway is not configured in this environment."
                )
            logger.warning(
                "Cashfree credentials not configured (DEBUG/sandbox). Using simulation session for %s",
                order.order_id,
            )
            simulated_session_id = f"sim_session_{order.order_id}_{int(timezone.now().timestamp())}"
            return {
                'payment_session_id': simulated_session_id,
                'cf_order_id': f"cf_sim_{order.order_id}",
                'is_simulation': True,
                'cf_environment': self.env,
                'raw_response': {
                    'order_id': order.order_id,
                    'order_amount': str(dec_amount),
                    'order_currency': order_currency,
                    'order_status': 'ACTIVE',
                    'simulated': True,
                },
            }

        order_meta = {"return_url": return_url}
        if self.webhook_url.startswith("https://"):
            order_meta["notify_url"] = self.webhook_url

        payload = {
            "order_id": order.order_id,
            "order_amount": float(dec_amount),
            "order_currency": order_currency,
            "customer_details": {
                "customer_id": f"cust_{order.customer.id}",
                "customer_name": order.customer.full_name,
                "customer_email": order.customer.email,
                "customer_phone": order.customer.mobile_number,
            },
            "order_meta": order_meta,
            "order_note": f"Nextora POS Package ({order.order_id})",
        }

        url = f"{self.base_url}/orders"
        req_idem_key = idempotency_key or order.order_id
        try:
            response = requests.post(
                url,
                headers=self._get_headers(idempotency_key=req_idem_key),
                json=payload,
                timeout=15,
            )
        except requests.RequestException:
            logger.exception("CASHFREE_NETWORK_ERROR: Create order request failed for %s", order.order_id)
            raise RuntimeError("Payment gateway is temporarily unreachable. Please try again.")

        try:
            data = response.json()
        except ValueError:
            logger.error(
                "CASHFREE_INVALID_RESPONSE: Non-JSON response on create order for %s (HTTP %s)",
                order.order_id,
                response.status_code,
            )
            raise RuntimeError("Unable to create payment session with Cashfree. Please try again.")

        if response.status_code not in (200, 201) or not isinstance(data, dict):
            err_code = data.get('code') if isinstance(data, dict) else None
            logger.error(
                "CASHFREE_CREATE_ORDER_FAILED: order=%s status=%s code=%s",
                order.order_id,
                response.status_code,
                err_code,
            )
            raise RuntimeError("Unable to create payment session with Cashfree. Please try again.")

        session_id = str(data.get('payment_session_id') or '').strip()
        cf_order_id = str(data.get('cf_order_id') or '').strip()
        returned_order_id = str(data.get('order_id') or '').strip()
        returned_currency = str(data.get('order_currency') or '').strip().upper()
        returned_amount = _to_decimal(data.get('order_amount'))

        if not session_id or not cf_order_id:
            logger.error("CASHFREE_MISSING_FIELDS: order=%s missing session/cf_order_id", order.order_id)
            raise RuntimeError("Incomplete payment session response from Cashfree.")
        if returned_order_id and returned_order_id != order.order_id:
            logger.error(
                "CASHFREE_ORDER_ID_MISMATCH: expected=%s returned=%s",
                order.order_id,
                returned_order_id,
            )
            raise RuntimeError("Payment gateway order mismatch detected.")
        if returned_amount is not None and returned_amount != dec_amount:
            logger.error(
                "CASHFREE_AMOUNT_MISMATCH: order=%s expected=%s returned=%s",
                order.order_id,
                dec_amount,
                returned_amount,
            )
            raise RuntimeError("Payment gateway amount mismatch detected.")
        if returned_currency and returned_currency != order_currency:
            logger.error(
                "CASHFREE_CURRENCY_MISMATCH: order=%s expected=%s returned=%s",
                order.order_id,
                order_currency,
                returned_currency,
            )
            raise RuntimeError("Payment gateway currency mismatch detected.")

        logger.info(
            "CASHFREE_ORDER_CREATED: order=%s cf_order_id=%s amount=%s currency=%s env=%s",
            order.order_id,
            cf_order_id,
            dec_amount,
            order_currency,
            self.env,
        )
        return {
            'payment_session_id': session_id,
            'cf_order_id': cf_order_id,
            'is_simulation': False,
            'cf_environment': self.env,
            'raw_response': sanitize_gateway_payload(data),
        }

    def verify_order_status(
        self,
        order_id,
        expected_amount=None,
        expected_currency=None,
        expected_cf_order_id=None,
    ):
        """
        Authoritative server-side verification via GET /pg/orders/{order_id}.
        Uses exact Decimal comparisons for amount and verifies currency, order_id,
        and cf_order_id when provided. Never treats errors as successful payment.
        """
        if not self.is_configured:
            if self.can_simulate:
                sim_amount = _to_decimal(expected_amount)
                return {
                    'order_status': 'PAID',
                    'order_amount': str(sim_amount) if sim_amount is not None else '0.00',
                    'order_currency': (expected_currency or 'INR').strip().upper(),
                    'amount_matched': True,
                    'currency_matched': True,
                    'order_id_matched': True,
                    'cf_order_id_matched': True,
                    'cf_order_id': expected_cf_order_id or f"cf_sim_{order_id}",
                    'is_simulation': True,
                    'payment_method': 'UPI (Simulated)',
                    'raw_response': {'simulated': True, 'order_status': 'PAID'},
                }
            logger.error(
                "CASHFREE_CONFIG_MISSING: Cannot verify order %s in non-simulation mode (env=%s).",
                order_id,
                self.env,
            )
            return {
                'order_status': 'CONFIG_ERROR',
                'amount_matched': False,
                'currency_matched': False,
                'order_id_matched': False,
                'cf_order_id_matched': False,
                'is_simulation': False,
            }

        url = f"{self.base_url}/orders/{order_id}"
        try:
            response = requests.get(url, headers=self._get_headers(), timeout=15)
        except requests.RequestException:
            logger.exception("CASHFREE_VERIFY_NETWORK_ERROR: order=%s", order_id)
            return {
                'order_status': 'NETWORK_ERROR',
                'amount_matched': False,
                'currency_matched': False,
                'order_id_matched': False,
                'cf_order_id_matched': False,
                'is_simulation': False,
            }

        try:
            data = response.json()
        except ValueError:
            logger.error(
                "CASHFREE_VERIFY_INVALID_JSON: order=%s status=%s",
                order_id,
                response.status_code,
            )
            return {
                'order_status': 'API_ERROR',
                'amount_matched': False,
                'currency_matched': False,
                'order_id_matched': False,
                'cf_order_id_matched': False,
                'is_simulation': False,
            }

        if response.status_code != 200 or not isinstance(data, dict):
            err_code = data.get('code') if isinstance(data, dict) else None
            logger.error(
                "CASHFREE_VERIFY_FAILED: order=%s http_status=%s code=%s",
                order_id,
                response.status_code,
                err_code,
            )
            return {
                'order_status': 'API_ERROR' if response.status_code >= 500 or response.status_code == 429 else 'UNKNOWN',
                'amount_matched': False,
                'currency_matched': False,
                'order_id_matched': False,
                'cf_order_id_matched': False,
                'is_simulation': False,
                'raw_response': sanitize_gateway_payload(data) if isinstance(data, dict) else {},
            }

        order_status = str(data.get('order_status') or 'UNKNOWN').strip().upper()
        returned_order_id = str(data.get('order_id') or '').strip()
        returned_cf_order_id = str(data.get('cf_order_id') or '').strip()
        returned_currency = str(data.get('order_currency') or '').strip().upper()
        actual_amount = _to_decimal(data.get('order_amount'))

        order_id_matched = (not returned_order_id) or (returned_order_id == str(order_id))

        amount_matched = False
        if expected_amount is None:
            amount_matched = actual_amount is not None
        else:
            expected_dec = _to_decimal(expected_amount)
            amount_matched = (
                actual_amount is not None
                and expected_dec is not None
                and actual_amount == expected_dec
            )

        currency_matched = False
        if expected_currency is None:
            currency_matched = bool(returned_currency)
        else:
            exp_cur = str(expected_currency).strip().upper()
            currency_matched = bool(returned_currency) and returned_currency == exp_cur

        cf_order_id_matched = True
        if expected_cf_order_id and not str(expected_cf_order_id).startswith('cf_sim_'):
            cf_order_id_matched = bool(returned_cf_order_id) and returned_cf_order_id == str(expected_cf_order_id).strip()

        logger.info(
            "CASHFREE_VERIFY_RESULT: order=%s status=%s amount_ok=%s currency_ok=%s order_id_ok=%s cf_id_ok=%s",
            order_id,
            order_status,
            amount_matched,
            currency_matched,
            order_id_matched,
            cf_order_id_matched,
        )

        return {
            'order_status': order_status,
            'order_amount': str(actual_amount) if actual_amount is not None else '',
            'order_currency': returned_currency,
            'amount_matched': amount_matched,
            'currency_matched': currency_matched,
            'order_id_matched': order_id_matched,
            'cf_order_id_matched': cf_order_id_matched,
            'cf_order_id': returned_cf_order_id,
            'is_simulation': False,
            'raw_response': sanitize_gateway_payload(data),
        }

    def verify_webhook_signature(self, signature, timestamp, raw_body):
        """
        Verifies Cashfree HMAC-SHA256 webhook signature on the exact RAW request body.
        Calculates Base64(HMAC-SHA256(timestamp + raw_body, secret_key)) and compares
        with constant-time hmac.compare_digest. Fails closed if any input is missing.
        """
        if not self.secret_key or not signature or not timestamp or not raw_body:
            return False

        sig = str(signature).strip()
        ts = str(timestamp).strip()
        if not sig or not ts or not ts.isdigit():
            return False

        try:
            if isinstance(raw_body, bytes):
                raw_bytes = raw_body
            elif isinstance(raw_body, bytearray):
                raw_bytes = bytes(raw_body)
            else:
                raw_bytes = str(raw_body).encode('utf-8')

            data_to_sign = ts.encode('utf-8') + raw_bytes
            computed_hmac = hmac.new(
                self.secret_key.encode('utf-8'),
                data_to_sign,
                hashlib.sha256,
            ).digest()
            expected_signature = base64.b64encode(computed_hmac).decode('utf-8')
            return hmac.compare_digest(expected_signature, sig)
        except Exception:
            logger.exception("CASHFREE_SIGNATURE_CHECK_ERROR")
            return False
