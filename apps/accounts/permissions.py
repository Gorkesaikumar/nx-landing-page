"""
Central role-based permission policies and DRF permission classes
for Nextora POS three-device management:
  - Maximum 3 active devices per subscription
  - 0 or 1 active BILLING_DEVICE (full POS operations + event sync)
  - Remaining active devices are ANALYTICS_DEVICE (strictly read-only)
"""
from rest_framework import permissions

from .models import POSSubscription, RegisteredDevice

ROLE_BILLING = 'BILLING_DEVICE'
ROLE_ANALYTICS = 'ANALYTICS_DEVICE'
VALID_DEVICE_ROLES = {ROLE_BILLING, ROLE_ANALYTICS}

ROLE_PERMISSIONS = {
    ROLE_BILLING: {
        'can_bill': True,
        'can_edit_bills': True,
        'can_delete_bills': True,
        'can_process_payments': True,
        'can_manage_products': True,
        'can_manage_inventory': True,
        'can_manage_stock': True,
        'can_manage_expenses': True,
        'can_manage_settings': True,
        'can_manage_tax': True,
        'can_manage_kot': True,
        'can_print_receipts': True,
        'can_sync_events': True,
        'can_reset_data': True,
        'can_view_analytics': True,
        'can_view_reports': True,
        'read_only': False,
    },
    ROLE_ANALYTICS: {
        'can_bill': False,
        'can_edit_bills': False,
        'can_delete_bills': False,
        'can_process_payments': False,
        'can_manage_products': False,
        'can_manage_inventory': False,
        'can_manage_stock': False,
        'can_manage_expenses': False,
        'can_manage_settings': False,
        'can_manage_tax': False,
        'can_manage_kot': False,
        'can_print_receipts': False,
        'can_sync_events': False,
        'can_reset_data': False,
        'can_view_analytics': True,
        'can_view_reports': True,
        'read_only': True,
    },
}


def get_device_permissions(role: str | None) -> dict:
    """Returns a copy of authoritative capability flags for the given server role."""
    normalized = (role or ROLE_ANALYTICS).upper()
    if normalized not in ROLE_PERMISSIONS:
        normalized = ROLE_ANALYTICS
    return dict(ROLE_PERMISSIONS[normalized])


def get_authenticated_device(request) -> RegisteredDevice | None:
    """Resolves the live RegisteredDevice bound to the request's verified JWT."""
    cached = getattr(request, '_nextora_registered_device', None)
    if cached is not None:
        return cached
    payload = getattr(request, 'account_token_payload', None) or {}
    did = (payload.get('did') or '').strip()
    if not did:
        return None
    dev = (
        RegisteredDevice.objects.select_related('subscription', 'restaurant', 'customer')
        .filter(device_uuid=did)
        .first()
    )
    request._nextora_registered_device = dev
    return dev


def _get_live_subscription(request, dev: RegisteredDevice | None) -> POSSubscription | None:
    if dev and dev.subscription_id:
        return dev.subscription
    from .services import get_primary_subscription
    return get_primary_subscription(request.user)


class _StructuredPermission(permissions.BasePermission):
    """Base DRF permission returning structured error dicts via message property."""
    error_code = 'DEVICE_PERMISSION_DENIED'
    message = {'success': False, 'code': 'DEVICE_PERMISSION_DENIED', 'error': 'Permission denied.'}

    def _deny(self, code: str, error: str):
        self.error_code = code
        self.message = {'success': False, 'code': code, 'error': error}
        return False


class IsActiveSubscriptionDevice(_StructuredPermission):
    """Requires an authenticated user with an ACTIVE subscription and ACTIVE bound device."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return self._deny('UNAUTHORIZED', 'Authentication is required.')
        dev = get_authenticated_device(request)
        if not dev:
            return self._deny('DEVICE_NOT_REGISTERED', 'No registered device is bound to this session.')
        if dev.status != 'ACTIVE':
            return self._deny('DEVICE_REVOKED', f'This device is {dev.status.lower()} and cannot access this resource.')
        sub = _get_live_subscription(request, dev)
        if not sub:
            return self._deny('NO_SUBSCRIPTION', 'No Nextora POS subscription is associated with this account.')
        eff_status = sub.effective_status
        if eff_status == 'EXPIRED':
            return self._deny('SUBSCRIPTION_EXPIRED', 'Your Nextora POS subscription has expired. Please renew.')
        if eff_status != 'ACTIVE':
            return self._deny(f'SUBSCRIPTION_{eff_status}', f'Your subscription is {eff_status.lower()}.')
        return True


class IsAnalyticsOrBillingDevice(IsActiveSubscriptionDevice):
    """Allows read-only access for both ACTIVE BILLING_DEVICE and ACTIVE ANALYTICS_DEVICE."""

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        dev = get_authenticated_device(request)
        if dev.device_role not in VALID_DEVICE_ROLES:
            return self._deny('DEVICE_PERMISSION_DENIED', 'This device does not have a valid role assignment.')
        return True


class IsBillingDevice(IsActiveSubscriptionDevice):
    """
    Strictly restricts business writes, settings updates, and event sync to
    the single ACTIVE BILLING_DEVICE bound to the subscription.
    Returns HTTP 403 with code DEVICE_PERMISSION_DENIED for analytics devices.
    """

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        dev = get_authenticated_device(request)
        if dev.device_role != ROLE_BILLING:
            return self._deny(
                'DEVICE_PERMISSION_DENIED',
                'This device is assigned as an ANALYTICS_DEVICE (read-only). '
                'Assign billing permission from My POS Devices to perform this action.',
            )
        return True
