import base64
import hashlib
import hmac
import json
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache
from django.core.management import call_command
from django.db import IntegrityError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.licensing.models import License
from apps.licensing.services.licensing_service import ensure_license_for_paid_order
from apps.orders.models import Customer, Order, OrderStatusHistory
from apps.payments.models import Payment, WebhookEvent
from apps.payments.services.cashfree_service import CashfreeService, sanitize_gateway_payload
from apps.payments.services.fulfillment import mark_order_paid, record_non_paid_attempt
from apps.products.models import Product, ProductPackage


def _sign_webhook(secret: str, timestamp: str, raw_body: str) -> str:
    digest = hmac.new(
        secret.encode('utf-8'),
        f"{timestamp}{raw_body}".encode('utf-8'),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode('utf-8')


def _mock_http_response(status_code=200, json_data=None, raise_json=False):
    resp = MagicMock()
    resp.status_code = status_code
    if raise_json:
        resp.json.side_effect = ValueError("No JSON object could be decoded")
    else:
        resp.json.return_value = json_data if json_data is not None else {}
    return resp


@override_settings(
    DEBUG=False,
    CASHFREE_ENV='production',
    CASHFREE_APP_ID='PROD_test_app_id',
    CASHFREE_SECRET_KEY='PROD_test_secret_key_for_unit_tests',
    CASHFREE_API_VERSION='2026-01-01',
    CASHFREE_WEBHOOK_URL='https://products.nextoracreations.co.in/api/v1/payments/webhook/',
    CASHFREE_RETURN_URL_BASE='https://products.nextoracreations.co.in',
)
class CashfreeProductionHardeningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.secret = 'PROD_test_secret_key_for_unit_tests'
        self.product = Product.objects.create(name='Nextora POS', slug='nextora-pos-cf', is_active=True)
        self.package = ProductPackage.objects.create(
            product=self.product,
            name='Complete Nextora POS Package',
            slug='annual-package-cf',
            original_price=Decimal('8000.00'),
            promotional_price=Decimal('5499.00'),
            currency='INR',
            included_machine_title='58mm Thermal Printer',
            is_active=True,
        )
        self.customer = Customer.objects.create(
            full_name='Anita Sharma',
            mobile_number='9876543210',
            email='anita@example.com',
        )

    def _valid_order_payload(self, **overrides):
        data = {
            'full_name': 'Anita Sharma',
            'mobile_number': '9876543210',
            'email': 'anita@example.com',
            'house_flat_no': 'Shop 5',
            'street_area': 'Station Road',
            'city': 'Hyderabad',
            'district': 'Hyderabad',
            'state': 'Telangana',
            'pincode': '500001',
        }
        data.update(overrides)
        return data

    def _create_order(self, order_id='NX-20261226-HARD01', status='PENDING_PAYMENT', cf_order_id='CF_ORD_1001'):
        order = Order.objects.create(
            order_id=order_id,
            customer=self.customer,
            package=self.package,
            package_name=self.package.name,
            included_machine_title=self.package.included_machine_title,
            base_amount=self.package.base_amount,
            tax_amount=self.package.tax_amount,
            delivery_fee=Decimal('0.00'),
            total_amount=Decimal('5499.00'),
            currency='INR',
            status=status,
            paid_at=timezone.now() if status in ('PAID', 'SHIPPED', 'DELIVERED') else None,
            house_flat_no='Shop 5',
            street_area='Station Road',
            city='Hyderabad',
            district='Hyderabad',
            state='Telangana',
            pincode='500001',
        )
        Payment.objects.create(
            order=order,
            cashfree_order_id=cf_order_id,
            cashfree_payment_session_id='session_test_123',
            payment_status='SUCCESS' if status in ('PAID', 'SHIPPED', 'DELIVERED') else 'INITIATED',
            amount=order.total_amount,
            currency=order.currency,
        )
        return order

    def _post_webhook(self, payload_dict, *, sig=None, timestamp='1798263900000', idem_key='idem-test-1', raw_override=None):
        raw_body = raw_override if raw_override is not None else json.dumps(payload_dict, separators=(',', ':'))
        headers = {'content_type': 'application/json'}
        if timestamp is not None:
            headers['HTTP_X_WEBHOOK_TIMESTAMP'] = timestamp
        if sig is None:
            sig = _sign_webhook(self.secret, timestamp or '', raw_body)
        if sig != '__OMIT__':
            headers['HTTP_X_WEBHOOK_SIGNATURE'] = sig
        if idem_key is not None:
            headers['HTTP_X_IDEMPOTENCY_KEY'] = idem_key
        return self.client.post(reverse('api_cashfree_webhook'), data=raw_body, **headers)

    # ------------------------------------------------------------------
    # Configuration Validation Tests
    # ------------------------------------------------------------------
    @override_settings(DEBUG=False, CASHFREE_ENV='production', CASHFREE_APP_ID='', CASHFREE_SECRET_KEY='')
    def test_missing_prod_credentials_fail_closed(self):
        svc = CashfreeService()
        self.assertFalse(svc.is_configured)
        self.assertFalse(svc.can_simulate)
        self.assertTrue(svc.validate_config())
        resp = self.client.post(
            reverse('api_order_create'),
            self._valid_order_payload(),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(Order.objects.count(), 0)

    @override_settings(CASHFREE_ENV='prod_typo')
    def test_invalid_cashfree_env_rejected(self):
        with self.assertRaises(ValueError):
            CashfreeService()

    @override_settings(CASHFREE_ENV='production', CASHFREE_APP_ID='TEST_abc', CASHFREE_SECRET_KEY='TEST_xyz')
    def test_env_key_prefix_mismatch_flagged(self):
        svc = CashfreeService()
        self.assertEqual(svc.base_url, 'https://api.cashfree.com/pg')
        issues = svc.validate_config()
        self.assertTrue(any('CASHFREE_ENV_KEY_MISMATCH' in i for i in issues))

    def test_sanitize_payload_redacts_sensitive_fields(self):
        sample = {
            'order': {'order_id': 'NX-1', 'order_amount': 5499.00, 'order_currency': 'INR'},
            'customer_details': {
                'customer_name': 'Secret Person',
                'customer_email': 'secret@example.com',
                'customer_phone': '9876543210',
            },
            'payment': {'cf_payment_id': '999', 'payment_group': 'upi', 'upi_id': 'alice@ybl'},
            'payment_session_id': 'session_secret_abc',
        }
        cleaned = sanitize_gateway_payload(sample)
        self.assertEqual(cleaned['order']['order_id'], 'NX-1')
        self.assertEqual(cleaned['customer_details']['customer_email'], '[REDACTED]')
        self.assertEqual(cleaned['customer_details']['customer_phone'], '[REDACTED]')
        self.assertEqual(cleaned['payment']['upi_id'], '[REDACTED]')
        self.assertEqual(cleaned['payment_session_id'], '[REDACTED]')

    # ------------------------------------------------------------------
    # Order Creation Tests
    # ------------------------------------------------------------------
    @patch('apps.payments.services.cashfree_service.requests.post')
    def test_order_create_ignores_tampered_frontend_amount_and_deduplicates(self, mock_post):
        def fake_cf_post(url, headers=None, json=None, timeout=None):
            return _mock_http_response(200, {
                'order_id': json['order_id'],
                'cf_order_id': 'CF_LIVE_999',
                'order_amount': 5499.00,
                'order_currency': 'INR',
                'order_status': 'ACTIVE',
                'payment_session_id': 'session_live_abc',
            })

        mock_post.side_effect = fake_cf_post
        payload = self._valid_order_payload(total_amount=1.00, amount=1.00, currency='USD')
        r1 = self.client.post(
            reverse('api_order_create'),
            payload,
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY='client-idem-001',
        )
        self.assertEqual(r1.status_code, 201)
        d1 = r1.json()
        self.assertEqual(Decimal(str(d1['total_amount'])), Decimal('5499.00'))
        self.assertEqual(d1['currency'], 'INR')
        self.assertNotIn(self.secret, json.dumps(d1))

        order = Order.objects.get(order_id=d1['order_id'])
        self.assertEqual(order.status, 'PENDING_PAYMENT')
        self.assertEqual(order.payment.payment_status, 'INITIATED')
        self.assertEqual(order.payment.cashfree_order_id, 'CF_LIVE_999')

        # Repeated request with same Idempotency-Key returns same order without calling Cashfree again
        r2 = self.client.post(
            reverse('api_order_create'),
            payload,
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY='client-idem-001',
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()['order_id'], d1['order_id'])
        self.assertTrue(r2.json().get('idempotent_replay'))
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(mock_post.call_count, 1)

    def test_order_create_rejects_inactive_package(self):
        self.package.is_active = False
        self.package.save(update_fields=['is_active'])
        resp = self.client.post(
            reverse('api_order_create'),
            self._valid_order_payload(),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)

    @patch('apps.payments.services.cashfree_service.requests.post')
    def test_order_create_handles_cashfree_api_failure_safely(self, mock_post):
        mock_post.return_value = _mock_http_response(500, {'code': 'internal_error', 'message': self.secret})
        resp = self.client.post(
            reverse('api_order_create'),
            self._valid_order_payload(),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 502)
        self.assertNotIn(self.secret, resp.content.decode('utf-8'))
        order = Order.objects.first()
        self.assertEqual(order.status, 'PENDING_PAYMENT')
        self.assertEqual(order.payment.payment_status, 'FAILED')

    # ------------------------------------------------------------------
    # Payment Verification Tests
    # ------------------------------------------------------------------
    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_verify_order_strict_decimal_amount_mismatch(self, mock_get):
        order = self._create_order()
        mock_get.return_value = _mock_http_response(200, {
            'order_id': order.order_id,
            'cf_order_id': 'CF_ORD_1001',
            'order_status': 'PAID',
            'order_amount': 5498.99,
            'order_currency': 'INR',
        })
        resp = self.client.post(reverse('api_order_verify', kwargs={'order_id': order.order_id}))
        self.assertEqual(resp.status_code, 409)
        self.assertFalse(resp.json()['success'])
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING_PAYMENT')
        self.assertFalse(License.objects.filter(order=order).exists())

    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_verify_order_currency_mismatch_rejected(self, mock_get):
        order = self._create_order()
        mock_get.return_value = _mock_http_response(200, {
            'order_id': order.order_id,
            'cf_order_id': 'CF_ORD_1001',
            'order_status': 'PAID',
            'order_amount': 5499.00,
            'order_currency': 'USD',
        })
        resp = self.client.post(reverse('api_order_verify', kwargs={'order_id': order.order_id}))
        self.assertEqual(resp.status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING_PAYMENT')

    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_verify_order_cf_order_id_mismatch_rejected(self, mock_get):
        order = self._create_order(cf_order_id='CF_ORD_EXPECTED')
        mock_get.return_value = _mock_http_response(200, {
            'order_id': order.order_id,
            'cf_order_id': 'CF_ORD_DIFFERENT',
            'order_status': 'PAID',
            'order_amount': 5499.00,
            'order_currency': 'INR',
        })
        resp = self.client.post(reverse('api_order_verify', kwargs={'order_id': order.order_id}))
        self.assertEqual(resp.status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING_PAYMENT')

    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_verify_order_pending_and_expired_remain_unpaid(self, mock_get):
        order = self._create_order()
        for cf_status in ('ACTIVE', 'EXPIRED', 'TERMINATED', 'UNKNOWN'):
            mock_get.return_value = _mock_http_response(200, {
                'order_id': order.order_id,
                'cf_order_id': 'CF_ORD_1001',
                'order_status': cf_status,
                'order_amount': 5499.00,
                'order_currency': 'INR',
            })
            resp = self.client.post(reverse('api_order_verify', kwargs={'order_id': order.order_id}))
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(resp.json()['success'])
            order.refresh_from_db()
            self.assertEqual(order.status, 'PENDING_PAYMENT')

    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_verify_order_network_error_returns_503_unverified(self, mock_get):
        order = self._create_order()
        mock_get.side_effect = requests.ConnectionError('timeout')
        resp = self.client.post(reverse('api_order_verify', kwargs={'order_id': order.order_id}))
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(resp.json()['success'])
        self.assertEqual(resp.json()['cf_status'], 'NETWORK_ERROR')
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING_PAYMENT')

    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_verify_order_success_issues_licence_and_hides_pii(self, mock_get):
        order = self._create_order()
        mock_get.return_value = _mock_http_response(200, {
            'order_id': order.order_id,
            'cf_order_id': 'CF_ORD_1001',
            'order_status': 'PAID',
            'order_amount': 5499.00,
            'order_currency': 'INR',
        })
        resp = self.client.post(reverse('api_order_verify', kwargs={'order_id': order.order_id}))
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body['success'])
        self.assertEqual(body['status'], 'PAID')
        self.assertTrue(body['licence_ready'])
        # Ensure PII is not exposed on unauthenticated verify endpoint
        self.assertNotIn('9876543210', json.dumps(body))
        self.assertNotIn('anita@example.com', json.dumps(body))
        self.assertNotIn('Station Road', json.dumps(body))
        self.assertEqual(License.objects.filter(order=order).count(), 1)

    # ------------------------------------------------------------------
    # Webhook Signature, Payload & Event Handling Tests
    # ------------------------------------------------------------------
    def test_webhook_rejects_missing_and_invalid_signatures_and_bad_json(self):
        payload = {'type': 'PAYMENT_SUCCESS_WEBHOOK', 'data': {}}
        # Missing signature
        r1 = self._post_webhook(payload, sig='__OMIT__')
        self.assertEqual(r1.status_code, 400)
        # Missing timestamp
        r2 = self._post_webhook(payload, timestamp=None)
        self.assertEqual(r2.status_code, 400)
        # Invalid signature
        r3 = self._post_webhook(payload, sig='bad_signature_value==')
        self.assertEqual(r3.status_code, 400)
        # Invalid JSON with valid signature
        r4 = self._post_webhook({}, raw_override='{not-valid-json')
        self.assertEqual(r4.status_code, 400)
        self.assertEqual(WebhookEvent.objects.count(), 0)

    def test_webhook_unknown_order_not_marked_processed(self):
        payload = {
            'type': 'PAYMENT_SUCCESS_WEBHOOK',
            'event_time': '2026-12-26T10:00:00+05:30',
            'data': {
                'order': {'order_id': 'NX-UNKNOWN-999', 'order_amount': 5499.00, 'order_currency': 'INR'},
                'payment': {'cf_payment_id': '111', 'payment_status': 'SUCCESS', 'payment_group': 'upi'},
            },
        }
        resp = self._post_webhook(payload, idem_key='unknown-ord-1')
        self.assertEqual(resp.status_code, 404)
        evt = WebhookEvent.objects.get(event_id='unknown-ord-1')
        self.assertFalse(evt.is_processed)
        self.assertEqual(evt.status, 'UNKNOWN_ORDER')

    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_webhook_temporary_verify_failure_retries_and_succeeds(self, mock_get):
        order = self._create_order()
        payload = {
            'type': 'PAYMENT_SUCCESS_WEBHOOK',
            'event_time': '2026-12-26T10:00:00+05:30',
            'data': {
                'order': {'order_id': order.order_id, 'order_amount': 5499.00, 'order_currency': 'INR'},
                'payment': {'cf_payment_id': '222', 'payment_status': 'SUCCESS', 'payment_group': 'upi'},
            },
        }
        # First delivery: Cashfree API unreachable -> 503 FAILED_RETRYABLE
        mock_get.side_effect = requests.ConnectionError('network blip')
        r1 = self._post_webhook(payload, idem_key='retry-evt-1')
        self.assertEqual(r1.status_code, 503)
        evt = WebhookEvent.objects.get(event_id='retry-evt-1')
        self.assertFalse(evt.is_processed)
        self.assertEqual(evt.status, 'FAILED_RETRYABLE')
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING_PAYMENT')

        # Second delivery (Cashfree retry): Cashfree confirms PAID -> 200 PROCESSED
        mock_get.side_effect = None
        mock_get.return_value = _mock_http_response(200, {
            'order_id': order.order_id,
            'cf_order_id': 'CF_ORD_1001',
            'order_status': 'PAID',
            'order_amount': 5499.00,
            'order_currency': 'INR',
        })
        r2 = self._post_webhook(payload, idem_key='retry-evt-1')
        self.assertEqual(r2.status_code, 200)
        evt.refresh_from_db()
        self.assertTrue(evt.is_processed)
        self.assertEqual(evt.status, 'PROCESSED')
        self.assertEqual(evt.attempt_count, 2)
        order.refresh_from_db()
        self.assertEqual(order.status, 'PAID')
        self.assertEqual(License.objects.filter(order=order).count(), 1)

    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_webhook_amount_and_currency_mismatch_do_not_fulfill(self, mock_get):
        order = self._create_order()
        payload = {
            'type': 'PAYMENT_SUCCESS_WEBHOOK',
            'event_time': '2026-12-26T10:00:00+05:30',
            'data': {
                'order': {'order_id': order.order_id, 'order_amount': 100.00, 'order_currency': 'INR'},
                'payment': {'cf_payment_id': '333', 'payment_status': 'SUCCESS', 'payment_group': 'upi'},
            },
        }
        mock_get.return_value = _mock_http_response(200, {
            'order_id': order.order_id,
            'cf_order_id': 'CF_ORD_1001',
            'order_status': 'PAID',
            'order_amount': 100.00,
            'order_currency': 'INR',
        })
        resp = self._post_webhook(payload, idem_key='mismatch-evt-1')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'verification_mismatch')
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING_PAYMENT')
        self.assertFalse(License.objects.filter(order=order).exists())

    def test_webhook_failed_and_dropped_never_activate_licence_and_late_success_works(self):
        order = self._create_order()
        failed_payload = {
            'type': 'PAYMENT_FAILED_WEBHOOK',
            'event_time': '2026-12-26T10:01:00+05:30',
            'data': {
                'order': {'order_id': order.order_id},
                'payment': {'cf_payment_id': 'attempt_1', 'payment_status': 'FAILED', 'payment_group': 'upi'},
                'error_details': {'error_code': 'bank_declined'},
            },
        }
        r_fail = self._post_webhook(failed_payload, idem_key='fail-evt-1')
        self.assertEqual(r_fail.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING_PAYMENT')
        self.assertEqual(order.payment.payment_status, 'FAILED')
        self.assertFalse(License.objects.filter(order=order).exists())

        dropped_payload = {
            'type': 'PAYMENT_USER_DROPPED_WEBHOOK',
            'event_time': '2026-12-26T10:02:00+05:30',
            'data': {
                'order': {'order_id': order.order_id},
                'payment': {'cf_payment_id': 'attempt_2', 'payment_status': 'USER_DROPPED', 'payment_group': 'upi'},
            },
        }
        r_drop = self._post_webhook(dropped_payload, idem_key='drop-evt-1')
        self.assertEqual(r_drop.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.payment.payment_status, 'USER_DROPPED')
        self.assertFalse(License.objects.filter(order=order).exists())

        # Late success transitions cleanly to PAID and issues licence
        success_payload = {
            'type': 'PAYMENT_SUCCESS_WEBHOOK',
            'event_time': '2026-12-26T10:05:00+05:30',
            'data': {
                'order': {'order_id': order.order_id},
                'payment': {'cf_payment_id': 'attempt_3', 'payment_status': 'SUCCESS', 'payment_group': 'upi'},
            },
        }
        with patch('apps.payments.services.cashfree_service.requests.get') as mock_get:
            mock_get.return_value = _mock_http_response(200, {
                'order_id': order.order_id,
                'cf_order_id': 'CF_ORD_1001',
                'order_status': 'PAID',
                'order_amount': 5499.00,
                'order_currency': 'INR',
            })
            r_ok = self._post_webhook(success_payload, idem_key='late-success-1')
            self.assertEqual(r_ok.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, 'PAID')
        self.assertEqual(order.payment.payment_status, 'SUCCESS')
        self.assertEqual(order.payment.cashfree_payment_id, 'attempt_3')
        self.assertEqual(License.objects.filter(order=order).count(), 1)

    def test_failed_webhook_cannot_downgrade_paid_or_shipped_order(self):
        order = self._create_order(status='SHIPPED')
        failed_payload = {
            'type': 'PAYMENT_FAILED_WEBHOOK',
            'event_time': '2026-12-26T11:00:00+05:30',
            'data': {
                'order': {'order_id': order.order_id},
                'payment': {'cf_payment_id': 'stale_attempt', 'payment_status': 'FAILED', 'payment_group': 'upi'},
                'error_details': {'error_code': 'bank_declined'},
            },
        }
        resp = self._post_webhook(failed_payload, idem_key='stale-fail-shipped')
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, 'SHIPPED')
        self.assertEqual(order.payment.payment_status, 'SUCCESS')

    def test_concurrent_duplicate_webhook_handled_safely(self):
        order = self._create_order()
        WebhookEvent.objects.create(
            event_id='race-key-001',
            event_type='PAYMENT_SUCCESS_WEBHOOK',
            status='PROCESSED',
            is_processed=True,
            processed_at=timezone.now(),
        )
        payload = {
            'type': 'PAYMENT_SUCCESS_WEBHOOK',
            'event_time': '2026-12-26T10:00:00+05:30',
            'data': {
                'order': {'order_id': order.order_id},
                'payment': {'cf_payment_id': 'race_pay', 'payment_status': 'SUCCESS', 'payment_group': 'upi'},
            },
        }
        # Simulate IntegrityError from concurrent insert winning the race
        with patch('apps.payments.views.WebhookEvent.objects.get_or_create', side_effect=IntegrityError('duplicate key')):
            resp = self._post_webhook(payload, idem_key='race-key-001')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'already_processed')

    def test_oversized_idempotency_key_hashed_safely(self):
        order = self._create_order()
        long_key = 'k' * 300
        payload = {
            'type': 'PAYMENT_USER_DROPPED_WEBHOOK',
            'event_time': '2026-12-26T10:00:00+05:30',
            'data': {
                'order': {'order_id': order.order_id},
                'payment': {'cf_payment_id': 'long_k', 'payment_status': 'USER_DROPPED'},
            },
        }
        resp = self._post_webhook(payload, idem_key=long_key)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(WebhookEvent.objects.count(), 1)
        self.assertLessEqual(len(WebhookEvent.objects.first().event_id), 150)

    # ------------------------------------------------------------------
    # Licence Issuance Failure & Recovery Tests
    # ------------------------------------------------------------------
    @patch('apps.licensing.services.licensing_service.ensure_license_for_paid_order', side_effect=RuntimeError('temp db error'))
    @patch('apps.payments.services.cashfree_service.requests.get')
    def test_licence_failure_does_not_lose_payment_record(self, mock_get, mock_ensure):
        order = self._create_order()
        mock_get.return_value = _mock_http_response(200, {
            'order_id': order.order_id,
            'cf_order_id': 'CF_ORD_1001',
            'order_status': 'PAID',
            'order_amount': 5499.00,
            'order_currency': 'INR',
        })
        resp = self.client.post(reverse('api_order_verify', kwargs={'order_id': order.order_id}))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])
        order.refresh_from_db()
        self.assertEqual(order.status, 'PAID')
        self.assertFalse(License.objects.filter(order=order).exists())

    def test_reconcile_paid_licenses_command_recovers_missing_licence(self):
        paid_order = self._create_order(order_id='NX-20261226-RECON1', status='PAID')
        shipped_order = self._create_order(order_id='NX-20261226-RECON2', status='SHIPPED')
        self.assertEqual(License.objects.count(), 0)

        out = StringIO()
        call_command('reconcile_paid_licenses', stdout=out)
        self.assertEqual(License.objects.filter(order=paid_order).count(), 1)
        self.assertEqual(License.objects.filter(order=shipped_order).count(), 1)

        # Running again is idempotent
        out2 = StringIO()
        call_command('reconcile_paid_licenses', stdout=out2)
        self.assertEqual(License.objects.count(), 2)
        self.assertIn('already have a licence', out2.getvalue())

    def test_mark_order_paid_prevents_duplicate_history_and_downgrade(self):
        order = self._create_order()
        verify = {
            'order_status': 'PAID',
            'order_amount': '5499.00',
            'order_currency': 'INR',
            'amount_matched': True,
            'currency_matched': True,
            'order_id_matched': True,
            'cf_order_id_matched': True,
            'cf_order_id': 'CF_ORD_1001',
        }
        _, newly1 = mark_order_paid(order, verify, payment_method='upi', signature_verified=True)
        _, newly2 = mark_order_paid(order, verify, payment_method='upi', signature_verified=True)
        self.assertTrue(newly1)
        self.assertFalse(newly2)
        self.assertEqual(OrderStatusHistory.objects.filter(order=order, new_status='PAID').count(), 1)
        self.assertFalse(record_non_paid_attempt(order, 'FAILED', error_code='LATE_FAIL'))
        order.refresh_from_db()
        self.assertEqual(order.status, 'PAID')
        self.assertEqual(order.payment.payment_status, 'SUCCESS')
        l1 = ensure_license_for_paid_order(order)
        l2 = ensure_license_for_paid_order(order)
        self.assertEqual(l1.id, l2.id)

    def test_order_verify_pending_webhook_does_not_overwrite_paid(self):
        order = self._create_order(status='PAID')
        pending_payload = {
            'type': 'PAYMENT_SUCCESS_WEBHOOK',
            'event_time': '2026-12-26T10:00:00+05:30',
            'data': {
                'order': {'order_id': order.order_id},
                'payment': {'cf_payment_id': 'late_pending', 'payment_status': 'PENDING', 'payment_group': 'upi'},
            },
        }
        resp = self._post_webhook(pending_payload, idem_key='pending-after-paid')
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, 'PAID')
        self.assertEqual(order.payment.payment_status, 'SUCCESS')
