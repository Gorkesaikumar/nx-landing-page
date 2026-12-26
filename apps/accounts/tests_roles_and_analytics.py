"""
Comprehensive automated tests for:
- Central RestaurantProfile (create once, restore on devices 2 & 3, duplicate rejection, history)
- Strict 3-device limit + 0/1 active BILLING_DEVICE enforcement
- Role-based API permissions (ANALYTICS_DEVICE strictly read-only, 403 DEVICE_PERMISSION_DENIED)
- Device role reassignment, atomic replacement, revocation, and concurrent role checks
- Idempotent outbox event sync, duplicate detection, offline replay, secret stripping
- Cloud analytics read APIs + cross-customer isolation
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import (
    AccountAuditLog,
    AnalyticsExpense,
    AnalyticsOrder,
    CustomerProfile,
    POSSubscription,
    RegisteredDevice,
    RestaurantProfile,
    RestaurantProfileHistory,
    SyncEvent,
)
from apps.accounts.services import assign_device_role
from apps.orders.models import Customer

User = get_user_model()


@override_settings(DEBUG=True)
class ThreeDeviceRoleAndAnalyticsTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.cust_a = Customer.objects.create(full_name='Spice Hub', mobile_number='9811111111', email='a@example.com')
        self.user_a = User.objects.create_user(username='spicehub', email='a@example.com', password='StrongPassword!2026')
        CustomerProfile.objects.create(user=self.user_a, customer=self.cust_a, registered_mobile='9811111111')
        now = timezone.now()
        self.sub_a = POSSubscription.objects.create(
            customer=self.cust_a,
            user=self.user_a,
            product_code='NEXTORA_MINI_POS',
            starts_at=now,
            expires_at=now + timedelta(days=365),
            status='ACTIVE',
            max_devices=3,
            offline_grace_days=7,
        )

        # Second unrelated customer for cross-tenant isolation tests
        self.cust_b = Customer.objects.create(full_name='Tea House', mobile_number='9822222222', email='b@example.com')
        self.user_b = User.objects.create_user(username='teahouse', email='b@example.com', password='StrongPassword!2026')
        CustomerProfile.objects.create(user=self.user_b, customer=self.cust_b, registered_mobile='9822222222')
        self.sub_b = POSSubscription.objects.create(
            customer=self.cust_b,
            user=self.user_b,
            product_code='NEXTORA_MINI_POS',
            starts_at=now,
            expires_at=now + timedelta(days=365),
            status='ACTIVE',
            max_devices=3,
            offline_grace_days=7,
        )

    def _login(self, username, install_id, name='', claimed_role=None):
        payload = {
            'username': username,
            'password': 'StrongPassword!2026',
            'installation_id': install_id,
            'device_name': name or f'Phone {install_id[-4:]}',
            'platform': 'ANDROID',
            'app_version': '1.3.5',
        }
        if claimed_role:
            payload['device_role'] = claimed_role  # Server must ignore client-supplied role!
        return self.client.post('/api/v1/auth/login/', payload, content_type='application/json')

    def _auth(self, token):
        return {'HTTP_AUTHORIZATION': f'Bearer {token}'}

    def _setup_three_devices(self):
        r1 = self._login('spicehub', 'NM-M-DEV1-0001-0001', 'Counter Terminal').json()
        r2 = self._login('spicehub', 'NM-M-DEV2-0002-0002', 'Owner Phone', claimed_role='BILLING_DEVICE').json()
        r3 = self._login('spicehub', 'NM-M-DEV3-0003-0003', 'Manager Tablet', claimed_role='BILLING_DEVICE').json()
        return r1, r2, r3

    def test_1_to_5_three_device_registration_roles_and_fourth_rejected(self):
        r1, r2, r3 = self._setup_three_devices()
        # 1st device -> BILLING_DEVICE; 2nd & 3rd -> ANALYTICS_DEVICE (client claim ignored!)
        self.assertEqual(r1['device']['device_role'], 'BILLING_DEVICE')
        self.assertTrue(r1['device']['device_permissions']['can_bill'])
        self.assertEqual(r2['device']['device_role'], 'ANALYTICS_DEVICE')
        self.assertFalse(r2['device']['device_permissions']['can_bill'])
        self.assertTrue(r2['device']['device_permissions']['read_only'])
        self.assertEqual(r3['device']['device_role'], 'ANALYTICS_DEVICE')

        # 4th device rejected
        r4 = self._login('spicehub', 'NM-M-DEV4-0004-0004', 'Extra Phone')
        self.assertEqual(r4.status_code, 409)
        self.assertEqual(r4.json()['code'], 'DEVICE_LIMIT_REACHED')

        # Only ONE active BILLING_DEVICE permitted at DB constraint level too
        with self.assertRaises(IntegrityError):
            RegisteredDevice.objects.create(
                customer=self.cust_a,
                subscription=self.sub_a,
                installation_id='NM-M-BADB-0000-0000',
                device_role='BILLING_DEVICE',
                status='ACTIVE',
            )

    def test_6_to_12_restaurant_profile_once_and_restore_on_devices_2_and_3(self):
        r1, r2, r3 = self._setup_three_devices()
        t1, t2, t3 = r1['access_token'], r2['access_token'], r3['access_token']

        # Initially exists=false
        cfg0 = self.client.get('/api/v1/restaurant/configuration/', **self._auth(t1))
        self.assertEqual(cfg0.status_code, 200)
        self.assertFalse(cfg0.json()['exists'])

        # Analytics device cannot create profile
        bad_create = self.client.post(
            '/api/v1/restaurant/profile/',
            {'restaurant_name': 'Hack Attempt'},
            content_type='application/json',
            **self._auth(t2),
        )
        self.assertEqual(bad_create.status_code, 403)
        self.assertEqual(bad_create.json()['code'], 'DEVICE_PERMISSION_DENIED')

        # Billing device creates profile once
        create_resp = self.client.post(
            '/api/v1/restaurant/profile/',
            {
                'restaurant_name': 'Spice Hub Kitchen',
                'owner_name': 'Ravi Kumar',
                'phone_number': '+91 98111 11111',
                'address': '12 MG Road, Hyderabad',
                'city': 'Hyderabad',
                'state': 'Telangana',
                'pincode': '500001',
                'gstin': '36ABCDE1234F1Z5',
                'invoice_prefix': 'SH',
                'tax_configuration': {'tax_enabled': True, 'default_tax_rate': 5, 'tax_inclusive': False},
                'receipt_configuration': {'receipt_size': '58', 'receipt_footer': 'Visit again'},
            },
            content_type='application/json',
            **self._auth(t1),
        )
        self.assertEqual(create_resp.status_code, 201)
        rest_id = create_resp.json()['restaurant_id']

        # Duplicate creation rejected with 409 and returns existing profile
        dup = self.client.post(
            '/api/v1/restaurant/profile/',
            {'restaurant_name': 'Duplicate Cafe'},
            content_type='application/json',
            **self._auth(t1),
        )
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.json()['code'], 'RESTAURANT_ALREADY_EXISTS')
        self.assertEqual(dup.json()['restaurant_id'], rest_id)

        # Devices 2 & 3 automatically retrieve the exact same profile + ANALYTICS_DEVICE role
        for tok in (t2, t3):
            cfg = self.client.get('/api/v1/restaurant/configuration/', **self._auth(tok))
            self.assertEqual(cfg.status_code, 200)
            body = cfg.json()
            self.assertTrue(body['exists'])
            self.assertEqual(body['restaurant_id'], rest_id)
            self.assertEqual(body['restaurant_name'], 'Spice Hub Kitchen')
            self.assertEqual(body['device_role'], 'ANALYTICS_DEVICE')
            self.assertFalse(body['device_permissions']['can_bill'])

        # Billing device can PATCH profile and history is recorded
        patch = self.client.patch(
            '/api/v1/restaurant/profile/',
            {'restaurant_name': 'Spice Hub Bistro'},
            content_type='application/json',
            **self._auth(t1),
        )
        self.assertEqual(patch.status_code, 200)
        self.assertEqual(patch.json()['profile_version'], 2)
        self.assertEqual(RestaurantProfileHistory.objects.filter(restaurant__restaurant_uuid=rest_id).count(), 2)

        # Analytics device cannot PATCH profile
        bad_patch = self.client.patch(
            '/api/v1/restaurant/profile/',
            {'restaurant_name': 'Unauthorized Edit'},
            content_type='application/json',
            **self._auth(t2),
        )
        self.assertEqual(bad_patch.status_code, 403)
        self.assertEqual(bad_patch.json()['code'], 'DEVICE_PERMISSION_DENIED')

    def test_6_to_8_analytics_device_strictly_blocked_on_all_writes(self):
        r1, r2, _ = self._setup_three_devices()
        t1, t2 = r1['access_token'], r2['access_token']
        self.client.post('/api/v1/restaurant/profile/', {'restaurant_name': 'Spice Hub'}, content_type='application/json', **self._auth(t1))

        for path in ('/api/v1/pos/bills/', '/api/v1/pos/inventory/', '/api/v1/pos/expenses/', '/api/v1/pos/products/', '/api/v1/sync/events/'):
            resp = self.client.post(path, {'events': []}, content_type='application/json', **self._auth(t2))
            self.assertEqual(resp.status_code, 403, f'{path} should reject ANALYTICS_DEVICE')
            self.assertEqual(resp.json()['code'], 'DEVICE_PERMISSION_DENIED')

    def test_13_to_15_role_reassignment_and_revocation_enforced_immediately(self):
        r1, r2, r3 = self._setup_three_devices()
        t1, t2 = r1['access_token'], r2['access_token']
        d1_uuid, d2_uuid = r1['device']['device_uuid'], r2['device']['device_uuid']
        self.client.post('/api/v1/restaurant/profile/', {'restaurant_name': 'Spice Hub'}, content_type='application/json', **self._auth(t1))

        # Reassign billing role from Device 1 -> Device 2
        ok, data, code = assign_device_role(self.user_a, d2_uuid, 'BILLING_DEVICE', actor='spicehub')
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertIn(d1_uuid, data['demoted_devices'])

        # Old JWT on Device 1 MUST immediately lose billing permission (no waiting for JWT expiry!)
        old_biller_write = self.client.post('/api/v1/pos/bills/', {}, content_type='application/json', **self._auth(t1))
        self.assertEqual(old_biller_write.status_code, 403)
        self.assertEqual(old_biller_write.json()['code'], 'DEVICE_PERMISSION_DENIED')

        # Heartbeat on Device 1 flags role_changed=True
        hb1 = self.client.post('/api/v1/devices/heartbeat/', {}, content_type='application/json', **self._auth(t1)).json()
        self.assertEqual(hb1['device_role'], 'ANALYTICS_DEVICE')
        self.assertTrue(hb1['role_changed'])

        # Device 2 now succeeds on billing write endpoint
        new_biller_write = self.client.post('/api/v1/pos/bills/', {}, content_type='application/json', **self._auth(t2))
        self.assertEqual(new_biller_write.status_code, 200)

        # Audit log recorded reassignment
        self.assertGreaterEqual(AccountAuditLog.objects.filter(event_type='DEVICE_ROLE_CHANGED').count(), 2)

        # Revoke Device 2 -> immediately denied with 401
        rev = self.client.post('/api/v1/devices/revoke/', {'device_uuid': d2_uuid}, content_type='application/json', **self._auth(t1))
        self.assertEqual(rev.status_code, 200)
        after_rev = self.client.get('/api/v1/analytics/overview/', **self._auth(t2))
        self.assertEqual(after_rev.status_code, 401)

    def test_16_to_18_idempotent_sync_offline_replay_analytics_and_isolation(self):
        r1, r2, _ = self._setup_three_devices()
        t1, t2 = r1['access_token'], r2['access_token']
        self.client.post('/api/v1/restaurant/profile/', {'restaurant_name': 'Spice Hub'}, content_type='application/json', **self._auth(t1))

        now_iso = timezone.now().isoformat()
        batch = [
            {
                'event_id': 'evt-order-1',
                'event_type': 'ORDER_CREATED',
                'entity_id': 'ord-uuid-1',
                'entity_version': 1,
                'created_at': now_iso,
                'payload': {
                    'orderUuid': 'ord-uuid-1',
                    'invoiceNumber': 'SH-0001',
                    'orderType': 'DINE_IN',
                    'orderStatus': 'COMPLETED',
                    'subtotalMinor': 50000,
                    'taxMinor': 2500,
                    'grandTotalMinor': 52500,
                    'card_number': '4111-1111-1111-1111',  # MUST be stripped!
                    'cvv': '123',
                    'payments': [{'method': 'CASH', 'amountMinor': 52500}],
                    'items': [{'itemName': 'Masala Dosa', 'quantity': 2, 'lineTotalMinor': 50000}],
                    'createdAt': now_iso,
                },
            },
            {
                'event_id': 'evt-order-2',
                'event_type': 'ORDER_CREATED',
                'entity_id': 'ord-uuid-2',
                'entity_version': 1,
                'created_at': now_iso,
                'payload': {
                    'orderUuid': 'ord-uuid-2',
                    'invoiceNumber': 'SH-0002',
                    'orderType': 'TAKEAWAY',
                    'orderStatus': 'COMPLETED',
                    'subtotalMinor': 30000,
                    'taxMinor': 1500,
                    'grandTotalMinor': 31500,
                    'payments': [{'method': 'UPI', 'amountMinor': 31500}],
                    'createdAt': now_iso,
                },
            },
            {
                'event_id': 'evt-exp-1',
                'event_type': 'EXPENSE_CREATED',
                'entity_id': 'exp-uuid-1',
                'entity_version': 1,
                'created_at': now_iso,
                'payload': {
                    'expenseUuid': 'exp-uuid-1',
                    'title': 'Milk & Vegetables',
                    'categoryName': 'Material Purchases',
                    'expenseType': 'MATERIAL',
                    'amountMinor': 14000,
                    'expenseDate': timezone.localdate().isoformat(),
                    'paymentMethod': 'CASH',
                },
            },
            {
                'event_id': 'evt-inv-1',
                'event_type': 'INVENTORY_UPDATED',
                'entity_id': 'inv-uuid-1',
                'entity_version': 1,
                'created_at': now_iso,
                'payload': {
                    'itemUuid': 'inv-uuid-1',
                    'name': 'Coffee Beans',
                    'category': 'Beverages',
                    'unit': 'kg',
                    'currentStock': 1.5,
                    'minStock': 3.0,
                    'costPerUnitMinor': 65000,
                },
            },
        ]

        sync1 = self.client.post('/api/v1/sync/events/', {'events': batch}, content_type='application/json', **self._auth(t1))
        self.assertEqual(sync1.status_code, 200)
        self.assertEqual(len(sync1.json()['acknowledged_event_ids']), 4)

        # Replay exact same offline batch -> 0 new writes, 4 duplicates reported, NO double counting!
        sync2 = self.client.post('/api/v1/sync/events/', {'events': batch}, content_type='application/json', **self._auth(t1))
        self.assertEqual(sync2.status_code, 200)
        self.assertEqual(len(sync2.json()['acknowledged_event_ids']), 0)
        self.assertEqual(len(sync2.json()['duplicate_event_ids']), 4)

        # Secret fields MUST NOT be stored
        ev = SyncEvent.objects.get(event_id='evt-order-1')
        self.assertNotIn('card_number', ev.payload)
        self.assertNotIn('cvv', ev.payload)

        # Analytics device reads all analytics endpoints accurately
        ov = self.client.get('/api/v1/analytics/overview/', **self._auth(t2)).json()
        self.assertEqual(ov['today']['total_sales_minor'], 84000)
        self.assertEqual(ov['today']['bill_count'], 2)
        self.assertEqual(ov['today']['cash_sales_minor'], 52500)
        self.assertEqual(ov['today']['online_sales_minor'], 31500)
        self.assertEqual(ov['monthly']['expenses_minor'], 14000)
        self.assertEqual(ov['monthly']['profit_minor'], 70000)
        self.assertEqual(ov['inventory_summary']['low_stock_items'], 1)
        self.assertIsNotNone(ov['last_synced_at'])

        for ep in ('daily', 'weekly', 'monthly'):
            self.assertEqual(self.client.get(f'/api/v1/analytics/sales/{ep}/', **self._auth(t2)).status_code, 200)
        for ep in ('payments', 'expenses', 'profit-loss', 'inventory', 'bills'):
            self.assertEqual(self.client.get(f'/api/v1/analytics/{ep}/', **self._auth(t2)).status_code, 200)

        # Cross-customer isolation: Customer B cannot see Customer A's restaurant or sales
        rb = self._login('teahouse', 'NM-M-BDEV-0001-0001', 'Tea Terminal').json()
        tb = rb['access_token']
        self.client.post('/api/v1/restaurant/profile/', {'restaurant_name': 'Tea House'}, content_type='application/json', **self._auth(tb))
        ov_b = self.client.get('/api/v1/analytics/overview/', **self._auth(tb)).json()
        self.assertEqual(ov_b['restaurant_name'], 'Tea House')
        self.assertEqual(ov_b['today']['total_sales_minor'], 0)
        self.assertEqual(ov_b['today']['bill_count'], 0)
        self.assertEqual(AnalyticsOrder.objects.count(), 2)
        self.assertEqual(AnalyticsExpense.objects.count(), 1)
