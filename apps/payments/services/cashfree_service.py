import base64
import hashlib
import hmac
import logging
import uuid
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


class CashfreeService:
    def __init__(self):
        self.app_id = getattr(settings, 'CASHFREE_APP_ID', '').strip()
        self.secret_key = getattr(settings, 'CASHFREE_SECRET_KEY', '').strip()
        self.env = getattr(settings, 'CASHFREE_ENV', 'sandbox').strip().lower()
        self.api_version = getattr(settings, 'CASHFREE_API_VERSION', '2026-01-01').strip()
        self.webhook_url = getattr(settings, 'CASHFREE_WEBHOOK_URL', '').strip()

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

    def _get_headers(self):
        return {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'Connection': 'keep-alive',
            'x-client-id': self.app_id,
            'x-client-secret': self.secret_key,
            'x-api-version': self.api_version,
            'x-request-id': str(uuid.uuid4()),
        }

    def get_eligible_payment_methods(self, amount=5499):
        """Fetches activated payment methods from Cashfree for the given amount."""
        if not self.is_configured:
            return []
        url = f"{self.base_url}/eligibility/payment_methods"
        payload = {"queries": {"amount": round(float(amount), 2)}}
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
        except requests.RequestException:
            logger.exception("Cashfree eligibility API network error")
            return []

    def create_order_session(self, order, return_url):
        """
        Creates a Cashfree PG order session server-side using authoritative order.total_amount.
        Returns dict: { payment_session_id, cf_order_id, is_simulation, cf_environment, raw_response }.
        """
        if not self.is_configured:
            if not self.can_simulate:
                raise RuntimeError(
                    "Cashfree credentials are missing. Add CASHFREE_APP_ID and CASHFREE_SECRET_KEY to your environment."
                )
            logger.warning("Cashfree credentials not configured (DEBUG/sandbox). Using simulation session for %s", order.order_id)
            simulated_session_id = f"sim_session_{order.order_id}_{int(timezone.now().timestamp())}"
            return {
                'payment_session_id': simulated_session_id,
                'cf_order_id': f"cf_sim_{order.order_id}",
                'is_simulation': True,
                'cf_environment': self.env,
            }

        order_meta = {"return_url": return_url}
        if self.webhook_url.startswith("https://"):
            order_meta["notify_url"] = self.webhook_url

        payload = {
            "order_id": order.order_id,
            "order_amount": round(float(order.total_amount), 2),
            "order_currency": order.currency or "INR",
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
        try:
            response = requests.post(url, headers=self._get_headers(), json=payload, timeout=15)
            data = response.json()
            if response.status_code in (200, 201) and data.get('payment_session_id'):
                return {
                    'payment_session_id': data['payment_session_id'],
                    'cf_order_id': str(data.get('cf_order_id', order.order_id)),
                    'is_simulation': False,
                    'cf_environment': self.env,
                    'raw_response': data,
                }
            logger.error(
                "Cashfree create order failed for %s: HTTP %s, code=%s",
                order.order_id,
                response.status_code,
                data.get('code'),
            )
            raise RuntimeError("Unable to create payment session with Cashfree. Please try again.")
        except requests.RequestException:
            logger.exception("Cashfree create order network error for %s", order.order_id)
            raise RuntimeError("Payment gateway is temporarily unreachable. Please try again.")

    def verify_order_status(self, order_id, expected_amount=None):
        """
        Authoritative server-side verification via GET /pg/orders/{order_id}.
        Also checks order_amount against expected_amount when provided.
        """
        if not self.is_configured:
            if self.can_simulate:
                return {
                    'order_status': 'PAID',
                    'order_amount': float(expected_amount) if expected_amount is not None else 0.0,
                    'amount_matched': True,
                    'is_simulation': True,
                    'payment_method': 'UPI (Simulated)',
                }
            logger.error("Cannot verify order %s: Cashfree credentials missing in non-simulation mode.", order_id)
            return {'order_status': 'UNKNOWN', 'amount_matched': False, 'is_simulation': False}

        url = f"{self.base_url}/orders/{order_id}"
        try:
            response = requests.get(url, headers=self._get_headers(), timeout=15)
            data = response.json()
            if response.status_code == 200:
                order_status = data.get('order_status', 'UNKNOWN')
                raw_amount = data.get('order_amount', 0)
                amount_matched = True
                if expected_amount is not None:
                    try:
                        amount_matched = abs(Decimal(str(raw_amount)) - Decimal(str(expected_amount))) <= Decimal('0.01')
                    except (InvalidOperation, ValueError):
                        amount_matched = False

                return {
                    'order_status': order_status,
                    'order_amount': float(raw_amount),
                    'order_currency': data.get('order_currency', 'INR'),
                    'amount_matched': amount_matched,
                    'cf_order_id': str(data.get('cf_order_id', '')),
                    'is_simulation': False,
                    'raw_response': data,
                }
            logger.error(
                "Cashfree verify order failed for %s: HTTP %s, code=%s",
                order_id,
                response.status_code,
                data.get('code'),
            )
            return {'order_status': 'UNKNOWN', 'amount_matched': False, 'raw_response': data}
        except requests.RequestException:
            logger.exception("Cashfree verify API network error for %s", order_id)
            return {'order_status': 'NETWORK_ERROR', 'amount_matched': False}

    def verify_webhook_signature(self, signature, timestamp, raw_body):
        """
        Verifies Cashfree HMAC-SHA256 webhook signature on the RAW request body.
        Fails closed if secret_key, signature, or timestamp is missing.
        """
        if not self.secret_key or not signature or not timestamp:
            return False

        try:
            if isinstance(raw_body, bytes):
                body_str = raw_body.decode('utf-8')
            else:
                body_str = str(raw_body)

            data_to_sign = f"{timestamp}{body_str}".encode('utf-8')
            computed_hmac = hmac.new(
                self.secret_key.encode('utf-8'),
                data_to_sign,
                hashlib.sha256,
            ).digest()
            expected_signature = base64.b64encode(computed_hmac).decode('utf-8')
            return hmac.compare_digest(expected_signature, signature)
        except Exception:
            logger.exception("Error validating Cashfree webhook signature")
            return False
