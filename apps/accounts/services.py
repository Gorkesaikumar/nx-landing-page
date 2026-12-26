"""
Business logic for Pure Server-Managed Account Licensing:
- Atomic 3-device enforcement via `select_for_update()`
- Reinstall recovery (replaces previous installation record cleanly without exceeding 3)
- Device challenge / proof-of-possession verification (ECDSA P-256 & Ed25519)
- Device transfer & revocation
- Server-side subscription status & 7-day offline grace policy
"""
import base64
import hashlib
import secrets
import uuid
from datetime import timedelta
from typing import Optional, Tuple

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.licensing.services.device_credential_service import verify_device_signature
from apps.licensing.services.installation_id import normalize_identifier
from .models import (
    AccountAuditLog,
    CustomerProfile,
    DeviceProofChallenge,
    POSSubscription,
    RefreshTokenSession,
    RegisteredDevice,
)

DEFAULT_OFFLINE_GRACE_DAYS = int(getattr(settings, 'ACCOUNT_OFFLINE_GRACE_DAYS', 7))
DEVICE_CHALLENGE_TTL_SECONDS = 300
MAX_FAILED_LOGIN_ATTEMPTS = 5
LOGIN_LOCKOUT_MINUTES = 15


def get_primary_subscription(user, product_code: str = 'NEXTORA_MINI_POS') -> Optional[POSSubscription]:
    """Finds the user's most relevant subscription (prefers ACTIVE, else latest)."""
    qs = POSSubscription.objects.filter(user=user, product_code=product_code)
    profile = getattr(user, 'nextora_profile', None)
    if profile and profile.customer_id:
        qs = POSSubscription.objects.filter(
            product_code=product_code
        ).filter(user=user) | POSSubscription.objects.filter(
            product_code=product_code, customer=profile.customer
        )
        qs = qs.distinct()

    active = qs.filter(status='ACTIVE').order_by('-expires_at', '-created_at').first()
    if active:
        if active.is_expired:
            active.status = 'EXPIRED'
            active.save(update_fields=['status', 'updated_at'])
        return active
    return qs.order_by('-created_at').first()


def build_subscription_status_payload(
    sub: Optional[POSSubscription],
    current_device: Optional[RegisteredDevice] = None,
) -> dict:
    now = timezone.now()
    if not sub:
        return {
            'has_subscription': False,
            'subscription_id': None,
            'product_code': 'NEXTORA_MINI_POS',
            'subscription_status': 'NONE',
            'starts_at': None,
            'expires_at': None,
            'max_devices': 3,
            'active_devices': 0,
            'current_device_status': current_device.status if current_device else 'UNREGISTERED',
            'server_time': now.isoformat(),
            'offline_policy': {
                'allowed': False,
                'grace_days': DEFAULT_OFFLINE_GRACE_DAYS,
                'last_verified_at': now.isoformat(),
            },
        }

    eff_status = sub.effective_status
    if eff_status == 'EXPIRED' and sub.status == 'ACTIVE':
        sub.status = 'EXPIRED'
        sub.save(update_fields=['status', 'updated_at'])

    grace_days = int(sub.offline_grace_days or DEFAULT_OFFLINE_GRACE_DAYS)
    active_count = sub.registered_devices.filter(status='ACTIVE').count()

    return {
        'has_subscription': True,
        'subscription_id': sub.subscription_uuid,
        'product_code': sub.product_code,
        'subscription_status': eff_status,
        'starts_at': sub.starts_at.isoformat() if sub.starts_at else None,
        'expires_at': sub.expires_at.isoformat() if sub.expires_at else None,
        'max_devices': sub.max_devices,
        'active_devices': active_count,
        'current_device_status': current_device.status if current_device else 'UNREGISTERED',
        'server_time': now.isoformat(),
        'offline_policy': {
            'allowed': eff_status == 'ACTIVE',
            'grace_days': grace_days,
            'grace_expires_at': (now + timedelta(days=grace_days)).isoformat() if eff_status == 'ACTIVE' else now.isoformat(),
            'last_verified_at': now.isoformat(),
        },
    }


def _validate_public_key_fp(pub_key_b64: str) -> str:
    if not pub_key_b64:
        return ''
    try:
        der = base64.b64decode(pub_key_b64.strip(), validate=True)
        return hashlib.sha256(der).hexdigest()
    except Exception:
        return ''


def register_or_replace_device(
    user,
    installation_id: str,
    device_name: str = '',
    platform: str = 'ANDROID',
    app_version: str = '',
    device_public_key: str = '',
    key_algorithm: str = 'ECDSA_P256_SHA256',
    replace_device_uuid: str = '',
    product_code: str = 'NEXTORA_MINI_POS',
    ip_address: str = '',
) -> Tuple[bool, dict, int]:
    """
    Atomically registers a device under strict `max_devices` (default 3) enforcement.
    - Existing ACTIVE installation_id on same subscription: updates metadata / key (reinstall-safe!).
    - Explicit `replace_device_uuid`: atomically marks target REPLACED and registers new device.
    - Otherwise if active_devices >= max_devices: rejects with 409 DEVICE_LIMIT_REACHED.
    """
    norm_install = normalize_identifier(installation_id)
    if not norm_install:
        return False, {'error': 'installation_id is required.', 'code': 'INVALID_REQUEST'}, 400

    with transaction.atomic():
        sub = get_primary_subscription(user, product_code=product_code)
        if not sub:
            return False, {
                'error': 'No Nextora POS subscription is associated with this account.',
                'code': 'NO_SUBSCRIPTION',
            }, 403

        # Row-level lock to serialize concurrent device registrations
        sub = POSSubscription.objects.select_for_update().get(pk=sub.pk)
        eff_status = sub.effective_status
        if eff_status == 'EXPIRED':
            return False, {
                'error': 'Your subscription has expired. Please renew to register devices.',
                'code': 'SUBSCRIPTION_EXPIRED',
                'subscription_status': 'EXPIRED',
                'expires_at': sub.expires_at.isoformat() if sub.expires_at else None,
            }, 403
        if eff_status != 'ACTIVE':
            return False, {
                'error': f'Your subscription is currently {eff_status.lower()}. Please contact support.',
                'code': f'SUBSCRIPTION_{eff_status}',
                'subscription_status': eff_status,
            }, 403

        now = timezone.now()
        key_fp = _validate_public_key_fp(device_public_key)
        clean_pub_key = device_public_key.strip() if (device_public_key and key_fp) else ''

        # 1. Existing active registration for this exact installation_id (re-login / reinstall recovery)
        existing = RegisteredDevice.objects.filter(
            subscription=sub,
            installation_id=norm_install,
            status='ACTIVE',
        ).first()
        if existing:
            existing.last_seen_at = now
            existing.last_authenticated_at = now
            if device_name:
                existing.device_name = device_name
            if app_version:
                existing.app_version = app_version
            if clean_pub_key and key_fp:
                existing.device_public_key = clean_pub_key
                existing.device_key_fingerprint = key_fp
                existing.key_algorithm = key_algorithm or 'ECDSA_P256_SHA256'
            existing.save()
            AccountAuditLog.objects.create(
                user=user,
                event_type='DEVICE_REPLACED' if clean_pub_key else 'DEVICE_REGISTERED',
                actor=user.username,
                ip_address=ip_address or None,
                installation_id=norm_install,
                metadata={'relogin': True, 'device_uuid': existing.device_uuid},
            )
            return True, {
                'success': True,
                'device': serialize_device(existing),
                'subscription': build_subscription_status_payload(sub, existing),
                'replaced': False,
                'relogin': True,
            }, 200

        # 2. Explicit authenticated device replacement (e.g. from "Manage My Devices" or reinstall flow)
        replaced_old = False
        if replace_device_uuid:
            old_dev = RegisteredDevice.objects.filter(
                subscription=sub,
                device_uuid=replace_device_uuid.strip(),
                status='ACTIVE',
            ).first()
            if not old_dev:
                return False, {
                    'error': 'The device selected for replacement was not found or is already inactive.',
                    'code': 'DEVICE_NOT_FOUND',
                }, 404
            old_dev.status = 'REPLACED'
            old_dev.revoked_at = now
            old_dev.revocation_reason = f'Replaced by {norm_install}'
            old_dev.save(update_fields=['status', 'revoked_at', 'revocation_reason', 'updated_at'])
            RefreshTokenSession.objects.filter(device=old_dev, revoked_at__isnull=True).update(revoked_at=now)
            replaced_old = True
            AccountAuditLog.objects.create(
                user=user,
                event_type='DEVICE_REPLACED',
                actor=user.username,
                ip_address=ip_address or None,
                installation_id=old_dev.installation_id,
                metadata={'replaced_by': norm_install},
            )

        # 3. Strict max_devices enforcement (default 3)
        active_count = RegisteredDevice.objects.filter(subscription=sub, status='ACTIVE').count()
        if active_count >= sub.max_devices:
            AccountAuditLog.objects.create(
                user=user,
                event_type='DEVICE_LIMIT_REJECTED',
                actor=user.username,
                ip_address=ip_address or None,
                installation_id=norm_install,
                metadata={'active_devices': active_count, 'max_devices': sub.max_devices},
            )
            return False, {
                'success': False,
                'code': 'DEVICE_LIMIT_REACHED',
                'error': (
                    f'Your Nextora POS account has reached its maximum of {sub.max_devices} registered devices. '
                    'Remove or transfer an existing device from Manage My Devices to register this one.'
                ),
                'active_devices': active_count,
                'max_devices': sub.max_devices,
            }, 409

        profile = getattr(user, 'nextora_profile', None)
        customer = profile.customer if (profile and profile.customer_id) else sub.customer

        new_dev = RegisteredDevice.objects.create(
            device_uuid=str(uuid.uuid4()),
            customer=customer,
            subscription=sub,
            installation_id=norm_install,
            device_name=device_name or f'{platform} Device',
            platform=(platform or 'ANDROID').upper(),
            app_version=app_version,
            device_public_key=clean_pub_key,
            device_key_fingerprint=key_fp,
            key_algorithm=(key_algorithm or 'ECDSA_P256_SHA256').upper(),
            status='ACTIVE',
            registered_at=now,
            last_seen_at=now,
            last_authenticated_at=now,
        )
        AccountAuditLog.objects.create(
            user=user,
            event_type='DEVICE_REGISTERED',
            actor=user.username,
            ip_address=ip_address or None,
            installation_id=norm_install,
            metadata={'device_uuid': new_dev.device_uuid, 'active_devices': active_count + 1, 'max_devices': sub.max_devices},
        )
        return True, {
            'success': True,
            'device': serialize_device(new_dev),
            'subscription': build_subscription_status_payload(sub, new_dev),
            'replaced': replaced_old,
        }, 201


def revoke_registered_device(
    user,
    device_uuid: str,
    reason: str = 'Removed by customer',
    actor: str = '',
    ip_address: str = '',
    is_admin: bool = False,
) -> Tuple[bool, dict, int]:
    qs = RegisteredDevice.objects.select_related('subscription', 'customer')
    if not is_admin:
        qs = qs.filter(subscription__user=user)
    dev = qs.filter(device_uuid=device_uuid.strip()).first()
    if not dev:
        return False, {'error': 'Device not found.', 'code': 'DEVICE_NOT_FOUND'}, 404

    now = timezone.now()
    with transaction.atomic():
        dev.status = 'REVOKED'
        dev.revoked_at = now
        dev.revocation_reason = reason
        dev.save(update_fields=['status', 'revoked_at', 'revocation_reason', 'updated_at'])
        RefreshTokenSession.objects.filter(device=dev, revoked_at__isnull=True).update(revoked_at=now)
        AccountAuditLog.objects.create(
            user=user if not is_admin else dev.subscription.user,
            event_type='DEVICE_REVOKED',
            actor=actor or user.username,
            ip_address=ip_address or None,
            installation_id=dev.installation_id,
            metadata={'device_uuid': dev.device_uuid, 'reason': reason},
        )
    return True, {'success': True, 'device': serialize_device(dev)}, 200


def issue_device_challenge(user, device: RegisteredDevice) -> DeviceProofChallenge:
    now = timezone.now()
    challenge_uuid = str(uuid.uuid4())
    nonce_b64 = base64.b64encode(secrets.token_bytes(32)).decode('ascii')
    msg = f'NEXTORA_ACCOUNT_DEV_V1|{challenge_uuid}|{nonce_b64}|{device.installation_id}|{user.pk}'
    return DeviceProofChallenge.objects.create(
        challenge_uuid=challenge_uuid,
        user=user,
        device=device,
        nonce_b64=nonce_b64,
        challenge_message=msg,
        expires_at=now + timedelta(seconds=DEVICE_CHALLENGE_TTL_SECONDS),
    )


def verify_device_challenge(user, challenge_id: str, nonce: str, signature_b64: str, ip_address: str = '') -> Tuple[bool, dict, int]:
    with transaction.atomic():
        ch = (
            DeviceProofChallenge.objects.select_for_update()
            .select_related('device')
            .filter(challenge_uuid=challenge_id.strip(), user=user)
            .first()
        )
        if not ch:
            return False, {'error': 'Challenge not found.', 'code': 'CHALLENGE_NOT_FOUND'}, 404
        if ch.is_consumed:
            return False, {'error': 'Challenge already used.', 'code': 'CHALLENGE_REPLAYED'}, 409
        now = timezone.now()
        if now >= ch.expires_at:
            return False, {'error': 'Challenge expired.', 'code': 'CHALLENGE_EXPIRED'}, 403
        if ch.nonce_b64 != nonce.strip():
            return False, {'error': 'Challenge nonce mismatch.', 'code': 'CHALLENGE_MISMATCH'}, 403
        dev = ch.device
        if dev.status != 'ACTIVE' or not dev.device_public_key:
            return False, {'error': 'Device is inactive or has no registered public key.', 'code': 'DEVICE_REVOKED'}, 403
        if not verify_device_signature(dev.device_public_key, dev.key_algorithm, ch.challenge_message, signature_b64):
            AccountAuditLog.objects.create(
                user=user,
                event_type='DEVICE_PROOF_FAILED',
                actor=user.username,
                ip_address=ip_address or None,
                installation_id=dev.installation_id,
            )
            return False, {'error': 'Invalid device signature.', 'code': 'INVALID_PROOF'}, 403
        ch.is_consumed = True
        ch.consumed_at = now
        ch.save(update_fields=['is_consumed', 'consumed_at'])
        dev.last_authenticated_at = now
        dev.last_seen_at = now
        dev.save(update_fields=['last_authenticated_at', 'last_seen_at', 'updated_at'])
        AccountAuditLog.objects.create(
            user=user,
            event_type='DEVICE_VERIFIED',
            actor=user.username,
            ip_address=ip_address or None,
            installation_id=dev.installation_id,
        )
        return True, {'success': True, 'verified': True, 'device': serialize_device(dev)}, 200


def ensure_subscription_for_paid_order(order, actor: str = 'Cashfree Verified') -> Optional[POSSubscription]:
    """
    Idempotently creates or links a server-managed POSSubscription (max 3 devices)
    ONLY when an order is confirmed PAID or fulfilled.
    Never activates subscriptions for PENDING or FAILED orders.
    """
    paid_states = {'PAID', 'PROCESSING', 'PACKED', 'SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED'}
    if not order or (order.status or '').upper() not in paid_states:
        return None

    with transaction.atomic():
        existing = POSSubscription.objects.select_for_update().filter(order=order).first()
        if existing:
            return existing

        profile = CustomerProfile.objects.select_related('user').filter(customer=order.customer).first()
        user = profile.user if profile else None
        now = order.paid_at or timezone.now()
        duration_days = 365
        pkg = getattr(order, 'package', None)
        prod = pkg.product if (pkg and getattr(pkg, 'product_id', None)) else None

        sub = POSSubscription.objects.create(
            customer=order.customer,
            user=user,
            product=prod,
            package=pkg,
            order=order,
            product_code='NEXTORA_MINI_POS',
            starts_at=now,
            expires_at=now + timedelta(days=duration_days),
            status='ACTIVE',
            max_devices=3,
            offline_grace_days=DEFAULT_OFFLINE_GRACE_DAYS,
            notes=f'Auto-created from paid order {order.order_id}',
        )
        AccountAuditLog.objects.create(
            user=user,
            event_type='SUBSCRIPTION_RENEWED',
            actor=actor,
            metadata={
                'order_id': order.order_id,
                'subscription_id': str(sub.subscription_uuid),
                'expires_at': sub.expires_at.isoformat(),
                'max_devices': sub.max_devices,
            },
        )
        return sub


def serialize_device(dev: RegisteredDevice) -> dict:
    return {
        'id': dev.device_uuid,
        'device_uuid': dev.device_uuid,
        'installation_id': dev.installation_id,
        'device_name': dev.device_name,
        'platform': dev.platform,
        'app_version': dev.app_version,
        'key_fingerprint': dev.device_key_fingerprint[:16] if dev.device_key_fingerprint else '',
        'status': dev.status,
        'registered_at': dev.registered_at.isoformat(),
        'last_seen_at': dev.last_seen_at.isoformat(),
        'last_authenticated_at': dev.last_authenticated_at.isoformat(),
        'revoked_at': dev.revoked_at.isoformat() if dev.revoked_at else None,
    }
