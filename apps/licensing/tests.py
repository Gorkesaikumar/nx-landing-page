import base64
import copy
from datetime import timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone

from apps.licensing.models import DeviceActivation, License, LicenseCertificate, LicenseEvent, LicenseRecoveryHistory
from apps.licensing.services.licensing_service import (
    ensure_license_for_paid_order,
    issue_manual_license,
    reissue_certificate,
)
from apps.licensing.services.signing_service import (
    verify_device_bound_certificate,
    verify_license_envelope,
)
from apps.orders.models import Customer, Order
from apps.products.models import Product, ProductPackage

_TEST_PRIV = Ed25519PrivateKey.generate()
_TEST_PRIV_B64 = base64.b64encode(
    _TEST_PRIV.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
).decode('ascii')
_TEST_PUB_B64 = base64.b64encode(
    _TEST_PRIV.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
).decode('ascii')
_ADMIN_TOKEN = 'test_central_admin_token_xyz'


@override_settings(
    DEBUG=True,
    LICENSING_ED25519_PRIVATE_KEY_B64=_TEST_PRIV_B64,
    LICENSING_ED25519_PUBLIC_KEY_B64=_TEST_PUB_B64,
    LICENSING_ADMIN_API_TOKEN=_ADMIN_TOKEN,
    LICENSING_OTP_PROVIDER='console',
)
class CentralLicensingTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin_headers = {'HTTP_AUTHORIZATION': f'Bearer {_ADMIN_TOKEN}'}
        self.customer = Customer.objects.create(
            full_name='Spice Garden',
            mobile_number='9876543210',
            email='owner@spicegarden.in',
        )
        self.lic = issue_manual_license(
            customer=self.customer,
            duration_days=365,
            max_devices=1,
            actor='Test Suite',
        )

    def test_01_new_activation_and_signature_verification(self):
        resp = self.client.post(
            '/api/v1/licensing/activate/',
            {'license_key': self.lic.license_key, 'device_id': 'NM-M-1111-2222-3333', 'device_name': 'Counter Phone'},
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'])
        self.assertIn('entitlement', data)
        self.assertIn('activation_code', data)

        ok, code = verify_license_envelope(data['entitlement'], _TEST_PUB_B64)
        self.assertTrue(ok, code)

    def test_02_duplicate_activation_same_device_idempotent(self):
        self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-AAAA-BBBB-CCCC'}, content_type='application/json')
        resp = self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-AAAA-BBBB-CCCC'}, content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['is_existing'])
        self.assertEqual(DeviceActivation.objects.filter(license=self.lic, status='ACTIVE').count(), 1)

    def test_03_uninstall_reinstall_auto_recovery_same_device(self):
        self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-RE1N-5TA4-0001'}, content_type='application/json')
        rec = self.client.post('/api/v1/licensing/recover/', {'device_id': 'NM-M-RE1N-5TA4-0001', 'app_version': '1.3.2'}, content_type='application/json')
        self.assertEqual(rec.status_code, 200)
        self.assertTrue(rec.json()['valid'])
        ok, _ = verify_license_envelope(rec.json()['entitlement'], _TEST_PUB_B64)
        self.assertTrue(ok)
        self.assertEqual(LicenseRecoveryHistory.objects.filter(license=self.lic, recovery_status='SUCCESS').count(), 1)

    def test_04_otp_recovery_and_phone_replacement(self):
        self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-07D0-0000-0001'}, content_type='application/json')

        otp_resp = self.client.post('/api/v1/licensing/otp/send/', {'mobile_number': '9876543210'}, content_type='application/json')
        self.assertEqual(otp_resp.status_code, 200)
        dev_otp = otp_resp.json()['dev_otp']

        # Wrong OTP rejected
        bad = self.client.post(
            '/api/v1/licensing/recover/',
            {'mobile_number': '9876543210', 'otp': '000000', 'device_id': 'NM-M-NEW0-0000-0002'},
            content_type='application/json',
        )
        self.assertEqual(bad.status_code, 401)

        # Valid OTP replaces old device and increments revision
        good = self.client.post(
            '/api/v1/licensing/recover/',
            {
                'mobile_number': '9876543210',
                'otp': dev_otp,
                'device_id': 'NM-M-NEW0-0000-0002',
                'replace_existing': True,
                'idempotency_key': 'idem-rec-1',
            },
            content_type='application/json',
        )
        self.assertEqual(good.status_code, 200)
        self.assertTrue(good.json()['replaced_previous_device'])
        self.assertEqual(DeviceActivation.objects.filter(license=self.lic, installation_id='NM-M-07D0-0000-0001', status='REPLACED').count(), 1)
        self.assertEqual(DeviceActivation.objects.filter(license=self.lic, installation_id='NM-M-NEW0-0000-0002', status='ACTIVE').count(), 1)

    def test_05_device_limit_reached(self):
        self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-DEV1-0000-0001'}, content_type='application/json')
        second = self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-DEV2-0000-0002'}, content_type='application/json')
        self.assertEqual(second.status_code, 409)
        self.assertEqual(second.json()['code'], 'DEVICE_LIMIT_REACHED')

    def test_06_expired_and_revoked_blocked(self):
        self.lic.expires_at = timezone.now() - timedelta(days=1)
        self.lic.save(update_fields=['expires_at'])
        exp = self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-EXP0-0000-0001'}, content_type='application/json')
        self.assertEqual(exp.status_code, 403)
        self.assertEqual(exp.json()['code'], 'LICENSE_EXPIRED')

        # Renew restores validity
        renew = self.client.post(
            '/api/v1/licensing/renew/',
            {'license_id': self.lic.license_uuid, 'duration_days': 365},
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(renew.status_code, 200)

        # Revoke blocks activation
        rev = self.client.post(
            f'/api/v1/licensing/admin/licenses/{self.lic.license_uuid}/revoke/',
            {'reason': 'Chargeback'},
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(rev.status_code, 200)
        blocked = self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-REV0-0000-0001'}, content_type='application/json')
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()['code'], 'LICENSE_REVOKED')

    def test_07_tampered_certificate_fails_signature_check(self):
        resp = self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-TAMP-0000-0001'}, content_type='application/json')
        tampered = copy.deepcopy(resp.json()['entitlement'])
        tampered['payload']['expiresAt'] = '2099-12-31T23:59:59.000Z'
        ok, code = verify_license_envelope(tampered, _TEST_PUB_B64)
        self.assertFalse(ok)
        self.assertEqual(code, 'SIGNATURE_INVALID')

    def test_08_admin_endpoints_require_bearer_token(self):
        unauth = self.client.get('/api/v1/licensing/admin/summary/')
        self.assertEqual(unauth.status_code, 401)

        auth = self.client.get('/api/v1/licensing/admin/summary/', **self.admin_headers)
        self.assertEqual(auth.status_code, 200)
        self.assertEqual(auth.json()['total_licences'], 1)

    def test_09_device_deactivation_frees_slot(self):
        self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-07D1-0000-0001'}, content_type='application/json')
        deact = self.client.post(
            '/api/v1/licensing/deactivate-device/',
            {'license_id': self.lic.license_uuid, 'device_id': 'NM-M-07D1-0000-0001'},
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(deact.status_code, 200)
        new_act = self.client.post('/api/v1/licensing/activate/', {'license_key': self.lic.license_key, 'device_id': 'NM-M-NEW1-0000-0002'}, content_type='application/json')
        self.assertEqual(new_act.status_code, 200)

    def test_10_auto_issue_licence_on_paid_order_idempotent(self):
        product = Product.objects.create(name='Nextora POS', slug='nx-pos-lic-test')
        pkg = ProductPackage.objects.create(
            product=product,
            name='Complete Nextora POS Package',
            slug='pkg-lic-test',
            original_price=8000,
            promotional_price=5499,
        )
        order = Order.objects.create(
            order_id='NX-20261225-LIC001',
            customer=self.customer,
            package=pkg,
            package_name=pkg.name,
            included_machine_title='58mm Thermal Printer',
            base_amount=4660.17,
            tax_amount=838.83,
            delivery_fee=0,
            total_amount=5499.00,
            currency='INR',
            status='PAID',
            paid_at=timezone.now(),
            house_flat_no='10',
            street_area='Main St',
            city='Hyderabad',
            district='Hyderabad',
            state='Telangana',
            pincode='500001',
        )
        l1 = ensure_license_for_paid_order(order)
        l2 = ensure_license_for_paid_order(order)
        self.assertIsNotNone(l1)
        self.assertEqual(l1.id, l2.id)
        self.assertTrue(LicenseEvent.objects.filter(license=l1, event_type='GENERATED').exists())

    def test_11_admin_issue_without_installation_id_rejected(self):
        resp = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': 'No Device Cafe',
                'mobile_number': '9999988888',
                'product_code': 'NEXTORA_MINI_POS',
            },
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 'INSTALLATION_ID_REQUIRED')

    def test_12_admin_issue_invalid_and_wildcard_installation_id_rejected(self):
        for bad_id in ['*', 'INVALID', '12345', 'GOOGLE_PLAY_REVIEW']:
            resp = self.client.post(
                '/api/v1/licensing/admin/licenses/issue/',
                {
                    'full_name': 'Bad Device Cafe',
                    'mobile_number': '9999977777',
                    'installation_id': bad_id,
                    'product_code': 'NEXTORA_MINI_POS',
                },
                content_type='application/json',
                **self.admin_headers,
            )
            self.assertEqual(resp.status_code, 400, f'Should reject {bad_id}')
            self.assertEqual(resp.json()['code'], 'INVALID_INSTALLATION_ID')

    def test_13_admin_issue_desktop_id_on_mobile_product_rejected(self):
        resp = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': 'Mismatch Cafe',
                'mobile_number': '9999966666',
                'installation_id': 'NM-D-1111-2222-3333',
                'product_code': 'NEXTORA_MINI_POS',
            },
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['code'], 'INVALID_INSTALLATION_ID')

    def test_14_device_bound_issuance_creates_certificate_and_validates_binding(self):
        resp = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': 'Irani Chai House',
                'mobile_number': '9123456789',
                'installation_id': 'nm-m-7eb4-cddc-c669',
                'product_code': 'NXMV',
                'license_type': 'SUBSCRIPTION',
                'duration_days': 365,
                'max_devices': 1,
                'device_name': 'Counter Android',
            },
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data['status'], 'ACTIVE')
        self.assertEqual(data['installation_id'], 'NM-M-7EB4-CDDC-C669')
        self.assertTrue(data['key_id'])
        self.assertTrue(data['certificate_id'])
        self.assertTrue(LicenseCertificate.objects.filter(certificate_uuid=data['certificate_id']).exists())

        # Matching device passes; different device rejected; wrong product rejected
        ok_match, reason_match = verify_device_bound_certificate(
            data['entitlement'], 'NM-M-7EB4-CDDC-C669', public_key_b64=_TEST_PUB_B64
        )
        self.assertTrue(ok_match, reason_match)

        ok_other, reason_other = verify_device_bound_certificate(
            data['entitlement'], 'NM-M-0000-0000-9999', public_key_b64=_TEST_PUB_B64
        )
        self.assertFalse(ok_other)
        self.assertEqual(reason_other, 'INSTALLATION_ID_MISMATCH')

        ok_prod, reason_prod = verify_device_bound_certificate(
            data['entitlement'],
            'NM-M-7EB4-CDDC-C669',
            expected_product_codes=('NEXTORA_DESKTOP',),
            public_key_b64=_TEST_PUB_B64,
        )
        self.assertFalse(ok_prod)
        self.assertEqual(reason_prod, 'PRODUCT_MISMATCH')

        # Stored .nextora-license download endpoint returns exact JSON
        dl = self.client.get(
            f"/api/v1/licensing/admin/licenses/{data['license_id']}/certificate/",
            **self.admin_headers,
        )
        self.assertEqual(dl.status_code, 200)
        self.assertIn('.nextora-license', dl['Content-Disposition'])

    def test_15_duplicate_active_installation_id_across_licences_blocked(self):
        first = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': 'First Cafe',
                'mobile_number': '9000011111',
                'installation_id': 'NM-M-D4P0-0000-0001',
                'product_code': 'NEXTORA_MINI_POS',
            },
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(first.status_code, 201)

        # Pre-flight validate reports conflict
        preflight = self.client.post(
            '/api/v1/licensing/admin/installation/validate/',
            {'installation_id': 'NM-M-D4P0-0000-0001', 'product_code': 'NEXTORA_MINI_POS'},
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(preflight.status_code, 400)
        self.assertEqual(preflight.json()['code'], 'INSTALLATION_ID_ALREADY_BOUND')

        # Second issuance for same Installation ID blocked with 409
        second = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': 'Second Cafe',
                'mobile_number': '9000022222',
                'installation_id': 'NM-M-D4P0-0000-0001',
                'product_code': 'NEXTORA_MINI_POS',
            },
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(second.status_code, 409)
        self.assertEqual(second.json()['code'], 'INSTALLATION_ID_ALREADY_BOUND')

    def test_16_revocation_cascades_to_certificates(self):
        issued = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': 'Revoke Test Cafe',
                'mobile_number': '9000033333',
                'installation_id': 'NM-M-REV1-2222-3333',
                'product_code': 'NEXTORA_MINI_POS',
            },
            content_type='application/json',
            **self.admin_headers,
        ).json()
        self.client.post(
            f"/api/v1/licensing/admin/licenses/{issued['license_id']}/revoke/",
            {'reason': 'Fraudulent order'},
            content_type='application/json',
            **self.admin_headers,
        )
        cert = LicenseCertificate.objects.get(certificate_uuid=issued['certificate_id'])
        self.assertTrue(cert.is_revoked)

    @override_settings(LICENSING_MAX_REPLACEMENTS_PER_30_DAYS=1)
    def test_17_otp_replacement_rate_limit_enforced(self):
        self.client.post(
            '/api/v1/licensing/activate/',
            {'license_key': self.lic.license_key, 'device_id': 'NM-M-CAP0-0000-0001'},
            content_type='application/json',
        )
        otp1 = self.client.post('/api/v1/licensing/otp/send/', {'mobile_number': '9876543210'}, content_type='application/json').json()['dev_otp']
        r1 = self.client.post(
            '/api/v1/licensing/recover/',
            {'mobile_number': '9876543210', 'otp': otp1, 'device_id': 'NM-M-CAP0-0000-0002', 'replace_existing': True},
            content_type='application/json',
        )
        self.assertEqual(r1.status_code, 200)

        # Second replacement within 30 days hits cap (429)
        otp2 = self.client.post('/api/v1/licensing/otp/send/', {'mobile_number': '9876543210'}, content_type='application/json').json()['dev_otp']
        r2 = self.client.post(
            '/api/v1/licensing/recover/',
            {'mobile_number': '9876543210', 'otp': otp2, 'device_id': 'NM-M-CAP0-0000-0003', 'replace_existing': True},
            content_type='application/json',
        )
        self.assertEqual(r2.status_code, 429)
        self.assertEqual(r2.json()['code'] if 'code' in r2.json() else r2.json()['reason'], 'REPLACEMENT_LIMIT_REACHED')

    def test_18_health_endpoints_return_ok_without_secrets(self):
        for url in ('/api/licensing/health/', '/api/v1/licensing/health/', '/api/v1/health/'):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            body = resp.json()
            self.assertEqual(body['status'], 'ok')
            self.assertEqual(body['database'], 'ok')
            self.assertEqual(body['signing'], 'ready')
            self.assertTrue(body['key_id'])
            self.assertNotIn('private', str(body).lower())
            self.assertNotIn(_ADMIN_TOKEN, str(body))

    def test_19_mobile_plural_compatibility_routes(self):
        act = self.client.post(
            '/api/v1/licenses/activate/',
            {'license_key': self.lic.license_key, 'device_id': 'NM-M-C0MP-AT00-0001'},
            content_type='application/json',
        )
        self.assertEqual(act.status_code, 200)
        self.assertTrue(act.json()['success'])

        val = self.client.post(
            '/api/v1/licenses/validate/',
            {'license_id': self.lic.license_uuid, 'device_id': 'NM-M-C0MP-AT00-0001'},
            content_type='application/json',
        )
        self.assertEqual(val.status_code, 200)
        self.assertTrue(val.json()['valid'])

        rec = self.client.post(
            '/api/v1/licenses/recover/',
            {'device_id': 'NM-M-C0MP-AT00-0001'},
            content_type='application/json',
        )
        self.assertEqual(rec.status_code, 200)
        self.assertTrue(rec.json()['valid'])

        ren = self.client.post(
            '/api/v1/licenses/check-renewal/',
            {'license_id': self.lic.license_uuid, 'device_id': 'NM-M-C0MP-AT00-0001'},
            content_type='application/json',
        )
        self.assertEqual(ren.status_code, 200)
        self.assertTrue(ren.json()['renewed'])

    def test_20_reissue_certificate_increments_revision_and_revokes_previous(self):
        issued = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': 'Reissue Cafe',
                'mobile_number': '9000044444',
                'installation_id': 'NM-M-RE15-54E0-0001',
                'product_code': 'NEXTORA_MINI_POS',
            },
            content_type='application/json',
            **self.admin_headers,
        ).json()
        lic = License.objects.get(license_uuid=issued['license_id'])
        old_cert = LicenseCertificate.objects.get(certificate_uuid=issued['certificate_id'])
        self.assertFalse(old_cert.is_revoked)

        ok, reissued, code = reissue_certificate(lic, installation_id='NM-M-RE15-54E0-0001', actor='Admin')
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertEqual(reissued['license_revision'], 2)

        old_cert.refresh_from_db()
        self.assertTrue(old_cert.is_revoked)
        valid_sig, _ = verify_license_envelope(reissued['entitlement'], _TEST_PUB_B64)
        self.assertTrue(valid_sig)

    def test_21_device_deactivate_new_route_alias(self):
        self.client.post(
            '/api/licensing/activate/',
            {'license_key': self.lic.license_key, 'device_id': 'NM-M-DEAC-71V0-0001'},
            content_type='application/json',
        )
        resp = self.client.post(
            '/api/licensing/device/deactivate/',
            {'license_id': self.lic.license_uuid, 'device_id': 'NM-M-DEAC-71V0-0001'},
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])

    def test_22_customer_portal_download_blocked_without_session(self):
        from apps.licensing.portal_views import CustomerLicencePortalView
        rf = RequestFactory()
        req = rf.get(f'/my-licence/?download={self.lic.license_uuid}')
        SessionMiddleware(lambda r: None).process_request(req)
        req.session.save()
        resp = CustomerLicencePortalView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(self.lic.license_key.encode(), resp.content)
        self.assertIn(b'Manage your licence', resp.content)

    def test_23_central_certificate_cross_project_compatibility(self):
        from apps.licensing.services.licensing_service import export_certificate_file, reissue_certificate
        import json as _json

        resp = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': 'Compat Test Cafe',
                'mobile_number': '9811122233',
                'installation_id': 'NM-M-C0MP-A71B-0001',
                'product_code': 'NEXTORA_MINI_POS',
                'duration_days': 365,
            },
            content_type='application/json',
            **self.admin_headers,
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        env = data['entitlement']
        payload = env['payload']

        # Envelope contract
        self.assertEqual(env['schemaVersion'], 1)
        self.assertEqual(env['algorithm'], 'Ed25519')
        self.assertTrue(env['publicKeyFingerprint'].startswith(env['keyId']))

        # Cross-project payload contract (compatible with v1.2.x, v1.3.1, and Manager v1.4.3)
        self.assertEqual(payload['schemaVersion'], 1)
        self.assertEqual(payload['licenseVersion'], 1)
        self.assertEqual(payload['productCode'], 'NEXTORA_MINI_POS')
        self.assertEqual(payload['planCode'], 'NEXTORA_POS_1_YEAR')
        self.assertEqual(payload['plan'], 'NEXTORA_POS_1_YEAR')
        self.assertEqual(payload['entitlements'], ['ALL'])
        self.assertEqual(payload['features'], ['ALL'])
        self.assertTrue(payload.get('nonce'))
        self.assertEqual(payload['status'], 'ACTIVE')

        # Signature verification
        ok, reason = verify_license_envelope(env, _TEST_PUB_B64)
        self.assertTrue(ok, reason)

        # Byte-for-byte export matches persisted LicenseCertificate
        exported = export_certificate_file(data['license_id'], 'NM-M-C0MP-A71B-0001')
        self.assertIsNotNone(exported)
        fname, raw_json = exported
        self.assertTrue(fname.endswith('.nextora-license'))
        self.assertEqual(raw_json, _json.dumps(env, indent=2))

        # Reissue increments revision while keeping device binding
        lic = License.objects.get(license_uuid=data['license_id'])
        ok_r, reissued, _ = reissue_certificate(lic, 'NM-M-C0MP-A71B-0001', actor='Admin')
        self.assertTrue(ok_r)
        self.assertEqual(reissued['license_revision'], 2)
        self.assertEqual(reissued['entitlement']['payload']['installationId'], 'NM-M-C0MP-A71B-0001')
        ok_sig, _ = verify_license_envelope(reissued['entitlement'], _TEST_PUB_B64)
        self.assertTrue(ok_sig)
