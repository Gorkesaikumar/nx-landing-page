"""
Cryptographic device identity & challenge-response recovery service.

Security invariants:
- Stores ONLY public keys (SPKI DER base64) and SHA-256 fingerprints.
- NEVER treats an installation ID alone as proof of ownership.
- Every challenge nonce is CSPRNG-generated (32 bytes), unique, single-use,
  and expires strictly server-side (default 300s / 5 minutes).
- Challenge verification runs atomically inside `transaction.atomic()` with
  `select_for_update()` to eliminate replay and concurrent race conditions.
- Unknown devices receive a uniform, non-enumerating response.
- Existing Central Authority Ed25519 signing identity is strictly preserved.
"""
import base64
import hashlib
import json
import logging
import secrets
import uuid
from datetime import timedelta
from typing import Any, Dict, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.licensing.models import (
    DeviceActivation,
    DeviceCredential,
    DeviceRecoveryChallenge,
    License,
    LicenseEvent,
    LicenseRecoveryHistory,
)
from .installation_id import canonical_product_code, normalize_identifier
from .licensing_service import (
    _check_license_usable,
    _customer_summary,
    _record_event,
    _utc_iso,
    build_signed_certificate,
)
from .signing_service import encode_activation_code

logger = logging.getLogger(__name__)

SUPPORTED_DEVICE_ALGORITHMS = ('ECDSA_P256_SHA256', 'ED25519')
CHALLENGE_TTL_SECONDS = int(getattr(settings, 'LICENSING_DEVICE_CHALLENGE_TTL_SECONDS', 300))
CHALLENGE_RATE_LIMIT_PER_MIN = int(getattr(settings, 'LICENSING_SYNC_RATE_LIMIT_PER_MIN', 20))


def compute_public_key_fingerprint(public_key_spki_b64: str) -> str:
    """Computes SHA-256 hex digest of raw SPKI DER bytes."""
    der_bytes = base64.b64decode(public_key_spki_b64.strip(), validate=True)
    return hashlib.sha256(der_bytes).hexdigest()


def _load_public_key(public_key_spki_b64: str, algorithm: str):
    der_bytes = base64.b64decode(public_key_spki_b64.strip(), validate=True)
    key = serialization.load_der_public_key(der_bytes)
    if algorithm == 'ECDSA_P256_SHA256':
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError('Public key is not an ECDSA P-256 key.')
        return key
    if algorithm == 'ED25519':
        if not isinstance(key, ed25519.Ed25519PublicKey):
            raise ValueError('Public key is not an Ed25519 key.')
        return key
    raise ValueError(f'Unsupported device key algorithm: {algorithm}')


def verify_device_signature(
    public_key_spki_b64: str,
    algorithm: str,
    challenge_message: str,
    signature_b64: str,
) -> bool:
    """Verifies a device's asymmetric signature over `challenge_message`."""
    try:
        key = _load_public_key(public_key_spki_b64, algorithm)
        sig_bytes = base64.b64decode(signature_b64.strip(), validate=True)
        msg_bytes = challenge_message.encode('utf-8')
        if algorithm == 'ECDSA_P256_SHA256':
            key.verify(sig_bytes, msg_bytes, ec.ECDSA(hashes.SHA256()))
        elif algorithm == 'ED25519':
            key.verify(sig_bytes, msg_bytes)
        else:
            return False
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def _build_challenge_message(
    challenge_uuid: str,
    nonce_b64: str,
    installation_id: str,
    product_code: str,
) -> str:
    return f'NEXTORA_DEVICE_PROOF_V1|{challenge_uuid}|{nonce_b64}|{installation_id}|{product_code}'


def _check_rate_limit(scope: str, key: str, limit: int = CHALLENGE_RATE_LIMIT_PER_MIN) -> bool:
    """Simple sliding-minute cache rate limit. Returns True if allowed."""
    if not key:
        return True
    cache_key = f'nextora_lic_rl:{scope}:{hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]}'
    current = cache.get(cache_key)
    if current is None:
        cache.set(cache_key, 1, timeout=60)
        return True
    if current >= limit:
        return False
    try:
        cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, timeout=60)
    return True


def register_device_credential(
    license_obj: License,
    activation: DeviceActivation,
    public_key_spki_b64: str,
    algorithm: str = 'ECDSA_P256_SHA256',
    actor: str = 'Mobile App',
    revoke_prior_for_device: bool = True,
) -> Tuple[bool, Dict[str, Any], int]:
    """
    Associates a device's public key with an authorized licence + active activation.
    MUST only be called AFTER ownership verification (valid license_key activation,
    verified OTP recovery, or authorized admin action).
    """
    norm_alg = (algorithm or 'ECDSA_P256_SHA256').strip().upper()
    if norm_alg not in SUPPORTED_DEVICE_ALGORITHMS:
        return False, {'success': False, 'code': 'UNSUPPORTED_ALGORITHM', 'error': f'Unsupported algorithm: {norm_alg}'}, 400

    clean_key_b64 = (public_key_spki_b64 or '').strip()
    if not clean_key_b64:
        return False, {'success': False, 'code': 'PUBLIC_KEY_REQUIRED', 'error': 'Device public key is required.'}, 400

    try:
        _load_public_key(clean_key_b64, norm_alg)
        fingerprint = compute_public_key_fingerprint(clean_key_b64)
    except (ValueError, TypeError) as exc:
        return False, {'success': False, 'code': 'INVALID_PUBLIC_KEY', 'error': f'Invalid device public key: {exc}'}, 400

    norm_install = normalize_identifier(activation.installation_id)
    now = timezone.now()

    with transaction.atomic():
        if revoke_prior_for_device:
            DeviceCredential.objects.filter(
                license=license_obj,
                installation_id=norm_install,
                status='ACTIVE',
            ).exclude(public_key_fingerprint=fingerprint).update(
                status='REVOKED',
                revoked_at=now,
                revocation_reason='Superseded by newly verified device credential',
            )

        existing = DeviceCredential.objects.filter(
            license=license_obj,
            installation_id=norm_install,
            public_key_fingerprint=fingerprint,
            status='ACTIVE',
        ).first()
        if existing:
            return True, {
                'success': True,
                'credential_id': existing.credential_uuid,
                'fingerprint': existing.public_key_fingerprint,
                'algorithm': existing.algorithm,
                'status': existing.status,
                'already_registered': True,
            }, 200

        cred = DeviceCredential.objects.create(
            credential_uuid=str(uuid.uuid4()),
            license=license_obj,
            activation=activation,
            installation_id=norm_install,
            public_key_spki_b64=clean_key_b64,
            public_key_fingerprint=fingerprint,
            algorithm=norm_alg,
            status='ACTIVE',
            registered_at=now,
        )
        _record_event(
            license_obj,
            'CREDENTIAL_REGISTERED',
            actor=actor,
            installation_id=norm_install,
            metadata={'credential_id': cred.credential_uuid, 'fingerprint': fingerprint[:16], 'algorithm': norm_alg},
        )
        return True, {
            'success': True,
            'credential_id': cred.credential_uuid,
            'fingerprint': cred.public_key_fingerprint,
            'algorithm': cred.algorithm,
            'status': cred.status,
            'already_registered': False,
        }, 201


def revoke_device_credential(
    credential: DeviceCredential,
    reason: str = 'Revoked by administrator',
    actor: str = 'Admin',
) -> DeviceCredential:
    with transaction.atomic():
        now = timezone.now()
        credential.status = 'REVOKED'
        credential.revoked_at = now
        credential.revocation_reason = reason
        credential.save(update_fields=['status', 'revoked_at', 'revocation_reason', 'updated_at'])
        _record_event(
            credential.license,
            'CREDENTIAL_REVOKED',
            actor=actor,
            installation_id=credential.installation_id,
            metadata={'credential_id': credential.credential_uuid, 'fingerprint': credential.public_key_fingerprint[:16], 'reason': reason},
        )
        return credential


def issue_sync_challenge(
    installation_id: str,
    public_key_fingerprint: str,
    product_code: str = 'NEXTORA_MINI_POS',
    ip_address: str = '',
) -> Tuple[bool, Dict[str, Any], int]:
    """
    Case A: Registered active device credential found -> issue short-lived challenge.
    Case B/C: No active credential found (reinstalled app with lost key OR unknown device)
              -> return uniform safe RECOVERY_VERIFICATION_REQUIRED without leaking
                 whether another customer's licence exists.
    """
    norm_install = normalize_identifier(installation_id or '')
    norm_fp = (public_key_fingerprint or '').strip().lower()
    norm_product = canonical_product_code(product_code or 'NEXTORA_MINI_POS')

    if not _check_rate_limit('challenge', f'{ip_address}:{norm_install}'):
        return False, {
            'success': False,
            'code': 'RATE_LIMITED',
            'error': 'Too many sync attempts. Please wait a minute and try again.',
        }, 429

    if not norm_install or not norm_fp or len(norm_fp) < 16:
        return False, {
            'success': False,
            'code': 'RECOVERY_VERIFICATION_REQUIRED',
            'error': 'Device verification is required. Please restore using your registered mobile number (OTP) or enter your licence key.',
        }, 403

    cred = (
        DeviceCredential.objects.select_related('license', 'activation')
        .filter(
            installation_id=norm_install,
            public_key_fingerprint=norm_fp,
            status='ACTIVE',
        )
        .order_by('-registered_at')
        .first()
    )

    if not cred:
        logger.info('SYNC_CHALLENGE_UNREGISTERED: device=%s fp_prefix=%s', norm_install, norm_fp[:12])
        return False, {
            'success': False,
            'code': 'RECOVERY_VERIFICATION_REQUIRED',
            'error': 'Device verification is required. Please restore using your registered mobile number (OTP) or enter your licence key.',
        }, 403

    now = timezone.now()
    cred.last_recovery_attempt_at = now
    cred.save(update_fields=['last_recovery_attempt_at', 'updated_at'])

    if canonical_product_code(cred.license.product_code) != norm_product:
        _record_event(cred.license, 'SYNC_DENIED', actor='Device Sync', installation_id=norm_install, metadata={'reason': 'PRODUCT_MISMATCH'})
        return False, {
            'success': False,
            'code': 'PRODUCT_MISMATCH',
            'error': 'This device credential is not valid for this product.',
        }, 403

    challenge_uuid = str(uuid.uuid4())
    nonce_b64 = base64.b64encode(secrets.token_bytes(32)).decode('ascii')
    challenge_message = _build_challenge_message(challenge_uuid, nonce_b64, norm_install, norm_product)
    expires_at = now + timedelta(seconds=CHALLENGE_TTL_SECONDS)

    challenge = DeviceRecoveryChallenge.objects.create(
        challenge_uuid=challenge_uuid,
        nonce_b64=nonce_b64,
        installation_id=norm_install,
        product_code=norm_product,
        credential=cred,
        purpose='DEVICE_SYNC',
        challenge_message=challenge_message,
        ip_address=ip_address or None,
        expires_at=expires_at,
    )

    return True, {
        'success': True,
        'challenge_id': challenge.challenge_uuid,
        'nonce': challenge.nonce_b64,
        'challenge_message': challenge.challenge_message,
        'algorithm': cred.algorithm,
        'expires_at': _utc_iso(challenge.expires_at),
        'server_time': _utc_iso(now),
    }, 200


def verify_sync_challenge_and_issue(
    challenge_id: str,
    nonce_b64: str,
    installation_id: str,
    signature_b64: str,
    product_code: str = 'NEXTORA_MINI_POS',
    device_name: str = '',
    app_version: str = '',
    idempotency_key: str = '',
    ip_address: str = '',
) -> Tuple[bool, Dict[str, Any], int]:
    """
    Atomically verifies the device proof signature, consumes the single-use nonce,
    validates licence lifecycle + device binding, and returns the Central Authority
    Ed25519-signed `.nextora-license` envelope (NO OTP required for Case A).
    """
    norm_install = normalize_identifier(installation_id or '')
    norm_product = canonical_product_code(product_code or 'NEXTORA_MINI_POS')
    clean_challenge_id = (challenge_id or '').strip()
    clean_nonce = (nonce_b64 or '').strip()
    clean_sig = (signature_b64 or '').strip()
    clean_idem = (idempotency_key or '').strip()[:128]

    if not _check_rate_limit('verify', f'{ip_address}:{norm_install}'):
        return False, {
            'success': False,
            'code': 'RATE_LIMITED',
            'error': 'Too many sync attempts. Please wait a minute and try again.',
        }, 429

    if not clean_challenge_id or not clean_nonce or not norm_install or not clean_sig:
        return False, {
            'success': False,
            'code': 'INVALID_REQUEST',
            'error': 'Missing required verification fields.',
        }, 400

    with transaction.atomic():
        challenge = (
            DeviceRecoveryChallenge.objects.select_for_update()
            .select_related('credential', 'credential__license', 'credential__license__customer', 'credential__activation')
            .filter(challenge_uuid=clean_challenge_id)
            .first()
        )
        if not challenge:
            return False, {
                'success': False,
                'code': 'DEVICE_NOT_AUTHORIZED',
                'error': 'Device verification failed. Please restore using your registered mobile number (OTP).',
            }, 403

        # Idempotent replay for identical completed request
        if challenge.is_consumed and clean_idem and challenge.idempotency_key == clean_idem and challenge.credential:
            lic = challenge.credential.license
            act = DeviceActivation.objects.filter(license=lic, installation_id=norm_install, status='ACTIVE').first()
            if act and act.certificate_json:
                envelope = json.loads(act.certificate_json)
                return True, {
                    'success': True,
                    'valid': True,
                    'status': lic.status,
                    'license_id': lic.license_uuid,
                    'license_revision': lic.license_revision,
                    'expires_at': _utc_iso(lic.expires_at),
                    'server_time': _utc_iso(timezone.now()),
                    'entitlement': envelope,
                    'activation_code': encode_activation_code(envelope),
                    'customer': _customer_summary(lic),
                    'idempotent_replay': True,
                }, 200

        if challenge.is_consumed:
            if challenge.credential:
                _record_event(
                    challenge.credential.license,
                    'SYNC_DENIED',
                    actor='Device Sync',
                    installation_id=norm_install,
                    metadata={'reason': 'CHALLENGE_REPLAYED', 'challenge_id': clean_challenge_id},
                )
            return False, {
                'success': False,
                'code': 'CHALLENGE_REPLAYED',
                'error': 'Sync challenge has already been used. Please try syncing again.',
            }, 409

        now = timezone.now()
        if now >= challenge.expires_at:
            if challenge.credential:
                _record_event(
                    challenge.credential.license,
                    'SYNC_DENIED',
                    actor='Device Sync',
                    installation_id=norm_install,
                    metadata={'reason': 'CHALLENGE_EXPIRED', 'challenge_id': clean_challenge_id},
                )
            return False, {
                'success': False,
                'code': 'CHALLENGE_EXPIRED',
                'error': 'Sync verification timed out. Please try syncing again.',
            }, 403

        if challenge.nonce_b64 != clean_nonce or challenge.installation_id != norm_install:
            return False, {
                'success': False,
                'code': 'CHALLENGE_MISMATCH',
                'error': 'Device challenge mismatch. Sync rejected.',
            }, 403

        cred = challenge.credential
        if not cred or cred.status != 'ACTIVE':
            return False, {
                'success': False,
                'code': 'DEVICE_REVOKED',
                'error': 'This device credential has been revoked. Please contact support or verify with OTP.',
            }, 403

        lic = cred.license
        if canonical_product_code(lic.product_code) != norm_product:
            _record_event(lic, 'SYNC_DENIED', actor='Device Sync', installation_id=norm_install, metadata={'reason': 'PRODUCT_MISMATCH'})
            return False, {
                'success': False,
                'code': 'PRODUCT_MISMATCH',
                'error': 'This licence is not valid for this product.',
            }, 403

        # Verify asymmetric device proof signature BEFORE consuming as successful
        if not verify_device_signature(cred.public_key_spki_b64, cred.algorithm, challenge.challenge_message, clean_sig):
            cred.last_recovery_attempt_at = now
            cred.save(update_fields=['last_recovery_attempt_at', 'updated_at'])
            LicenseRecoveryHistory.objects.create(
                license=lic,
                customer=lic.customer,
                previous_installation_id=norm_install,
                new_installation_id=norm_install,
                recovery_method='DEVICE_CRYPTO_SYNC',
                recovery_status='DENIED',
                idempotency_key=clean_idem,
                audit_metadata={'reason': 'INVALID_PROOF'},
            )
            _record_event(
                lic,
                'SYNC_DENIED',
                actor='Device Sync',
                installation_id=norm_install,
                metadata={'reason': 'INVALID_PROOF', 'fingerprint': cred.public_key_fingerprint[:16]},
            )
            return False, {
                'success': False,
                'code': 'INVALID_PROOF',
                'error': 'Device cryptographic proof verification failed.',
            }, 403

        # Consume challenge nonce atomically
        challenge.is_consumed = True
        challenge.consumed_at = now
        challenge.idempotency_key = clean_idem
        challenge.save(update_fields=['is_consumed', 'consumed_at', 'idempotency_key'])

        usable, code, msg = _check_license_usable(lic)
        if not usable:
            LicenseRecoveryHistory.objects.create(
                license=lic,
                customer=lic.customer,
                previous_installation_id=norm_install,
                new_installation_id=norm_install,
                recovery_method='DEVICE_CRYPTO_SYNC',
                recovery_status='DENIED',
                idempotency_key=clean_idem,
                audit_metadata={'reason': code},
            )
            return False, {
                'success': False,
                'valid': False,
                'status': lic.status,
                'code': code,
                'error': msg,
                'expires_at': _utc_iso(lic.expires_at),
            }, 403

        activation = DeviceActivation.objects.filter(
            license=lic,
            installation_id=norm_install,
            status='ACTIVE',
        ).first()
        if not activation:
            LicenseRecoveryHistory.objects.create(
                license=lic,
                customer=lic.customer,
                previous_installation_id=norm_install,
                new_installation_id=norm_install,
                recovery_method='DEVICE_CRYPTO_SYNC',
                recovery_status='DENIED',
                idempotency_key=clean_idem,
                audit_metadata={'reason': 'DEVICE_NOT_AUTHORIZED'},
            )
            return False, {
                'success': False,
                'code': 'DEVICE_NOT_AUTHORIZED',
                'error': 'This device is not actively bound to the licence.',
            }, 403

        # Update timestamps & return stored signed Ed25519 certificate (or build if missing)
        cred.last_sync_at = now
        cred.last_recovery_attempt_at = now
        cred.save(update_fields=['last_sync_at', 'last_recovery_attempt_at', 'updated_at'])

        activation.last_seen_at = now
        if device_name:
            activation.device_name = device_name
        if app_version:
            activation.app_version = app_version
        activation.save(update_fields=['last_seen_at', 'device_name', 'app_version', 'updated_at'])

        lic.last_verified_at = now
        lic.save(update_fields=['last_verified_at', 'updated_at'])

        envelope = (
            json.loads(activation.certificate_json)
            if activation.certificate_json
            else build_signed_certificate(lic, activation)
        )

        LicenseRecoveryHistory.objects.create(
            license=lic,
            customer=lic.customer,
            previous_installation_id=norm_install,
            new_installation_id=norm_install,
            recovery_method='DEVICE_CRYPTO_SYNC',
            recovery_status='SUCCESS',
            idempotency_key=clean_idem,
            audit_metadata={
                'credential_id': cred.credential_uuid,
                'fingerprint': cred.public_key_fingerprint[:16],
                'app_version': app_version,
            },
        )
        _record_event(
            lic,
            'RECOVERED',
            actor='Cryptographic Device Sync',
            installation_id=norm_install,
            metadata={'method': 'DEVICE_CRYPTO_SYNC', 'fingerprint': cred.public_key_fingerprint[:16]},
        )

        return True, {
            'success': True,
            'valid': True,
            'status': lic.status,
            'license_id': lic.license_uuid,
            'license_revision': lic.license_revision,
            'expires_at': _utc_iso(lic.expires_at),
            'server_time': _utc_iso(now),
            'entitlement': envelope,
            'activation_code': encode_activation_code(envelope),
            'customer': _customer_summary(lic),
        }, 200
