import json
import logging
import uuid
from datetime import timedelta
from typing import Any, Dict, Optional, Tuple

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.licensing.models import (
    DeviceActivation,
    License,
    LicenseCertificate,
    LicenseEvent,
    LicenseRecoveryHistory,
)
from apps.orders.models import Customer, Order
from .installation_id import (
    canonical_product_code,
    check_installation_product_compatibility,
    classify_device_id,
    normalize_identifier,
)
from .otp_service import normalize_mobile
from .signing_service import (
    canonicalize_json,
    encode_activation_code,
    generate_license_key,
    sign_license_envelope,
)

logger = logging.getLogger(__name__)


def _iso(dt) -> Optional[str]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z') if hasattr(timezone, 'utc') else dt.isoformat()


def _utc_iso(dt) -> Optional[str]:
    if dt is None:
        return None
    from datetime import timezone as dt_tz
    return dt.astimezone(dt_tz.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def _default_grace_days() -> int:
    return int(getattr(settings, 'LICENSING_OFFLINE_GRACE_DAYS', 30))


def _max_replacements_30d() -> int:
    return int(getattr(settings, 'LICENSING_MAX_REPLACEMENTS_PER_30_DAYS', 3))


def suggested_certificate_filename(license_key: str, installation_id: str) -> str:
    clean_key = re_safe = ''.join(ch if ch.isalnum() or ch == '-' else '_' for ch in license_key.upper())
    clean_id = ''.join(ch if ch.isalnum() or ch == '-' else '_' for ch in installation_id.upper())
    return f'NEXTORA_{clean_key}_{clean_id}.nextora-license'


def find_conflicting_active_binding(
    installation_id: str,
    product_code: str,
    exclude_license_id: Optional[int] = None,
) -> Optional[DeviceActivation]:
    """
    Checks whether `installation_id` is already actively bound to another
    active, non-expired, non-revoked licence for the same canonical product.
    """
    norm_id = normalize_identifier(installation_id)
    canon_product = canonical_product_code(product_code)
    now = timezone.now()
    qs = (
        DeviceActivation.objects.select_related('license', 'license__customer')
        .filter(installation_id=norm_id, status='ACTIVE', license__status='ACTIVE')
    )
    if exclude_license_id is not None:
        qs = qs.exclude(license_id=exclude_license_id)

    for act in qs:
        lic = act.license
        if canonical_product_code(lic.product_code) != canon_product:
            continue
        if lic.expires_at and now >= lic.expires_at:
            continue
        return act
    return None


def validate_installation_id_for_issuance(
    installation_id: str,
    product_code: str = 'NEXTORA_MINI_POS',
    exclude_license_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Pre-flight validation for Step 4 of the Desktop Manager / Admin issuance workflow."""
    norm_id = normalize_identifier(installation_id or '')
    if not norm_id:
        return {
            'valid': False,
            'code': 'INSTALLATION_ID_REQUIRED',
            'normalized': '',
            'error': 'Device Installation ID is mandatory to issue a device-bound licence.',
        }

    compat_ok, compat_err = check_installation_product_compatibility(norm_id, product_code)
    if not compat_ok:
        return {
            'valid': False,
            'code': 'INVALID_INSTALLATION_ID',
            'normalized': norm_id,
            'error': compat_err,
        }

    cls = classify_device_id(norm_id)
    conflict = find_conflicting_active_binding(norm_id, product_code, exclude_license_id=exclude_license_id)
    if conflict:
        return {
            'valid': False,
            'code': 'INSTALLATION_ID_ALREADY_BOUND',
            'normalized': norm_id,
            'platform': cls.canonical_platform,
            'error': (
                f'Installation ID {norm_id} is already actively bound to licence '
                f'{conflict.license.license_key} ({conflict.license.customer.full_name}).'
            ),
            'conflicting_license_key': conflict.license.license_key,
            'conflicting_license_id': conflict.license.license_uuid,
            'conflicting_customer': conflict.license.customer.full_name,
        }

    return {
        'valid': True,
        'code': 'ELIGIBLE',
        'normalized': norm_id,
        'platform': cls.canonical_platform or 'unknown',
        'device_format': cls.platform,
    }


def _record_event(license_obj: License, event_type: str, actor: str = 'System', installation_id: str = '', metadata: Optional[Dict] = None):
    LicenseEvent.objects.create(
        license=license_obj,
        event_type=event_type,
        actor=actor,
        installation_id=installation_id or '',
        metadata=metadata or {},
    )


def build_signed_certificate(
    license_obj: License,
    activation: DeviceActivation,
    previous_device_id: Optional[str] = None,
    transfer_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Builds and Ed25519-signs a LicenseEnvelope bound to this exact activation."""
    now = timezone.now()
    payload: Dict[str, Any] = {
        'schemaVersion': 1,
        'licenseVersion': 1,
        'licenseId': str(license_obj.license_uuid),
        'licenseKey': license_obj.license_key,
        'activationId': str(activation.activation_uuid),
        'productCode': license_obj.product_code,
        'productId': license_obj.product_id,
        'planCode': license_obj.plan_code,
        'plan': license_obj.plan_code,
        'licenseType': license_obj.license_type,
        'customerName': license_obj.customer.full_name,
        'installationId': activation.installation_id,
        'status': license_obj.status,
        'issuedAt': _utc_iso(now),
        'activatedAt': _utc_iso(activation.activated_at),
        'originalActivationDate': _utc_iso(license_obj.activated_at or activation.activated_at),
        'expiresAt': _utc_iso(license_obj.expires_at),
        'licenseRevision': int(license_obj.license_revision),
        'offlineGraceDays': int(license_obj.offline_grace_days),
        'features': ['ALL'],
        'entitlements': ['ALL'],
        'nonce': str(uuid.uuid4()),
    }
    if previous_device_id:
        payload['previousDeviceId'] = previous_device_id
    if transfer_id:
        payload['transferId'] = transfer_id

    envelope = sign_license_envelope(payload)
    serialized = json.dumps(envelope, indent=2)
    key_id = envelope.get('keyId', '')
    fingerprint = envelope.get('publicKeyFingerprint', '')

    activation.certificate_json = serialized
    activation.certificate_fingerprint = fingerprint
    activation.license_revision = license_obj.license_revision
    activation.save(update_fields=['certificate_json', 'certificate_fingerprint', 'license_revision', 'updated_at'])

    if license_obj.signing_key_id != key_id:
        license_obj.signing_key_id = key_id
        license_obj.save(update_fields=['signing_key_id', 'updated_at'])

    LicenseCertificate.objects.create(
        certificate_uuid=str(uuid.uuid4()),
        license=license_obj,
        customer=license_obj.customer,
        activation=activation,
        product_id=license_obj.product_code,
        installation_id=activation.installation_id,
        license_type=license_obj.license_type,
        entitlements=envelope['payload'].get('entitlements', ['ALL']),
        license_revision=int(license_obj.license_revision),
        issued_at=now,
        expires_at=license_obj.expires_at,
        signature=envelope['signature'],
        signing_key_id=key_id,
        public_key_fingerprint=fingerprint,
        payload_json=canonicalize_json(envelope['payload']),
        envelope_json=serialized,
    )
    return envelope


def export_certificate_file(license_uuid: str, installation_id: str = '') -> Optional[Tuple[str, str]]:
    """
    Returns (suggested_filename, exact_envelope_json) from the persisted
    LicenseCertificate record without re-signing.
    """
    lic = License.objects.filter(license_uuid=license_uuid).first()
    if not lic:
        return None
    qs = LicenseCertificate.objects.filter(license=lic).order_by('-created_at')
    if installation_id:
        qs = qs.filter(installation_id=normalize_identifier(installation_id))
    cert = qs.first()
    if cert and cert.envelope_json:
        return suggested_certificate_filename(lic.license_key, cert.installation_id), cert.envelope_json
    act_qs = DeviceActivation.objects.filter(license=lic, status='ACTIVE').exclude(certificate_json='')
    if installation_id:
        act_qs = act_qs.filter(installation_id=normalize_identifier(installation_id))
    act = act_qs.first()
    if act and act.certificate_json:
        return suggested_certificate_filename(lic.license_key, act.installation_id), act.certificate_json
    return None


def ensure_license_for_paid_order(order: Order, actor: str = 'Cashfree Verified') -> Optional[License]:
    """
    Idempotently creates a 1-year Nextora POS licence when an order becomes PAID
    (or is in a post-PAID fulfillment state missing a licence).
    Safe to call from both Cashfree webhook, redirect verification, and reconciliation paths.
    """
    paid_statuses = ('PAID', 'PROCESSING', 'PACKED', 'SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED')
    if not order or order.status not in paid_statuses:
        return None

    with transaction.atomic():
        locked_order = Order.objects.select_for_update().filter(pk=order.pk).first()
        if not locked_order or locked_order.status not in paid_statuses:
            return None

        existing = License.objects.filter(order=locked_order).first()
        if existing:
            return existing

        key = generate_license_key('NXMV')
        while License.objects.filter(license_key=key).exists():
            key = generate_license_key('NXMV')

        now = timezone.now()
        lic = License.objects.create(
            license_uuid=str(uuid.uuid4()),
            license_key=key,
            customer=locked_order.customer,
            order=locked_order,
            product_code='NEXTORA_MINI_POS',
            product_id='NEXTORA_MINI_POS',
            plan_code='NEXTORA_POS_1_YEAR',
            license_type='SUBSCRIPTION',
            status='UNUSED',
            max_devices=1,
            license_revision=1,
            offline_grace_days=_default_grace_days(),
            purchase_date=locked_order.paid_at or now,
            expires_at=(locked_order.paid_at or now) + timedelta(days=365),
            source='CASHFREE_ORDER',
            notes=f'Auto-issued from paid order {locked_order.order_id}',
        )
        _record_event(
            lic,
            'GENERATED',
            actor=actor,
            metadata={'order_id': locked_order.order_id, 'amount': str(locked_order.total_amount)},
        )
        return lic


def issue_device_bound_license(
    customer: Customer,
    installation_id: str,
    product_code: str = 'NEXTORA_MINI_POS',
    duration_days: int = 365,
    max_devices: int = 1,
    license_type: str = 'SUBSCRIPTION',
    license_key: Optional[str] = None,
    license_uuid: Optional[str] = None,
    device_name: str = '',
    platform: str = 'ANDROID',
    app_version: str = '',
    source: str = 'CENTRAL_SERVER',
    actor: str = 'Admin',
    notes: str = '',
) -> Tuple[bool, Dict[str, Any], int]:
    """
    SINGLE AUTHORITATIVE issuance path for Desktop Manager & Central Admin Portal.
    Enforces:
      - NO INSTALLATION ID = NO DEVICE-BOUND LICENCE ISSUANCE
      - Valid format & product compatibility
      - No active cross-licence binding conflict for the same product
      - Transactional creation of License + DeviceActivation + LicenseCertificate + LicenseEvent
    """
    norm_product = (product_code or 'NEXTORA_MINI_POS').strip().upper()
    norm_type = (license_type or 'SUBSCRIPTION').strip().upper()
    if norm_type not in ('SUBSCRIPTION', 'PERPETUAL', 'TRIAL', 'COMMERCIAL'):
        return False, {'error': f'Unsupported licence type: {norm_type}', 'code': 'INVALID_LICENSE_TYPE'}, 400

    check = validate_installation_id_for_issuance(installation_id, norm_product)
    if not check['valid']:
        http_status = 409 if check['code'] == 'INSTALLATION_ID_ALREADY_BOUND' else 400
        return False, {'success': False, 'code': check['code'], 'error': check['error'], **check}, http_status

    norm_install = check['normalized']
    inferred_platform = platform or ('DESKTOP' if check.get('platform') == 'desktop' else 'ANDROID')

    with transaction.atomic():
        # Re-check conflict under transaction lock to prevent race conditions
        recheck_conflict = find_conflicting_active_binding(norm_install, norm_product)
        if recheck_conflict:
            return False, {
                'success': False,
                'code': 'INSTALLATION_ID_ALREADY_BOUND',
                'error': (
                    f'Installation ID {norm_install} is already actively bound to licence '
                    f'{recheck_conflict.license.license_key}.'
                ),
            }, 409

        if license_key:
            key = license_key.strip().upper()
            if License.objects.filter(license_key=key).exists():
                return False, {
                    'success': False,
                    'code': 'DUPLICATE_LICENSE_KEY',
                    'error': f'Licence key {key} already exists.',
                }, 409
        else:
            prefix = 'NXMP' if canonical_product_code(norm_product) == 'NEXTORA_DESKTOP' else 'NXMV'
            key = generate_license_key(prefix)
            while License.objects.filter(license_key=key).exists():
                key = generate_license_key(prefix)

        now = timezone.now()
        days = max(1, int(duration_days))
        expires_at = None if norm_type == 'PERPETUAL' else now + timedelta(days=days)
        plan_code = (
            'PERPETUAL'
            if norm_type == 'PERPETUAL'
            else ('TRIAL_30_DAYS' if norm_type == 'TRIAL' and days == 30 else ('NEXTORA_POS_1_YEAR' if days == 365 else f'CUSTOM_{days}D'))
        )

        lic = License.objects.create(
            license_uuid=license_uuid or str(uuid.uuid4()),
            license_key=key,
            customer=customer,
            product_code=canonical_product_code(norm_product),
            product_id=canonical_product_code(norm_product),
            plan_code=plan_code,
            license_type=norm_type,
            status='ACTIVE',
            max_devices=max(1, int(max_devices)),
            license_revision=1,
            offline_grace_days=_default_grace_days(),
            purchase_date=now,
            activated_at=now,
            expires_at=expires_at,
            last_verified_at=now,
            source=source,
            notes=notes,
        )

        activation = DeviceActivation.objects.create(
            activation_uuid=str(uuid.uuid4()),
            license=lic,
            installation_id=norm_install,
            device_id=norm_install,
            device_name=device_name,
            platform=inferred_platform,
            app_version=app_version,
            status='ACTIVE',
            license_revision=1,
            activated_at=now,
            last_seen_at=now,
        )

        envelope = build_signed_certificate(lic, activation)
        cert = LicenseCertificate.objects.filter(activation=activation).order_by('-created_at').first()

        _record_event(
            lic,
            'GENERATED',
            actor=actor,
            installation_id=norm_install,
            metadata={'source': source, 'duration_days': days, 'device_bound': True},
        )
        _record_event(
            lic,
            'CERTIFICATE_ISSUED',
            actor=actor,
            installation_id=norm_install,
            metadata={'certificate_id': cert.certificate_uuid if cert else '', 'key_id': envelope.get('keyId', '')},
        )

        return True, {
            'success': True,
            'license_id': lic.license_uuid,
            'license_key': lic.license_key,
            'product_code': lic.product_code,
            'license_type': lic.license_type,
            'status': lic.status,
            'installation_id': norm_install,
            'activation_id': activation.activation_uuid,
            'certificate_id': cert.certificate_uuid if cert else '',
            'key_id': envelope.get('keyId', ''),
            'max_devices': lic.max_devices,
            'license_revision': lic.license_revision,
            'expires_at': _utc_iso(lic.expires_at),
            'issued_at': _utc_iso(now),
            'entitlement': envelope,
            'activation_code': encode_activation_code(envelope),
            'suggested_file_name': suggested_certificate_filename(lic.license_key, norm_install),
            'customer': _customer_summary(lic),
        }, 201


def issue_manual_license(
    customer: Customer,
    product_code: str = 'NEXTORA_MINI_POS',
    duration_days: int = 365,
    max_devices: int = 1,
    license_type: str = 'SUBSCRIPTION',
    license_key: Optional[str] = None,
    license_uuid: Optional[str] = None,
    source: str = 'CENTRAL_SERVER',
    actor: str = 'Admin',
    notes: str = '',
) -> License:
    """
    Creates an UNUSED order-based entitlement awaiting first device activation.
    Reserved for Cashfree e-commerce / explicitly tagged ORDER_ENTITLEMENT flows.
    Manual device-bound issuance MUST call `issue_device_bound_license()`.
    """
    with transaction.atomic():
        key = (license_key or generate_license_key('NXMV')).strip().upper()
        if License.objects.filter(license_key=key).exists():
            raise ValueError(f'Licence key {key} already exists.')

        now = timezone.now()
        expires_at = None if license_type == 'PERPETUAL' else now + timedelta(days=max(1, int(duration_days)))
        lic = License.objects.create(
            license_uuid=license_uuid or str(uuid.uuid4()),
            license_key=key,
            customer=customer,
            product_code=canonical_product_code(product_code),
            product_id=canonical_product_code(product_code),
            plan_code='NEXTORA_POS_1_YEAR' if duration_days == 365 else f'CUSTOM_{duration_days}D',
            license_type=license_type,
            status='UNUSED',
            max_devices=max(1, int(max_devices)),
            license_revision=1,
            offline_grace_days=_default_grace_days(),
            purchase_date=now,
            expires_at=expires_at,
            source=source,
            notes=notes,
        )
        _record_event(lic, 'GENERATED', actor=actor, metadata={'source': source, 'duration_days': duration_days, 'device_bound': False})
        return lic


def _check_license_usable(lic: License) -> Tuple[bool, str, str]:
    if lic.status == 'REVOKED':
        return False, 'LICENSE_REVOKED', 'This licence has been revoked. Please contact Nextora support.'
    if lic.status == 'SUSPENDED':
        return False, 'LICENSE_SUSPENDED', 'This licence is temporarily suspended. Please contact Nextora support.'
    if lic.is_expired:
        if lic.status != 'EXPIRED':
            lic.status = 'EXPIRED'
            lic.save(update_fields=['status', 'updated_at'])
            _record_event(lic, 'EXPIRED', actor='System')
        return False, 'LICENSE_EXPIRED', 'Your Nextora POS licence has expired. Please renew to continue.'
    return True, '', ''


def _customer_summary(lic: License) -> Dict[str, Any]:
    return {
        'customer_id': lic.customer.id,
        'business_name': lic.customer.full_name,
        'owner_name': lic.customer.full_name,
        'phone': lic.customer.mobile_number,
        'email': lic.customer.email,
    }


def activate_license(
    license_key: str,
    installation_id: str,
    device_name: str = '',
    platform: str = 'ANDROID',
    app_version: str = '',
    actor: str = 'Mobile App',
) -> Tuple[bool, Dict[str, Any], int]:
    clean_key = (license_key or '').strip().upper()
    clean_install = normalize_identifier(installation_id or '')
    if not clean_key or not clean_install:
        return False, {'error': 'license_key and device_id are required.', 'code': 'INVALID_REQUEST'}, 400

    with transaction.atomic():
        lic = License.objects.select_for_update().select_related('customer').filter(license_key=clean_key).first()
        if not lic:
            return False, {'error': 'Invalid licence key.', 'code': 'LICENSE_NOT_FOUND'}, 404

        usable, code, msg = _check_license_usable(lic)
        if not usable:
            return False, {'error': msg, 'code': code, 'status': lic.status}, 403

        compat_ok, compat_err = check_installation_product_compatibility(clean_install, lic.product_code)
        if not compat_ok:
            return False, {'error': compat_err, 'code': 'INVALID_INSTALLATION_ID'}, 400

        other_conflict = find_conflicting_active_binding(clean_install, lic.product_code, exclude_license_id=lic.id)
        if other_conflict:
            return False, {
                'error': (
                    f'This device ({clean_install}) is already actively bound to licence '
                    f'{other_conflict.license.license_key}.'
                ),
                'code': 'INSTALLATION_ID_ALREADY_BOUND',
            }, 409

        existing = DeviceActivation.objects.filter(
            license=lic,
            installation_id=clean_install,
            status='ACTIVE',
        ).first()
        if existing:
            existing.last_seen_at = timezone.now()
            if device_name:
                existing.device_name = device_name
            if app_version:
                existing.app_version = app_version
            existing.save(update_fields=['last_seen_at', 'device_name', 'app_version', 'updated_at'])
            lic.last_verified_at = timezone.now()
            lic.save(update_fields=['last_verified_at', 'updated_at'])
            envelope = build_signed_certificate(lic, existing)
            return True, {
                'success': True,
                'entitlement': envelope,
                'activation_code': encode_activation_code(envelope),
                'customer': _customer_summary(lic),
                'license_id': lic.license_uuid,
                'license_revision': lic.license_revision,
                'expires_at': _utc_iso(lic.expires_at),
                'server_time': _utc_iso(timezone.now()),
                'is_existing': True,
            }, 200

        active_count = DeviceActivation.objects.filter(license=lic, status='ACTIVE').count()
        if active_count >= lic.max_devices:
            return False, {
                'error': f'Device activation limit reached ({active_count}/{lic.max_devices}). Restore or deactivate your previous device first.',
                'code': 'DEVICE_LIMIT_REACHED',
                'active_devices': active_count,
                'max_devices': lic.max_devices,
            }, 409

        now = timezone.now()
        if lic.status == 'UNUSED':
            lic.status = 'ACTIVE'
            lic.activated_at = lic.activated_at or now
        lic.last_verified_at = now
        lic.save(update_fields=['status', 'activated_at', 'last_verified_at', 'updated_at'])

        activation = DeviceActivation.objects.create(
            activation_uuid=str(uuid.uuid4()),
            license=lic,
            installation_id=clean_install,
            device_id=clean_install,
            device_name=device_name,
            platform=platform or 'ANDROID',
            app_version=app_version,
            status='ACTIVE',
            license_revision=lic.license_revision,
            activated_at=now,
            last_seen_at=now,
        )
        envelope = build_signed_certificate(lic, activation)
        _record_event(
            lic,
            'ACTIVATED',
            actor=actor,
            installation_id=clean_install,
            metadata={'device_name': device_name, 'platform': platform, 'app_version': app_version},
        )
        return True, {
            'success': True,
            'entitlement': envelope,
            'activation_code': encode_activation_code(envelope),
            'customer': _customer_summary(lic),
            'license_id': lic.license_uuid,
            'license_revision': lic.license_revision,
            'expires_at': _utc_iso(lic.expires_at),
            'server_time': _utc_iso(now),
            'is_existing': False,
        }, 200


def verify_license(license_id_or_key: str, installation_id: str, client_revision: Optional[int] = None) -> Tuple[bool, Dict[str, Any], int]:
    clean_ref = (license_id_or_key or '').strip()
    clean_install = (installation_id or '').strip()
    if not clean_ref or not clean_install:
        return False, {'valid': False, 'error': 'license_id and device_id are required.', 'reason': 'INVALID_REQUEST'}, 400

    lic = (
        License.objects.select_related('customer')
        .filter(license_uuid=clean_ref)
        .first()
        or License.objects.select_related('customer')
        .filter(license_key=clean_ref.upper())
        .first()
    )
    if not lic:
        return False, {'valid': False, 'status': 'NOT_FOUND', 'reason': 'LICENSE_NOT_FOUND', 'error': 'Licence not found.'}, 404

    usable, code, msg = _check_license_usable(lic)
    if not usable:
        return False, {
            'valid': False,
            'status': lic.status,
            'reason': code,
            'error': msg,
            'expires_at': _utc_iso(lic.expires_at),
            'server_time': _utc_iso(timezone.now()),
        }, 200

    activation = DeviceActivation.objects.filter(
        license=lic,
        installation_id=clean_install,
        status='ACTIVE',
    ).first()
    if not activation:
        return False, {
            'valid': False,
            'status': 'DEVICE_NOT_ACTIVATED',
            'reason': 'DEVICE_MISMATCH',
            'error': 'This device is not actively bound to the licence.',
            'server_time': _utc_iso(timezone.now()),
        }, 200

    now = timezone.now()
    activation.last_seen_at = now
    activation.save(update_fields=['last_seen_at', 'updated_at'])
    lic.last_verified_at = now
    lic.save(update_fields=['last_verified_at', 'updated_at'])

    reissue = client_revision is not None and int(client_revision) < int(lic.license_revision)
    envelope = build_signed_certificate(lic, activation) if (reissue or not activation.certificate_json) else json.loads(activation.certificate_json)
    _record_event(lic, 'VERIFIED', actor='Mobile App', installation_id=clean_install)

    return True, {
        'valid': True,
        'status': lic.status,
        'license_id': lic.license_uuid,
        'license_revision': lic.license_revision,
        'expires_at': _utc_iso(lic.expires_at),
        'server_time': _utc_iso(now),
        'entitlement': envelope,
        'customer': _customer_summary(lic),
    }, 200


def recover_by_device(
    installation_id: str,
    device_name: str = '',
    app_version: str = '',
    idempotency_key: str = '',
) -> Tuple[bool, Dict[str, Any], int]:
    """Automatic reinstall recovery for the SAME device (`NM-M-XXXX-XXXX-XXXX`)."""
    clean_install = (installation_id or '').strip()
    if not clean_install:
        return False, {'valid': False, 'status': 'INVALID_REQUEST', 'error': 'device_id is required.'}, 400

    activation = (
        DeviceActivation.objects.select_related('license', 'license__customer')
        .filter(installation_id=clean_install, status='ACTIVE')
        .order_by('-last_seen_at')
        .first()
    )
    if not activation:
        return False, {
            'valid': False,
            'status': 'NOT_FOUND',
            'reason': 'DEVICE_NOT_FOUND',
            'error': 'No active licence found for this device. Verify your registered mobile number to restore.',
        }, 404

    lic = activation.license
    usable, code, msg = _check_license_usable(lic)
    if not usable:
        LicenseRecoveryHistory.objects.create(
            license=lic,
            customer=lic.customer,
            previous_installation_id=clean_install,
            new_installation_id=clean_install,
            recovery_method='DEVICE_AUTO',
            recovery_status='DENIED',
            idempotency_key=idempotency_key,
            audit_metadata={'reason': code},
        )
        return False, {
            'valid': False,
            'status': lic.status,
            'reason': code,
            'error': msg,
            'expires_at': _utc_iso(lic.expires_at),
        }, 403

    now = timezone.now()
    activation.last_seen_at = now
    if device_name:
        activation.device_name = device_name
    if app_version:
        activation.app_version = app_version
    activation.save(update_fields=['last_seen_at', 'device_name', 'app_version', 'updated_at'])
    lic.last_verified_at = now
    lic.save(update_fields=['last_verified_at', 'updated_at'])

    envelope = build_signed_certificate(lic, activation)
    if not (idempotency_key and LicenseRecoveryHistory.objects.filter(idempotency_key=idempotency_key).exists()):
        LicenseRecoveryHistory.objects.create(
            license=lic,
            customer=lic.customer,
            previous_installation_id=clean_install,
            new_installation_id=clean_install,
            recovery_method='DEVICE_AUTO',
            recovery_status='SUCCESS',
            idempotency_key=idempotency_key,
            audit_metadata={'app_version': app_version},
        )
        _record_event(lic, 'RECOVERED', actor='Auto Device Recovery', installation_id=clean_install)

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


def recover_with_verified_mobile(
    mobile_number: str,
    new_installation_id: str,
    replace_existing: bool = True,
    device_name: str = '',
    platform: str = 'ANDROID',
    app_version: str = '',
    idempotency_key: str = '',
) -> Tuple[bool, Dict[str, Any], int]:
    """
    OTP-authenticated licence recovery.
    Supports reinstall, cleared app data, and phone replacement under device policy.
    """
    mobile = normalize_mobile(mobile_number)
    clean_install = (new_installation_id or '').strip()
    if not clean_install:
        return False, {'success': False, 'valid': False, 'error': 'device_id is required.'}, 400

    with transaction.atomic():
        if idempotency_key:
            prior = LicenseRecoveryHistory.objects.filter(
                idempotency_key=idempotency_key,
                recovery_status='SUCCESS',
            ).select_related('license', 'license__customer').first()
            if prior:
                act = DeviceActivation.objects.filter(
                    license=prior.license,
                    installation_id=clean_install,
                    status='ACTIVE',
                ).first()
                if act:
                    envelope = json.loads(act.certificate_json) if act.certificate_json else build_signed_certificate(prior.license, act)
                    return True, {
                        'success': True,
                        'valid': True,
                        'status': prior.license.status,
                        'license_id': prior.license.license_uuid,
                        'license_revision': prior.license.license_revision,
                        'expires_at': _utc_iso(prior.license.expires_at),
                        'server_time': _utc_iso(timezone.now()),
                        'entitlement': envelope,
                        'customer': _customer_summary(prior.license),
                        'idempotent_replay': True,
                    }, 200

        lic = (
            License.objects.select_for_update()
            .select_related('customer')
            .filter(customer__mobile_number=mobile, product_code='NEXTORA_MINI_POS')
            .order_by('-created_at')
            .first()
        )
        if not lic:
            return False, {
                'success': False,
                'valid': False,
                'status': 'NOT_FOUND',
                'reason': 'LICENSE_NOT_FOUND',
                'error': 'No Nextora POS licence found for this registered mobile number.',
            }, 404

        usable, code, msg = _check_license_usable(lic)
        if not usable:
            LicenseRecoveryHistory.objects.create(
                license=lic,
                customer=lic.customer,
                new_installation_id=clean_install,
                recovery_method='MOBILE_OTP',
                recovery_status='DENIED',
                idempotency_key=idempotency_key,
                audit_metadata={'reason': code},
            )
            return False, {
                'success': False,
                'valid': False,
                'status': lic.status,
                'reason': code,
                'error': msg,
                'expires_at': _utc_iso(lic.expires_at),
            }, 403

        now = timezone.now()
        previous_install_id = ''
        method = 'MOBILE_OTP'

        existing_same = DeviceActivation.objects.filter(
            license=lic,
            installation_id=clean_install,
            status='ACTIVE',
        ).first()
        if existing_same:
            activation = existing_same
            activation.last_seen_at = now
            if device_name:
                activation.device_name = device_name
            if app_version:
                activation.app_version = app_version
            activation.save(update_fields=['last_seen_at', 'device_name', 'app_version', 'updated_at'])
            previous_install_id = clean_install
        else:
            active_bindings = list(DeviceActivation.objects.filter(license=lic, status='ACTIVE').order_by('activated_at'))
            if len(active_bindings) >= lic.max_devices:
                if not replace_existing:
                    LicenseRecoveryHistory.objects.create(
                        license=lic,
                        customer=lic.customer,
                        previous_installation_id=active_bindings[0].installation_id,
                        new_installation_id=clean_install,
                        recovery_method='DEVICE_REPLACEMENT',
                        recovery_status='DENIED',
                        idempotency_key=idempotency_key,
                        audit_metadata={'reason': 'DEVICE_LIMIT_REACHED'},
                    )
                    return False, {
                        'success': False,
                        'valid': False,
                        'status': 'DEVICE_LIMIT_REACHED',
                        'reason': 'DEVICE_LIMIT_REACHED',
                        'error': 'Maximum allowed devices reached. Confirm device replacement to move your licence here.',
                        'active_devices': len(active_bindings),
                        'max_devices': lic.max_devices,
                    }, 409

                # Enforce rolling 30-day device replacement rate limit
                cutoff = now - timedelta(days=30)
                recent_replacements = LicenseRecoveryHistory.objects.filter(
                    license=lic,
                    recovery_method='DEVICE_REPLACEMENT',
                    recovery_status='SUCCESS',
                    created_at__gte=cutoff,
                ).count()
                if recent_replacements >= _max_replacements_30d():
                    LicenseRecoveryHistory.objects.create(
                        license=lic,
                        customer=lic.customer,
                        previous_installation_id=active_bindings[0].installation_id,
                        new_installation_id=clean_install,
                        recovery_method='DEVICE_REPLACEMENT',
                        recovery_status='DENIED',
                        idempotency_key=idempotency_key,
                        audit_metadata={'reason': 'REPLACEMENT_LIMIT_REACHED', 'recent_replacements': recent_replacements},
                    )
                    return False, {
                        'success': False,
                        'valid': False,
                        'status': 'REPLACEMENT_LIMIT_REACHED',
                        'reason': 'REPLACEMENT_LIMIT_REACHED',
                        'error': (
                            f'Maximum device replacements ({_max_replacements_30d()} per 30 days) reached. '
                            'Please contact Nextora support for an authorised transfer.'
                        ),
                    }, 429

                # Replace oldest active device binding
                victim = active_bindings[0]
                previous_install_id = victim.installation_id
                victim.status = 'REPLACED'
                victim.deactivated_at = now
                victim.deactivation_reason = f'Replaced via OTP recovery by {clean_install}'
                victim.save(update_fields=['status', 'deactivated_at', 'deactivation_reason', 'updated_at'])
                LicenseCertificate.objects.filter(activation=victim, is_revoked=False).update(is_revoked=True, revoked_at=now)
                method = 'DEVICE_REPLACEMENT'
                lic.license_revision += 1
                _record_event(
                    lic,
                    'DEVICE_REPLACED',
                    actor='OTP Recovery',
                    installation_id=clean_install,
                    metadata={'previous_installation_id': previous_install_id},
                )

            if lic.status == 'UNUSED':
                lic.status = 'ACTIVE'
                lic.activated_at = lic.activated_at or now
            lic.last_verified_at = now
            lic.save(update_fields=['status', 'activated_at', 'last_verified_at', 'license_revision', 'updated_at'])

            activation = DeviceActivation.objects.create(
                activation_uuid=str(uuid.uuid4()),
                license=lic,
                installation_id=clean_install,
                device_id=clean_install,
                device_name=device_name,
                platform=platform or 'ANDROID',
                app_version=app_version,
                status='ACTIVE',
                license_revision=lic.license_revision,
                activated_at=now,
                last_seen_at=now,
            )

        transfer_id = str(uuid.uuid4()) if method == 'DEVICE_REPLACEMENT' else None
        envelope = build_signed_certificate(
            lic,
            activation,
            previous_device_id=previous_install_id if method == 'DEVICE_REPLACEMENT' else None,
            transfer_id=transfer_id,
        )

        LicenseRecoveryHistory.objects.create(
            license=lic,
            customer=lic.customer,
            previous_installation_id=previous_install_id,
            new_installation_id=clean_install,
            recovery_method=method,
            recovery_status='SUCCESS',
            idempotency_key=idempotency_key,
            audit_metadata={'device_name': device_name, 'app_version': app_version},
        )
        _record_event(
            lic,
            'RECOVERED',
            actor='OTP Recovery',
            installation_id=clean_install,
            metadata={'method': method, 'previous_installation_id': previous_install_id},
        )

        return True, {
            'success': True,
            'valid': True,
            'status': lic.status,
            'license_id': lic.license_uuid,
            'license_revision': lic.license_revision,
            'expires_at': _utc_iso(lic.expires_at),
            'server_time': _utc_iso(now),
            'replaced_previous_device': method == 'DEVICE_REPLACEMENT',
            'entitlement': envelope,
            'activation_code': encode_activation_code(envelope),
            'customer': _customer_summary(lic),
        }, 200


def renew_license(lic: License, duration_days: int = 365, actor: str = 'Admin', notes: str = '') -> License:
    with transaction.atomic():
        now = timezone.now()
        base = lic.expires_at if (lic.expires_at and lic.expires_at > now) else now
        lic.expires_at = base + timedelta(days=max(1, int(duration_days)))
        lic.last_renewed_at = now
        lic.license_revision += 1
        if lic.status == 'EXPIRED':
            lic.status = 'ACTIVE' if lic.active_device_count > 0 else 'UNUSED'
        lic.save(update_fields=['expires_at', 'last_renewed_at', 'license_revision', 'status', 'updated_at'])
        _record_event(
            lic,
            'RENEWED',
            actor=actor,
            metadata={'duration_days': duration_days, 'new_expiry': _utc_iso(lic.expires_at), 'notes': notes},
        )
        return lic


def revoke_license(lic: License, reason: str = 'Revoked by administrator', actor: str = 'Admin') -> License:
    with transaction.atomic():
        now = timezone.now()
        lic.status = 'REVOKED'
        lic.revoked_at = now
        lic.revocation_reason = reason
        lic.license_revision += 1
        lic.save(update_fields=['status', 'revoked_at', 'revocation_reason', 'license_revision', 'updated_at'])
        DeviceActivation.objects.filter(license=lic, status='ACTIVE').update(
            status='REVOKED',
            deactivated_at=now,
            deactivation_reason=reason,
        )
        LicenseCertificate.objects.filter(license=lic, is_revoked=False).update(
            is_revoked=True,
            revoked_at=now,
        )
        _record_event(lic, 'REVOKED', actor=actor, metadata={'reason': reason})
        return lic


def deactivate_device(lic: License, installation_id: str, reason: str = 'Deactivated', actor: str = 'Admin') -> bool:
    with transaction.atomic():
        now = timezone.now()
        updated = DeviceActivation.objects.filter(
            license=lic,
            installation_id=installation_id,
            status='ACTIVE',
        ).update(
            status='DEACTIVATED',
            deactivated_at=now,
            deactivation_reason=reason,
        )
        if updated:
            lic.license_revision += 1
            lic.save(update_fields=['license_revision', 'updated_at'])
            _record_event(lic, 'DEVICE_DEACTIVATED', actor=actor, installation_id=installation_id, metadata={'reason': reason})
            return True
        return False


def reissue_certificate(lic: License, installation_id: str = '', actor: str = 'Admin') -> Tuple[bool, Dict[str, Any], int]:
    """
    Re-signs a fresh Ed25519 certificate for an active bound device,
    revoking prior stored certificate records and incrementing license_revision.
    """
    usable, code, msg = _check_license_usable(lic)
    if not usable:
        return False, {'success': False, 'code': code, 'error': msg}, 403

    with transaction.atomic():
        qs = DeviceActivation.objects.filter(license=lic, status='ACTIVE').order_by('-last_seen_at')
        if installation_id:
            qs = qs.filter(installation_id=normalize_identifier(installation_id))
        activation = qs.first()
        if not activation:
            return False, {
                'success': False,
                'code': 'NO_ACTIVE_DEVICE',
                'error': 'No active bound device found to reissue a certificate for.',
            }, 404

        now = timezone.now()
        lic.license_revision += 1
        lic.save(update_fields=['license_revision', 'updated_at'])
        LicenseCertificate.objects.filter(activation=activation, is_revoked=False).update(
            is_revoked=True,
            revoked_at=now,
        )
        envelope = build_signed_certificate(lic, activation)
        _record_event(
            lic,
            'CERTIFICATE_ISSUED',
            actor=actor,
            installation_id=activation.installation_id,
            metadata={'reissue': True, 'license_revision': lic.license_revision, 'key_id': envelope.get('keyId', '')},
        )
        return True, {
            'success': True,
            'license_id': lic.license_uuid,
            'license_key': lic.license_key,
            'installation_id': activation.installation_id,
            'license_revision': lic.license_revision,
            'key_id': envelope.get('keyId', ''),
            'entitlement': envelope,
            'activation_code': encode_activation_code(envelope),
            'suggested_file_name': suggested_certificate_filename(lic.license_key, activation.installation_id),
        }, 200
