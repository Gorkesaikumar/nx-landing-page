"""Shared Admin Portal navigation context so every page renders an identical sidebar."""
from apps.accounts.models import POSSubscription
from apps.orders.models import Order
from apps.products.models import ProductPackage

_PAID_STATUSES = (
    'PAID',
    'PROCESSING',
    'PACKED',
    'SHIPPED',
    'OUT_FOR_DELIVERY',
    'DELIVERED',
)


def admin_portal_context(request):
    path = getattr(request, 'path', '') or ''
    if not path.startswith('/admin-portal/') or path.startswith('/admin-portal/login/'):
        return {}

    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated or not user.is_staff:
        return {}

    active_section = 'orders'
    if path.startswith('/admin-portal/packages/'):
        active_section = 'packages'
    elif path.startswith('/admin-portal/accounts/'):
        active_section = 'accounts'
    else:
        view_param = (request.GET.get('view') or 'orders').lower()
        if view_param in ('orders', 'members', 'pending', 'shipped'):
            active_section = view_param

    try:
        nav_total_orders = Order.objects.count()
        nav_purchased_members_count = Order.objects.filter(status__in=_PAID_STATUSES).count()
        nav_pending_shipments = Order.objects.filter(status__in=('PAID', 'PROCESSING', 'PACKED')).count()
        nav_shipped_orders = Order.objects.filter(status__in=('SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED')).count()
        nav_checkout_available = ProductPackage.objects.filter(is_active=True, product__is_active=True).exists()
        nav_total_subscriptions = POSSubscription.objects.count()
    except Exception:
        nav_total_orders = 0
        nav_purchased_members_count = 0
        nav_pending_shipments = 0
        nav_shipped_orders = 0
        nav_checkout_available = False
        nav_total_subscriptions = 0

    return {
        'nav_active_section': active_section,
        'nav_total_orders': nav_total_orders,
        'nav_purchased_members_count': nav_purchased_members_count,
        'nav_pending_shipments': nav_pending_shipments,
        'nav_shipped_orders': nav_shipped_orders,
        'nav_checkout_available': nav_checkout_available,
        'nav_total_subscriptions': nav_total_subscriptions,
        'nav_admin_user_label': user.get_full_name() or user.username,
    }
