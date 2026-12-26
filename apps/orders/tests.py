import base64
import hashlib
import hmac
import json
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.orders.models import Order
from apps.payments.models import WebhookEvent
from apps.products.models import Product, ProductPackage


@override_settings(DEBUG=True, CASHFREE_ENV='sandbox', CASHFREE_APP_ID='', CASHFREE_SECRET_KEY='')
class NextoraPOSFlowTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.product = Product.objects.create(name="Nextora POS", slug="nextora-pos")
        self.package = ProductPackage.objects.create(
            product=self.product,
            name="Complete Nextora POS Package",
            slug="annual-package",
            original_price=5999.00,
            promotional_price=5499.00,
            included_machine_title="58mm Thermal Printer",
            is_active=True,
        )

    def _valid_order_payload(self):
        return {
            "full_name": "Ramesh Gupta",
            "mobile_number": "9876543210",
            "email": "ramesh@guptacafe.in",
            "house_flat_no": "Shop No 14, Ground Floor",
            "street_area": "MG Road",
            "city": "Bengaluru",
            "district": "Bengaluru Urban",
            "state": "Karnataka",
            "pincode": "560001",
            "delivery_instructions": "Deliver before 6 PM",
            "utm_source": "meta_ads",
            "utm_campaign": "pos_promo",
        }

    def test_pricing_api(self):
        resp = self.client.get(reverse('api_pricing'))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(float(data['promotional_price']), 5499.00)
        self.assertEqual(data['currency'], 'INR')

    def test_order_creation_validation(self):
        payload = self._valid_order_payload()
        payload['mobile_number'] = '12345'
        resp = self.client.post(reverse('api_order_create'), payload, content_type='application/json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('mobile_number', resp.json()['errors'])

    def test_end_to_end_checkout_and_payment_verification(self):
        resp = self.client.post(
            reverse('api_order_create'),
            self._valid_order_payload(),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data['success'])
        order_id = data['order_id']
        self.assertEqual(float(data['total_amount']), 5499.00)
        self.assertIn('payment_session_id', data)

        order = Order.objects.get(order_id=order_id)
        self.assertEqual(order.status, 'PENDING_PAYMENT')

        verify_resp = self.client.post(reverse('api_order_verify', kwargs={'order_id': order_id}))
        self.assertEqual(verify_resp.status_code, 200)
        self.assertTrue(verify_resp.json()['success'])
        self.assertEqual(verify_resp.json()['status'], 'PAID')

        order.refresh_from_db()
        self.assertEqual(order.status, 'PAID')
        self.assertIsNotNone(order.paid_at)

        track_resp = self.client.post(
            reverse('api_order_track'),
            {'order_id': order_id, 'mobile_number': '9876543210'},
            content_type='application/json',
        )
        self.assertEqual(track_resp.status_code, 200)
        self.assertEqual(track_resp.json()['status'], 'PAID')

    def test_webhook_fails_closed_without_secret(self):
        resp = self.client.post(
            reverse('api_cashfree_webhook'),
            data='{}',
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)

    @override_settings(DEBUG=False, CASHFREE_ENV='production', CASHFREE_APP_ID='123', CASHFREE_SECRET_KEY='secret_test')
    def test_simulate_endpoint_blocked_in_production(self):
        resp = self.client.post(
            reverse('api_simulate_payment'),
            {'order_id': 'NX-FAKE', 'action': 'success'},
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)

    @override_settings(DEBUG=False, CASHFREE_ENV='production', CASHFREE_APP_ID='123', CASHFREE_SECRET_KEY='wh_secret_123')
    def test_webhook_signature_and_idempotency(self):
        # Create a pending order directly
        order = Order.objects.create(
            order_id='NX-20261225-TEST01',
            customer=self._create_customer(),
            package=self.package,
            package_name=self.package.name,
            included_machine_title=self.package.included_machine_title,
            base_amount=4660.17,
            tax_amount=838.83,
            delivery_fee=0,
            total_amount=5499.00,
            currency='INR',
            status='PENDING_PAYMENT',
            house_flat_no='12',
            street_area='Main Rd',
            city='Hyderabad',
            district='Hyderabad',
            state='Telangana',
            pincode='500001',
        )
        raw_body = json.dumps({
            "type": "PAYMENT_SUCCESS_WEBHOOK",
            "event_time": "2026-12-25T15:00:00+05:30",
            "data": {
                "order": {"order_id": order.order_id, "order_amount": 5499.00},
                "payment": {"cf_payment_id": "999001", "payment_status": "SUCCESS", "payment_group": "upi"},
            },
        })
        timestamp = "1798192000000"
        sig = base64.b64encode(
            hmac.new(b'wh_secret_123', f"{timestamp}{raw_body}".encode('utf-8'), hashlib.sha256).digest()
        ).decode('utf-8')

        with patch('apps.payments.services.cashfree_service.CashfreeService.verify_order_status') as mock_verify:
            mock_verify.return_value = {
                'order_status': 'PAID',
                'order_amount': '5499.00',
                'order_currency': 'INR',
                'amount_matched': True,
                'currency_matched': True,
                'order_id_matched': True,
                'cf_order_id_matched': True,
                'cf_order_id': '1234567890',
                'is_simulation': False,
            }
            resp1 = self.client.post(
                reverse('api_cashfree_webhook'),
                data=raw_body,
                content_type='application/json',
                HTTP_X_WEBHOOK_SIGNATURE=sig,
                HTTP_X_WEBHOOK_TIMESTAMP=timestamp,
                HTTP_X_IDEMPOTENCY_KEY='idem-key-001',
            )
            self.assertEqual(resp1.status_code, 200)
            order.refresh_from_db()
            self.assertEqual(order.status, 'PAID')

            # Duplicate delivery should be idempotently skipped
            resp2 = self.client.post(
                reverse('api_cashfree_webhook'),
                data=raw_body,
                content_type='application/json',
                HTTP_X_WEBHOOK_SIGNATURE=sig,
                HTTP_X_WEBHOOK_TIMESTAMP=timestamp,
                HTTP_X_IDEMPOTENCY_KEY='idem-key-001',
            )
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(resp2.json()['status'], 'already_processed')
            self.assertEqual(WebhookEvent.objects.filter(event_id='idem-key-001').count(), 1)

    def _create_customer(self):
        from apps.orders.models import Customer
        return Customer.objects.create(
            full_name="Test Buyer",
            mobile_number="9876543210",
            email="buyer@example.com",
        )

    def test_admin_portal_requires_staff_login(self):
        # Unauthenticated dashboard & export redirect to login; detail API returns 401
        resp = self.client.get('/admin-portal/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/admin-portal/login/', resp['Location'])

        csv_resp = self.client.get('/admin-portal/export-csv/')
        self.assertEqual(csv_resp.status_code, 302)

        detail_resp = self.client.get('/admin-portal/orders/NX-MISSING/detail/')
        self.assertEqual(detail_resp.status_code, 401)

    def test_admin_login_and_detail_csv_export(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        User.objects.create_superuser('adminuser', 'admin@nextora.in', 'StrongTestPass!123')

        order = Order.objects.create(
            order_id='NX-20261225-BUYER1',
            customer=self._create_customer(),
            package=self.package,
            package_name=self.package.name,
            included_machine_title=self.package.included_machine_title,
            base_amount=4660.17,
            tax_amount=838.83,
            delivery_fee=0,
            total_amount=5499.00,
            currency='INR',
            status='PAID',
            house_flat_no='42',
            street_area='Park Street',
            city='Hyderabad',
            district='Hyderabad',
            state='Telangana',
            pincode='500001',
        )

        # Invalid password rejected
        bad_login = self.client.post('/admin-portal/login/', {'username': 'adminuser', 'password': 'wrong'})
        self.assertEqual(bad_login.status_code, 401)

        # Valid login redirects to dashboard
        good_login = self.client.post('/admin-portal/login/', {'username': 'adminuser', 'password': 'StrongTestPass!123'})
        self.assertEqual(good_login.status_code, 302)

        # Detail JSON returns full buyer/address/payment info
        detail = self.client.get(f'/admin-portal/orders/{order.order_id}/detail/')
        self.assertEqual(detail.status_code, 200)
        payload = detail.json()
        self.assertEqual(payload['customer']['full_name'], 'Test Buyer')
        self.assertEqual(payload['address']['pincode'], '500001')

        # CSV export downloads member details
        csv_resp = self.client.get('/admin-portal/export-csv/?view=members')
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn('text/csv', csv_resp['Content-Type'])
        self.assertIn('Test Buyer', csv_resp.content.decode('utf-8'))

    def test_pages_render_cleanly(self):
        endpoints = [
            '/',
            '/track-order/',
            '/privacy-policy/',
            '/terms-and-conditions/',
            '/shipping-policy/',
            '/refund-policy/',
            '/admin-portal/login/',
        ]
        for url in endpoints:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Failed on endpoint: {url}")
        admin_res = self.client.get('/admin-portal/')
        self.assertEqual(admin_res.status_code, 302)
        self.assertIn('/admin-portal/login/', admin_res['Location'])
