"""
REST API Views for:
  - Central Restaurant Profile & Configuration (/api/v1/restaurant/*)
  - Device Role Reassignment (/api/v1/devices/role/)
  - Idempotent Cloud Analytics Event Sync (/api/v1/sync/*)
  - Operational POS Write Endpoints enforcing IsBillingDevice (/api/v1/pos/*)
  - Read-Only Cloud Analytics API (/api/v1/analytics/*)
"""
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from .analytics_service import (
    build_analytics_overview,
    build_expenses_summary,
    build_inventory_summary,
    build_payments_breakdown,
    build_profit_loss_summary,
    build_sales_series,
    ingest_sync_events,
)
from .models import AnalyticsOrder, DeviceSyncCheckpoint
from .permissions import (
    IsAnalyticsOrBillingDevice,
    IsBillingDevice,
    get_authenticated_device,
    get_device_permissions,
)
from .restaurant_service import (
    create_restaurant_profile,
    get_restaurant_for_subscription,
    serialize_restaurant_profile,
    update_restaurant_profile,
)
from .services import assign_device_role, get_primary_subscription
from .tokens import AccountJWTAuthentication


def _client_ip(request) -> str:
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR') or ''


class _StructuredPermissionMixin:
    """Formats structured dict permission messages cleanly as JSON responses with `code`."""

    def permission_denied(self, request, message=None, code=None):
        if isinstance(message, dict):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied(detail=message)
        super().permission_denied(request, message=message, code=code)


class RestaurantProfileAPIView(_StructuredPermissionMixin, APIView):
    """
    GET   /api/v1/restaurant/profile/ -> returns profile (or exists=false) + device role/permissions
    POST  /api/v1/restaurant/profile/ -> BILLING_DEVICE only; creates central profile once (409 on duplicate)
    PATCH /api/v1/restaurant/profile/ -> BILLING_DEVICE only; updates profile & logs history
    """
    authentication_classes = [AccountJWTAuthentication]

    def get_permissions(self):
        if self.request.method == 'GET':
            return [permissions.IsAuthenticated(), IsAnalyticsOrBillingDevice()]
        return [permissions.IsAuthenticated(), IsBillingDevice()]

    def get(self, request):
        dev = get_authenticated_device(request)
        sub = dev.subscription if (dev and dev.subscription_id) else get_primary_subscription(request.user)
        profile = get_restaurant_for_subscription(sub)
        return Response({'success': True, **serialize_restaurant_profile(profile, sub, dev)})

    def post(self, request):
        dev = get_authenticated_device(request)
        sub = dev.subscription if (dev and dev.subscription_id) else get_primary_subscription(request.user)
        _, data, code = create_restaurant_profile(
            user=request.user,
            sub=sub,
            data=request.data if isinstance(request.data, dict) else {},
            device=dev,
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)

    def patch(self, request):
        dev = get_authenticated_device(request)
        sub = dev.subscription if (dev and dev.subscription_id) else get_primary_subscription(request.user)
        _, data, code = update_restaurant_profile(
            user=request.user,
            sub=sub,
            data=request.data if isinstance(request.data, dict) else {},
            device=dev,
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)


class RestaurantConfigurationAPIView(_StructuredPermissionMixin, APIView):
    """GET /api/v1/restaurant/configuration/ -> combined restoration + permissions payload."""
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated, IsAnalyticsOrBillingDevice]

    def get(self, request):
        dev = get_authenticated_device(request)
        sub = dev.subscription if (dev and dev.subscription_id) else get_primary_subscription(request.user)
        profile = get_restaurant_for_subscription(sub)
        return Response({'success': True, **serialize_restaurant_profile(profile, sub, dev)})


class DeviceRoleAssignAPIView(_StructuredPermissionMixin, APIView):
    """POST /api/v1/devices/role/ -> atomically assigns BILLING_DEVICE or ANALYTICS_DEVICE."""
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        device_uuid = str(request.data.get('device_uuid') or request.data.get('device_id') or '').strip()
        new_role = str(request.data.get('device_role') or request.data.get('role') or '').strip().upper()
        confirmed = request.data.get('confirm')
        if not device_uuid or not new_role:
            return Response(
                {'success': False, 'code': 'INVALID_REQUEST', 'error': 'device_uuid and device_role are required.'},
                status=400,
            )
        if confirmed is False or str(confirmed).lower() == 'false':
            return Response(
                {'success': False, 'code': 'CONFIRMATION_REQUIRED', 'error': 'Explicit confirmation is required to change device roles.'},
                status=400,
            )
        _, data, code = assign_device_role(
            user=request.user,
            device_uuid=device_uuid,
            new_role=new_role,
            actor=request.user.username,
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)


class SyncEventsAPIView(_StructuredPermissionMixin, APIView):
    """POST /api/v1/sync/events/ -> idempotent transactional outbox ingestion (BILLING_DEVICE ONLY)."""
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated, IsBillingDevice]

    def post(self, request):
        dev = get_authenticated_device(request)
        sub = dev.subscription
        restaurant = get_restaurant_for_subscription(sub)
        if not restaurant:
            return Response(
                {
                    'success': False,
                    'code': 'RESTAURANT_NOT_CONFIGURED',
                    'error': 'Complete restaurant configuration before synchronizing business events.',
                },
                status=409,
            )
        events = request.data.get('events') if isinstance(request.data, dict) else None
        if not isinstance(events, list):
            return Response(
                {'success': False, 'code': 'INVALID_REQUEST', 'error': 'events array is required.'},
                status=400,
            )
        result = ingest_sync_events(
            user=request.user,
            device=dev,
            restaurant=restaurant,
            events=events,
            ip_address=_client_ip(request),
        )
        return Response(result, status=200)


class SyncStatusAPIView(_StructuredPermissionMixin, APIView):
    """GET /api/v1/sync/status/ -> sync checkpoint + live device role/permission version."""
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated, IsAnalyticsOrBillingDevice]

    def get(self, request):
        dev = get_authenticated_device(request)
        restaurant = get_restaurant_for_subscription(dev.subscription)
        cp = DeviceSyncCheckpoint.objects.filter(device=dev).first()
        return Response({
            'success': True,
            'restaurant_id': restaurant.restaurant_uuid if restaurant else None,
            'has_restaurant_profile': bool(restaurant),
            'restaurant_profile_version': restaurant.profile_version if restaurant else 0,
            'device_role': dev.device_role,
            'device_permissions': get_device_permissions(dev.device_role),
            'permission_version': dev.permission_version,
            'last_ack_seq': cp.last_ack_seq if cp else 0,
            'last_event_id': cp.last_event_id if cp else '',
            'device_last_synced_at': dev.last_sync_at.isoformat() if dev.last_sync_at else None,
            'last_synced_at': restaurant.last_synced_at.isoformat() if (restaurant and restaurant.last_synced_at) else None,
            'server_time': timezone.now().isoformat(),
        })


class _BillingWriteAPIView(_StructuredPermissionMixin, APIView):
    """Base write-guarded endpoint strictly rejecting ANALYTICS_DEVICE with 403 DEVICE_PERMISSION_DENIED."""
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated, IsBillingDevice]
    default_event_type = 'ORDER_CREATED'
    entity_key = 'order_uuid'

    def post(self, request):
        dev = get_authenticated_device(request)
        restaurant = get_restaurant_for_subscription(dev.subscription)
        if not restaurant:
            return Response(
                {'success': False, 'code': 'RESTAURANT_NOT_CONFIGURED', 'error': 'Restaurant profile is not configured.'},
                status=409,
            )
        payload = dict(request.data) if isinstance(request.data, dict) else {}
        event_id = str(payload.pop('event_id', '') or '').strip()
        entity_id = str(payload.get(self.entity_key) or payload.get('entity_id') or '').strip()
        if not event_id or not entity_id:
            return Response(
                {
                    'success': True,
                    'authorized': True,
                    'device_role': dev.device_role,
                    'permission_version': dev.permission_version,
                    'restaurant_id': restaurant.restaurant_uuid,
                },
                status=200,
            )
        result = ingest_sync_events(
            user=request.user,
            device=dev,
            restaurant=restaurant,
            events=[{
                'event_id': event_id,
                'event_type': str(payload.get('event_type') or self.default_event_type).upper(),
                'entity_id': entity_id,
                'entity_version': payload.get('entity_version', 1),
                'payload': payload,
            }],
            ip_address=_client_ip(request),
        )
        return Response(result, status=201 if result['acknowledged_event_ids'] else 200)


class PosBillWriteAPIView(_BillingWriteAPIView):
    default_event_type = 'ORDER_CREATED'
    entity_key = 'order_uuid'


class PosInventoryWriteAPIView(_BillingWriteAPIView):
    default_event_type = 'INVENTORY_UPDATED'
    entity_key = 'item_uuid'


class PosExpenseWriteAPIView(_BillingWriteAPIView):
    default_event_type = 'EXPENSE_CREATED'
    entity_key = 'expense_uuid'


class PosProductWriteAPIView(_BillingWriteAPIView):
    default_event_type = 'PRODUCT_UPDATED'
    entity_key = 'product_uuid'


class _BaseAnalyticsAPIView(_StructuredPermissionMixin, APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated, IsAnalyticsOrBillingDevice]

    def _resolve_restaurant(self, request):
        dev = get_authenticated_device(request)
        restaurant = get_restaurant_for_subscription(dev.subscription)
        return dev, restaurant

    def _no_restaurant_response(self):
        return Response(
            {
                'success': False,
                'code': 'RESTAURANT_NOT_CONFIGURED',
                'error': 'Restaurant profile has not been configured yet.',
            },
            status=404,
        )


class AnalyticsOverviewAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        dev, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        return Response(build_analytics_overview(restaurant, dev))


class AnalyticsSalesDailyAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        _, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        try:
            days = int(request.query_params.get('days', 14))
        except (TypeError, ValueError):
            days = 14
        return Response(build_sales_series(
            restaurant, 'daily',
            request.query_params.get('start_date'),
            request.query_params.get('end_date'),
            count=days,
        ))


class AnalyticsSalesWeeklyAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        _, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        try:
            weeks = int(request.query_params.get('weeks', 8))
        except (TypeError, ValueError):
            weeks = 8
        return Response(build_sales_series(
            restaurant, 'weekly',
            request.query_params.get('start_date'),
            request.query_params.get('end_date'),
            count=weeks,
        ))


class AnalyticsSalesMonthlyAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        _, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        try:
            months = int(request.query_params.get('months', 6))
        except (TypeError, ValueError):
            months = 6
        return Response(build_sales_series(
            restaurant, 'monthly',
            request.query_params.get('start_date'),
            request.query_params.get('end_date'),
            count=months,
        ))


class AnalyticsPaymentsAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        _, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        return Response(build_payments_breakdown(
            restaurant,
            request.query_params.get('start_date'),
            request.query_params.get('end_date'),
        ))


class AnalyticsExpensesAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        _, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        return Response(build_expenses_summary(
            restaurant,
            request.query_params.get('start_date'),
            request.query_params.get('end_date'),
        ))


class AnalyticsProfitLossAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        _, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        return Response(build_profit_loss_summary(
            restaurant,
            request.query_params.get('start_date'),
            request.query_params.get('end_date'),
        ))


class AnalyticsInventoryAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        _, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        try:
            page = max(1, int(request.query_params.get('page', 1)))
            page_size = max(1, min(200, int(request.query_params.get('page_size', 50))))
        except (TypeError, ValueError):
            page, page_size = 1, 50
        return Response(build_inventory_summary(restaurant, page=page, page_size=page_size))


class AnalyticsBillsListAPIView(_BaseAnalyticsAPIView):
    def get(self, request):
        _, restaurant = self._resolve_restaurant(request)
        if not restaurant:
            return self._no_restaurant_response()
        try:
            page = max(1, int(request.query_params.get('page', 1)))
            page_size = max(1, min(100, int(request.query_params.get('page_size', 25))))
        except (TypeError, ValueError):
            page, page_size = 1, 25
        qs = AnalyticsOrder.objects.filter(restaurant=restaurant).order_by('-ordered_at')
        total = qs.count()
        offset = (page - 1) * page_size
        bills = [
            {
                'order_uuid': o.order_uuid,
                'invoice_number': o.invoice_number,
                'order_type': o.order_type,
                'order_status': o.order_status,
                'payment_status': o.payment_status,
                'cashier_name': o.cashier_name,
                'subtotal_minor': o.subtotal_minor,
                'discount_minor': o.discount_minor,
                'tax_minor': o.tax_minor,
                'grand_total_minor': o.grand_total_minor,
                'grand_total': round(o.grand_total_minor / 100.0, 2),
                'cash_minor': o.cash_minor,
                'upi_minor': o.upi_minor,
                'card_minor': o.card_minor,
                'item_count': o.item_count,
                'ordered_at': o.ordered_at.isoformat(),
            }
            for o in qs[offset:offset + page_size]
        ]
        return Response({
            'success': True,
            'restaurant_id': restaurant.restaurant_uuid,
            'last_synced_at': restaurant.last_synced_at.isoformat() if restaurant.last_synced_at else None,
            'total': total,
            'page': page,
            'page_size': page_size,
            'bills': bills,
        })
