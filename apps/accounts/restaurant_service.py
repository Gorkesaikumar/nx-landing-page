"""
Central Restaurant Profile & Configuration service.
Enforces 1 RestaurantProfile per POSSubscription (no duplicates),
tracks full change history, and associates all RegisteredDevices
with the restaurant profile automatically.
"""
import re
import uuid
from typing import Optional, Tuple

from django.db import transaction
from django.utils import timezone

from .models import (
    AccountAuditLog,
    POSSubscription,
    RegisteredDevice,
    RestaurantProfile,
    RestaurantProfileHistory,
)
from .permissions import ROLE_ANALYTICS, get_device_permissions

GSTIN_RE = re.compile(r'^[0-9A-Z]{15}$')
SAFE_PREFIX_RE = re.compile(r'^[A-Za-z0-9_-]{1,16}$')
SAFE_LOGO_SCHEMES = ('https://', 'http://', '/')


def get_restaurant_for_subscription(sub: Optional[POSSubscription]) -> Optional[RestaurantProfile]:
    if not sub:
        return None
    return RestaurantProfile.objects.filter(subscription=sub).first()


def serialize_restaurant_profile(
    profile: Optional[RestaurantProfile],
    sub: Optional[POSSubscription] = None,
    device: Optional[RegisteredDevice] = None,
) -> dict:
    now = timezone.now()
    eff_status = sub.effective_status if sub else 'NONE'
    role = device.device_role if device else ROLE_ANALYTICS
    perms = get_device_permissions(role)
    pv = device.permission_version if device else 1

    if not profile:
        return {
            'exists': False,
            'restaurant_id': None,
            'restaurant_name': None,
            'owner_name': '',
            'phone_number': '',
            'address': '',
            'city': '',
            'state': '',
            'pincode': '',
            'gstin': '',
            'fssai': '',
            'restaurant_logo': '',
            'currency': 'INR',
            'timezone': 'Asia/Kolkata',
            'receipt_configuration': {},
            'tax_configuration': {},
            'invoice_prefix': 'NX',
            'profile_version': 0,
            'last_synced_at': None,
            'subscription_status': eff_status,
            'device_role': role,
            'device_permissions': perms,
            'permission_version': pv,
            'server_time': now.isoformat(),
        }

    return {
        'exists': True,
        'id': profile.restaurant_uuid,
        'restaurant_id': profile.restaurant_uuid,
        'restaurant_name': profile.restaurant_name,
        'owner_name': profile.owner_name,
        'phone_number': profile.phone_number,
        'address': profile.address,
        'city': profile.city,
        'state': profile.state,
        'pincode': profile.pincode,
        'gstin': profile.gstin,
        'fssai': profile.fssai,
        'restaurant_logo': profile.restaurant_logo,
        'currency': profile.currency or 'INR',
        'timezone': profile.timezone or 'Asia/Kolkata',
        'receipt_configuration': profile.receipt_configuration or {},
        'tax_configuration': profile.tax_configuration or {},
        'invoice_prefix': profile.invoice_prefix or 'NX',
        'profile_version': profile.profile_version,
        'last_synced_at': profile.last_synced_at.isoformat() if profile.last_synced_at else None,
        'created_at': profile.created_at.isoformat(),
        'updated_at': profile.updated_at.isoformat(),
        'subscription_status': eff_status,
        'device_role': role,
        'device_permissions': perms,
        'permission_version': pv,
        'server_time': now.isoformat(),
    }


def _clean_dict_config(val, default: dict) -> dict:
    if isinstance(val, dict):
        return {str(k)[:64]: v for k, v in val.items() if k is not None}
    return default


def _validate_profile_fields(data: dict, is_create: bool = True) -> Tuple[bool, dict, str]:
    cleaned: dict = {}

    if is_create or 'restaurant_name' in data:
        name = str(data.get('restaurant_name') or '').strip()
        if not name:
            return False, {}, 'restaurant_name is required.'
        if len(name) > 200:
            return False, {}, 'restaurant_name must be 200 characters or fewer.'
        cleaned['restaurant_name'] = name

    for key, max_len in (
        ('owner_name', 200),
        ('phone_number', 32),
        ('address', 1000),
        ('city', 120),
        ('state', 120),
        ('pincode', 20),
        ('fssai', 32),
        ('currency', 8),
        ('timezone', 64),
    ):
        if key in data:
            val = str(data.get(key) or '').strip()
            if len(val) > max_len:
                return False, {}, f'{key} must be {max_len} characters or fewer.'
            cleaned[key] = val

    if 'gstin' in data:
        gstin = str(data.get('gstin') or '').strip().upper()
        if gstin and not GSTIN_RE.match(gstin):
            return False, {}, 'gstin must be a valid 15-character alphanumeric GSTIN.'
        cleaned['gstin'] = gstin

    if 'invoice_prefix' in data:
        prefix = str(data.get('invoice_prefix') or 'NX').strip().upper()
        if not SAFE_PREFIX_RE.match(prefix):
            return False, {}, 'invoice_prefix must be 1-16 alphanumeric characters, underscores, or hyphens.'
        cleaned['invoice_prefix'] = prefix

    if 'restaurant_logo' in data:
        logo = str(data.get('restaurant_logo') or '').strip()
        if logo and (len(logo) > 512 or not logo.startswith(SAFE_LOGO_SCHEMES)):
            return False, {}, 'restaurant_logo must be a valid http(s) URL or relative path.'
        cleaned['restaurant_logo'] = logo

    if 'receipt_configuration' in data:
        if not isinstance(data.get('receipt_configuration'), dict):
            return False, {}, 'receipt_configuration must be a JSON object.'
        cleaned['receipt_configuration'] = _clean_dict_config(data.get('receipt_configuration'), {})

    if 'tax_configuration' in data:
        if not isinstance(data.get('tax_configuration'), dict):
            return False, {}, 'tax_configuration must be a JSON object.'
        tax_cfg = _clean_dict_config(data.get('tax_configuration'), {})
        if 'default_tax_rate' in tax_cfg:
            try:
                rate = float(tax_cfg['default_tax_rate'])
                if rate < 0 or rate > 100:
                    return False, {}, 'default_tax_rate must be between 0 and 100.'
                tax_cfg['default_tax_rate'] = rate
            except (TypeError, ValueError):
                return False, {}, 'default_tax_rate must be a valid number.'
        cleaned['tax_configuration'] = tax_cfg

    if 'currency' in cleaned and not cleaned['currency']:
        cleaned['currency'] = 'INR'
    if 'timezone' in cleaned and not cleaned['timezone']:
        cleaned['timezone'] = 'Asia/Kolkata'

    return True, cleaned, ''


def create_restaurant_profile(
    user,
    sub: POSSubscription,
    data: dict,
    device: Optional[RegisteredDevice] = None,
    ip_address: str = '',
) -> Tuple[bool, dict, int]:
    ok, cleaned, err = _validate_profile_fields(data, is_create=True)
    if not ok:
        return False, {'success': False, 'code': 'VALIDATION_ERROR', 'error': err}, 400

    with transaction.atomic():
        locked_sub = POSSubscription.objects.select_for_update().get(pk=sub.pk)
        existing = RestaurantProfile.objects.filter(subscription=locked_sub).first()
        if existing:
            return False, {
                'success': False,
                'code': 'RESTAURANT_ALREADY_EXISTS',
                'error': 'A restaurant profile already exists for this subscription.',
                **serialize_restaurant_profile(existing, locked_sub, device),
            }, 409

        profile = RestaurantProfile.objects.create(
            restaurant_uuid=str(uuid.uuid4()),
            customer=locked_sub.customer,
            subscription=locked_sub,
            restaurant_name=cleaned['restaurant_name'],
            owner_name=cleaned.get('owner_name', ''),
            phone_number=cleaned.get('phone_number', ''),
            address=cleaned.get('address', ''),
            city=cleaned.get('city', ''),
            state=cleaned.get('state', ''),
            pincode=cleaned.get('pincode', ''),
            gstin=cleaned.get('gstin', ''),
            fssai=cleaned.get('fssai', ''),
            restaurant_logo=cleaned.get('restaurant_logo', ''),
            currency=cleaned.get('currency', 'INR'),
            timezone=cleaned.get('timezone', 'Asia/Kolkata'),
            receipt_configuration=cleaned.get('receipt_configuration', {}),
            tax_configuration=cleaned.get('tax_configuration', {}),
            invoice_prefix=cleaned.get('invoice_prefix', 'NX'),
            profile_version=1,
        )

        # Link all registered devices on this subscription to the central restaurant profile
        RegisteredDevice.objects.filter(subscription=locked_sub, restaurant__isnull=True).update(
            restaurant=profile,
        )

        RestaurantProfileHistory.objects.create(
            restaurant=profile,
            version=1,
            changed_by=user,
            changed_by_device=device,
            actor_label=user.username,
            changes={'created': cleaned},
        )
        AccountAuditLog.objects.create(
            user=user,
            event_type='RESTAURANT_PROFILE_CREATED',
            actor=user.username,
            ip_address=ip_address or None,
            installation_id=device.installation_id if device else '',
            metadata={'restaurant_id': profile.restaurant_uuid, 'restaurant_name': profile.restaurant_name},
        )

    return True, {'success': True, **serialize_restaurant_profile(profile, sub, device)}, 201


def update_restaurant_profile(
    user,
    sub: POSSubscription,
    data: dict,
    device: Optional[RegisteredDevice] = None,
    ip_address: str = '',
) -> Tuple[bool, dict, int]:
    ok, cleaned, err = _validate_profile_fields(data, is_create=False)
    if not ok:
        return False, {'success': False, 'code': 'VALIDATION_ERROR', 'error': err}, 400
    if not cleaned:
        return False, {'success': False, 'code': 'VALIDATION_ERROR', 'error': 'No updatable fields provided.'}, 400

    with transaction.atomic():
        locked_sub = POSSubscription.objects.select_for_update().get(pk=sub.pk)
        profile = RestaurantProfile.objects.select_for_update().filter(subscription=locked_sub).first()
        if not profile:
            return False, {
                'success': False,
                'code': 'RESTAURANT_NOT_FOUND',
                'error': 'Restaurant profile does not exist yet. Create it with POST first.',
            }, 404

        diff = {}
        for field, new_val in cleaned.items():
            old_val = getattr(profile, field)
            if old_val != new_val:
                diff[field] = {'from': old_val, 'to': new_val}
                setattr(profile, field, new_val)

        if diff:
            profile.profile_version += 1
            profile.save()
            RestaurantProfileHistory.objects.create(
                restaurant=profile,
                version=profile.profile_version,
                changed_by=user,
                changed_by_device=device,
                actor_label=user.username,
                changes=diff,
            )
            AccountAuditLog.objects.create(
                user=user,
                event_type='RESTAURANT_PROFILE_UPDATED',
                actor=user.username,
                ip_address=ip_address or None,
                installation_id=device.installation_id if device else '',
                metadata={
                    'restaurant_id': profile.restaurant_uuid,
                    'version': profile.profile_version,
                    'fields': list(diff.keys()),
                },
            )

    return True, {'success': True, **serialize_restaurant_profile(profile, sub, device)}, 200
