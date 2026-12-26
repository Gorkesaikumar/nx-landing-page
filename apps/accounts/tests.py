import base64
from datetime import timedelta

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from apps.accounts.models import (
    AccountAuditLog,
    CustomerProfile,
    POSSubscription,
    RefreshTokenSession,
    RegisteredDevice,
)
from apps.licensing.models import License
from apps.orders.models import Customer

User = get_user_model()


def _make_ec_keypair():
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_der = priv.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv, base64.b64encode(pub_der).decode('ascii')


@override_settings(DEBUG=True)
class ServerManagedAccountLicensingTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.customer = Customer.objects.create(
            full_name='Account Cafe',
            mobile_number='9898989898',
            email='cafe@example.com',
        )
        self.user = User.objects.create_user(
            username='accountcafe',
            email='cafe@example.com',
            password='StrongPassword!2026',
            first_name='Account Cafe',
        )
        self.profile = CustomerProfile.objects.create(
            user=self.user,
            customer=self.customer,
            registered_mobile='9898989898',
        )
        now = timezone.now()
        self.sub = POSSubscription.objects.create(
            customer=self.customer,
            user=self.user,
            product_code='NEXTORA_MINI_POS',
            starts_at=now,
            expires_at=now + timedelta(days=365),
            status='ACTIVE',
            max_devices=3,
            offline_grace_days=7,
        )

    def _login(self, password='StrongPassword!2026', installation_id='', pub_key=''):
        payload = {'username': 'accountcafe', 'password': password}
        if installation_id:
            payload['installation_id'] = installation_id
            payload['device_name'] = f'Phone {installation_id[-4:]}'
            payload['platform'] = 'ANDROID'
            payload['app_version'] = '1.3.2'
        if pub_key:
            payload['device_public_key'] = pub_key
        return self.client.post('/api/v1/auth/login/', payload, content_type='application/json')

    def test_valid_login_invalid_password_and_suspended_account(self):
        bad = self._login(password='WrongPass!')
        self.assertEqual(bad.status_code, 401)
        self.assertTrue(AccountAuditLog.objects.filter(event_type='LOGIN_FAILED').exists())

        ok = self._login(installation_id='NM-M-DEV1-0001-AAAA')
        self.assertEqual(ok.status_code, 200)
        data = ok.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['subscription']['subscription_status'], 'ACTIVE')
        self.assertEqual(data['subscription']['active_devices'], 1)
        self.assertEqual(data['subscription']['max_devices'], 3)
        self.assertEqual(data['subscription']['offline_policy']['grace_days'], 7)

        # Suspend account -> login blocked & token rejected
        self.profile.is_suspended = True
        self.profile.save()
        susp = self._login()
        self.assertEqual(susp.status_code, 403)
        me = self.client.get('/api/v1/auth/me/', HTTP_AUTHORIZATION=f"Bearer {data['access_token']}")
        self.assertEqual(me.status_code, 401)

    def test_strict_three_device_limit_and_fourth_rejected(self):
        r1 = self._login(installation_id='NM-M-DEV1-1111-1111')
        r2 = self._login(installation_id='NM-M-DEV2-2222-2222')
        r3 = self._login(installation_id='NM-M-DEV3-3333-3333')
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(RegisteredDevice.objects.filter(subscription=self.sub, status='ACTIVE').count(), 3)

        # 4th device rejected with DEVICE_LIMIT_REACHED
        r4 = self._login(installation_id='NM-M-DEV4-4444-4444')
        self.assertEqual(r4.status_code, 409)
        self.assertEqual(r4.json()['code'], 'DEVICE_LIMIT_REACHED')
        self.assertEqual(RegisteredDevice.objects.filter(subscription=self.sub, status='ACTIVE').count(), 3)

        # Revoke device 1 -> 4th device now allowed via /devices/register/
        token = r4.json()['access_token']
        dev1_uuid = r1.json()['device']['device_uuid']
        rev = self.client.post(
            '/api/v1/devices/revoke/',
            {'device_uuid': dev1_uuid},
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}',
        )
        self.assertEqual(rev.status_code, 200)
        reg4 = self.client.post(
            '/api/v1/devices/register/',
            {'installation_id': 'NM-M-DEV4-4444-4444', 'device_name': 'Phone 4'},
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}',
        )
        self.assertEqual(reg4.status_code, 201)
        self.assertEqual(RegisteredDevice.objects.filter(subscription=self.sub, status='ACTIVE').count(), 3)

    def test_reinstall_recovery_and_device_transfer(self):
        priv1, pub1 = _make_ec_keypair()
        r1 = self._login(installation_id='NM-M-REIN-57A1-0001', pub_key=pub1)
        self.assertEqual(r1.status_code, 200)
        old_uuid = r1.json()['device']['device_uuid']

        # Reinstall with same installation ID + new Keystore key updates in place (still 1/3)
        priv2, pub2 = _make_ec_keypair()
        r2 = self._login(installation_id='NM-M-REIN-57A1-0001', pub_key=pub2)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()['subscription']['active_devices'], 1)

        # Device challenge & verify using new key
        token = r2.json()['access_token']
        ch = self.client.post('/api/v1/devices/challenge/', {}, content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {token}').json()
        sig = base64.b64encode(priv2.sign(ch['challenge_message'].encode('utf-8'), ec.ECDSA(hashes.SHA256()))).decode('ascii')
        ver = self.client.post(
            '/api/v1/devices/verify-challenge/',
            {'challenge_id': ch['challenge_id'], 'nonce': ch['nonce'], 'signature': sig},
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}',
        )
        self.assertEqual(ver.status_code, 200)
        self.assertTrue(ver.json()['verified'])

        # Explicit device transfer replaces old device cleanly (still 1/3)
        tr = self.client.post(
            '/api/v1/devices/transfer/',
            {'old_device_uuid': old_uuid, 'new_installation_id': 'NM-M-NEWP-H0NE-0002'},
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}',
        )
        self.assertEqual(tr.status_code, 201)
        self.assertEqual(RegisteredDevice.objects.filter(subscription=self.sub, status='ACTIVE').count(), 1)
        self.assertEqual(RegisteredDevice.objects.get(device_uuid=old_uuid).status, 'REPLACED')

    def test_token_refresh_rotation_reuse_detection_and_logout(self):
        r1 = self._login(installation_id='NM-M-T0KN-0001-0001').json()
        ref1 = r1['refresh_token']

        # Rotate refresh token
        rot = self.client.post('/api/v1/auth/refresh/', {'refresh_token': ref1}, content_type='application/json')
        self.assertEqual(rot.status_code, 200)
        ref2 = rot.json()['refresh_token']
        self.assertNotEqual(ref1, ref2)

        # Reusing old refresh token revokes entire session family!
        reuse = self.client.post('/api/v1/auth/refresh/', {'refresh_token': ref1}, content_type='application/json')
        self.assertEqual(reuse.status_code, 401)
        self.assertEqual(reuse.json()['code'], 'TOKEN_REUSED')
        self.assertEqual(RefreshTokenSession.objects.filter(user=self.user, revoked_at__isnull=True).count(), 0)

        # Login again & logout revokes session
        r2 = self._login(installation_id='NM-M-T0KN-0001-0001').json()
        lo = self.client.post(
            '/api/v1/auth/logout/',
            {'refresh_token': r2['refresh_token']},
            content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {r2['access_token']}",
        )
        self.assertEqual(lo.status_code, 200)
        after_lo = self.client.get('/api/v1/auth/me/', HTTP_AUTHORIZATION=f"Bearer {r2['access_token']}")
        self.assertEqual(after_lo.status_code, 401)

    def test_expired_subscription_blocks_new_device_and_reports_expired(self):
        self.sub.expires_at = timezone.now() - timedelta(days=1)
        self.sub.save(update_fields=['expires_at'])
        r = self._login(installation_id='NM-M-EXP0-0001-0001')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()['code'], 'SUBSCRIPTION_EXPIRED')

        # Login without installation_id still lets user inspect EXPIRED subscription status
        info = self._login().json()
        st = self.client.get('/api/v1/subscription/status/', HTTP_AUTHORIZATION=f"Bearer {info['access_token']}")
        self.assertEqual(st.status_code, 200)
        self.assertEqual(st.json()['subscription_status'], 'EXPIRED')

    def test_forgot_and_reset_password_flow(self):
        fp = self.client.post('/api/v1/auth/forgot-password/', {'username': 'accountcafe'}, content_type='application/json')
        self.assertEqual(fp.status_code, 200)
        tok = fp.json()['dev_reset_token']
        rst = self.client.post(
            '/api/v1/auth/reset-password/',
            {'token': tok, 'new_password': 'BrandNewStrong!2027'},
            content_type='application/json',
        )
        self.assertEqual(rst.status_code, 200)
        self.assertEqual(self._login(password='StrongPassword!2026').status_code, 401)
        self.assertEqual(self._login(password='BrandNewStrong!2027').status_code, 200)

    def test_legacy_license_migration_dry_run_and_apply(self):
        leg_cust = Customer.objects.create(full_name='Legacy Shop', mobile_number='9700000001', email='leg@example.com')
        leg_lic = License.objects.create(
            license_key='NXMV-LEGC-0001-0001',
            customer=leg_cust,
            product_code='NEXTORA_MINI_POS',
            status='ACTIVE',
            max_devices=1,
            expires_at=timezone.now() + timedelta(days=200),
        )
        call_command('migrate_legacy_licenses')
        self.assertFalse(POSSubscription.objects.filter(legacy_license=leg_lic).exists())

        call_command('migrate_legacy_licenses', '--apply')
        sub = POSSubscription.objects.get(legacy_license=leg_lic)
        self.assertEqual(sub.status, 'ACTIVE')
        self.assertEqual(sub.max_devices, 3)
        self.assertEqual(sub.expires_at, leg_lic.expires_at)
        # Legacy record preserved untouched
        self.assertTrue(License.objects.filter(pk=leg_lic.pk).exists())

    def test_paid_order_auto_creates_subscription_idempotently(self):
        from apps.accounts.services import ensure_subscription_for_paid_order
        from apps.orders.models import Order
        from apps.products.models import Product, ProductPackage

        prod = Product.objects.create(name='Nextora POS', slug='nextora-pos-test', is_active=True)
        pkg = ProductPackage.objects.create(
            product=prod,
            name='Standard 1-Year',
            slug='standard-1-year-test',
            included_machine_title='58mm Printer',
            original_price='8000.00',
            promotional_price='5499.00',
            gst_percentage='18.00',
            is_active=True,
        )
        pending_order = Order.objects.create(
            order_id=Order.generate_order_id(),
            customer=self.customer,
            package=pkg,
            package_name=pkg.name,
            included_machine_title=pkg.included_machine_title,
            status='PENDING_PAYMENT',
            base_amount='4660.17',
            tax_amount='838.83',
            total_amount='5499.00',
            house_flat_no='1-2',
            street_area='Main Rd',
            city='Hyderabad',
            district='Hyderabad',
            state='Telangana',
            pincode='500001',
        )
        self.assertIsNone(ensure_subscription_for_paid_order(pending_order))

        pending_order.status = 'PAID'
        pending_order.paid_at = timezone.now()
        pending_order.save(update_fields=['status', 'paid_at'])

        s1 = ensure_subscription_for_paid_order(pending_order)
        s2 = ensure_subscription_for_paid_order(pending_order)
        self.assertIsNotNone(s1)
        self.assertEqual(s1.pk, s2.pk)
        self.assertEqual(s1.status, 'ACTIVE')
        self.assertEqual(s1.max_devices, 3)
        self.assertEqual(s1.user, self.user)
