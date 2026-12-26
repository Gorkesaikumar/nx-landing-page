import base64
import hashlib
from datetime import timedelta

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from apps.licensing.models import (
    DeviceActivation,
    DeviceCredential,
    DeviceRecoveryChallenge,
    License,
    LicenseRecoveryHistory,
)
from apps.licensing.services.device_credential_service import (
    compute_public_key_fingerprint,
    register_device_credential,
    revoke_device_credential,
)
from apps.licensing.services.signing_service import verify_license_envelope
from apps.orders.models import Customer

_TEST_PRIV = Ed25519PrivateKey.generate()
_TEST_PRIV_B64 = base64.b64encode(
    _TEST_PRIV.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
).decode('ascii')
_TEST_PUB_B64 = base64.b64encode(
    _TEST_PRIV.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
).decode('ascii')


def _make_device_keypair():
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_der = priv.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    pub_b64 = base64.b64encode(pub_der).decode('ascii')
    fp = hashlib.sha256(pub_der).hexdigest()
    return priv, pub_b64, fp


def _sign_ecdsa(priv, message: str) -> str:
    sig = priv.sign(message.encode('utf-8'), ec.ECDSA(hashes.SHA256()))
    return base64.b64encode(sig).decode('ascii')


@override_settings(
    LICENSING_ED25519_PRIVATE_KEY_B64=_TEST_PRIV_B64,
    LICENSING_ADMIN_API_TOKEN='test-admin-token-xyz',
    LICENSING_OTP_PROVIDER='console',
    DEBUG=True,
)
class DeviceCredentialSyncSecurityTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.customer = Customer.objects.create(
            full_name='Sync Test Cafe',
            mobile_number='9812345678',
            email='sync@example.com',
        )
        self.device_id = 'NM-M-57C0-DE12-AB34'
        self.priv, self.pub_b64, self.fp = _make_device_keypair()

        # Activate a licence and register the device credential
        resp = self.client.post(
            '/api/v1/licensing/admin/licenses/issue/',
            {
                'full_name': self.customer.full_name,
                'mobile_number': self.customer.mobile_number,
                'installation_id': self.device_id,
                'product_code': 'NEXTORA_MINI_POS',
                'duration_days': 365,
            },
            content_type='application/json',
            HTTP_AUTHORIZATION='Bearer test-admin-token-xyz',
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.lic = License.objects.get(license_uuid=data['license_id'])
        self.act = DeviceActivation.objects.get(license=self.lic, installation_id=self.device_id, status='ACTIVE')
        ok, _, _ = register_device_credential(self.lic, self.act, self.pub_b64)
        self.assertTrue(ok)

    def _get_challenge(self, device_id=None, fp=None, product_code='NEXTORA_MINI_POS'):
        return self.client.post(
            '/api/v1/licensing/sync/challenge/',
            {
                'installation_id': device_id if device_id is not None else self.device_id,
                'public_key_fingerprint': fp if fp is not None else self.fp,
                'product_code': product_code,
            },
            content_type='application/json',
        )

    def test_registered_device_sync_succeeds_without_otp(self):
        ch_resp = self._get_challenge()
        self.assertEqual(ch_resp.status_code, 200)
        ch = ch_resp.json()
        sig = _sign_ecdsa(self.priv, ch['challenge_message'])

        ver_resp = self.client.post(
            '/api/v1/licensing/sync/verify/',
            {
                'challenge_id': ch['challenge_id'],
                'nonce': ch['nonce'],
                'installation_id': self.device_id,
                'signature': sig,
                'product_code': 'NEXTORA_MINI_POS',
                'idempotency_key': 'idem-sync-1',
            },
            content_type='application/json',
        )
        self.assertEqual(ver_resp.status_code, 200)
        payload = ver_resp.json()
        self.assertTrue(payload['success'])
        ok, reason = verify_license_envelope(payload['entitlement'], _TEST_PUB_B64)
        self.assertTrue(ok, reason)
        self.assertTrue(
            LicenseRecoveryHistory.objects.filter(
                license=self.lic,
                recovery_method='DEVICE_CRYPTO_SYNC',
                recovery_status='SUCCESS',
            ).exists()
        )

        # Duplicate request with same idempotency_key returns cleanly without re-signing
        dup = self.client.post(
            '/api/v1/licensing/sync/verify/',
            {
                'challenge_id': ch['challenge_id'],
                'nonce': ch['nonce'],
                'installation_id': self.device_id,
                'signature': sig,
                'product_code': 'NEXTORA_MINI_POS',
                'idempotency_key': 'idem-sync-1',
            },
            content_type='application/json',
        )
        self.assertEqual(dup.status_code, 200)
        self.assertTrue(dup.json().get('idempotent_replay'))

    def test_replayed_challenge_with_new_idempotency_key_rejected(self):
        ch = self._get_challenge().json()
        sig = _sign_ecdsa(self.priv, ch['challenge_message'])
        first = self.client.post(
            '/api/v1/licensing/sync/verify/',
            {'challenge_id': ch['challenge_id'], 'nonce': ch['nonce'], 'installation_id': self.device_id, 'signature': sig, 'idempotency_key': 'k1'},
            content_type='application/json',
        )
        self.assertEqual(first.status_code, 200)
        replay = self.client.post(
            '/api/v1/licensing/sync/verify/',
            {'challenge_id': ch['challenge_id'], 'nonce': ch['nonce'], 'installation_id': self.device_id, 'signature': sig, 'idempotency_key': 'k2'},
            content_type='application/json',
        )
        self.assertEqual(replay.status_code, 409)
        self.assertEqual(replay.json()['code'], 'CHALLENGE_REPLAYED')

    def test_expired_challenge_rejected(self):
        ch = self._get_challenge().json()
        DeviceRecoveryChallenge.objects.filter(challenge_uuid=ch['challenge_id']).update(
            expires_at=timezone.now() - timedelta(seconds=5)
        )
        sig = _sign_ecdsa(self.priv, ch['challenge_message'])
        resp = self.client.post(
            '/api/v1/licensing/sync/verify/',
            {'challenge_id': ch['challenge_id'], 'nonce': ch['nonce'], 'installation_id': self.device_id, 'signature': sig},
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'CHALLENGE_EXPIRED')

    def test_tampered_challenge_signature_rejected(self):
        ch = self._get_challenge().json()
        wrong_priv, _, _ = _make_device_keypair()
        bad_sig = _sign_ecdsa(wrong_priv, ch['challenge_message'])
        resp = self.client.post(
            '/api/v1/licensing/sync/verify/',
            {'challenge_id': ch['challenge_id'], 'nonce': ch['nonce'], 'installation_id': self.device_id, 'signature': bad_sig},
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'INVALID_PROOF')

    def test_reinstalled_lost_credential_and_unknown_device_return_uniform_safe_error(self):
        # Same installation ID, NEW Keystore key (simulates app reinstall)
        _, _, new_fp = _make_device_keypair()
        r_reinstall = self._get_challenge(device_id=self.device_id, fp=new_fp)
        # Completely unknown device
        r_unknown = self._get_challenge(device_id='NM-M-9999-8888-7777', fp=new_fp)
        self.assertEqual(r_reinstall.status_code, 403)
        self.assertEqual(r_unknown.status_code, 403)
        self.assertEqual(r_reinstall.json(), r_unknown.json())
        self.assertEqual(r_reinstall.json()['code'], 'RECOVERY_VERIFICATION_REQUIRED')

    def test_revoked_device_credential_blocked(self):
        cred = DeviceCredential.objects.get(license=self.lic, status='ACTIVE')
        revoke_device_credential(cred, reason='Test revoke', actor='Admin')
        resp = self._get_challenge()
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['code'], 'RECOVERY_VERIFICATION_REQUIRED')

    def test_expired_and_revoked_licence_and_wrong_product_blocked(self):
        # Wrong product
        wp = self._get_challenge(product_code='NEXTORA_DESKTOP')
        self.assertEqual(wp.status_code, 403)
        self.assertEqual(wp.json()['code'], 'PRODUCT_MISMATCH')

        # Expired licence
        ch1 = self._get_challenge().json()
        self.lic.expires_at = timezone.now() - timedelta(days=1)
        self.lic.save(update_fields=['expires_at'])
        r_exp = self.client.post(
            '/api/v1/licensing/sync/verify/',
            {'challenge_id': ch1['challenge_id'], 'nonce': ch1['nonce'], 'installation_id': self.device_id, 'signature': _sign_ecdsa(self.priv, ch1['challenge_message'])},
            content_type='application/json',
        )
        self.assertEqual(r_exp.status_code, 403)
        self.assertEqual(r_exp.json()['code'], 'LICENSE_EXPIRED')

        # Revoked licence
        self.lic.status = 'REVOKED'
        self.lic.expires_at = timezone.now() + timedelta(days=365)
        self.lic.save(update_fields=['status', 'expires_at'])
        ch2 = self._get_challenge().json()
        r_rev = self.client.post(
            '/api/v1/licensing/sync/verify/',
            {'challenge_id': ch2['challenge_id'], 'nonce': ch2['nonce'], 'installation_id': self.device_id, 'signature': _sign_ecdsa(self.priv, ch2['challenge_message'])},
            content_type='application/json',
        )
        self.assertEqual(r_rev.status_code, 403)
        self.assertEqual(r_rev.json()['code'], 'LICENSE_REVOKED')

    def test_credential_registration_requires_ownership_proof(self):
        _, new_pub, new_fp = _make_device_keypair()
        unauth = self.client.post(
            '/api/v1/licensing/device/credential/register/',
            {'installation_id': self.device_id, 'public_key': new_pub},
            content_type='application/json',
        )
        self.assertEqual(unauth.status_code, 401)

        with_key = self.client.post(
            '/api/v1/licensing/device/credential/register/',
            {'installation_id': self.device_id, 'public_key': new_pub, 'license_key': self.lic.license_key},
            content_type='application/json',
        )
        self.assertEqual(with_key.status_code, 201)
        self.assertEqual(compute_public_key_fingerprint(new_pub), new_fp)
