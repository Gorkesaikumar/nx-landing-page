"""
Cloud Analytics Event Ingestion & Aggregation Service.
- Strictly idempotent per (restaurant, event_id)
- Strips sensitive payment credentials (PAN, CVV, PIN, passwords, tokens)
- Projects events into AnalyticsOrder, AnalyticsExpense, AnalyticsInventoryItem, AnalyticsKOT
- Tracks per-device ack checkpoints (DeviceSyncCheckpoint)
- Provides fast, N+1-free aggregated read queries for ANALYTICS_DEVICE and BILLING_DEVICE
"""
from datetime import date, datetime, time, timedelta
from typing import Optional

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate, TruncMonth, TruncWeek
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from .models import (
    AccountAuditLog,
    AnalyticsExpense,
    AnalyticsInventoryItem,
    AnalyticsKOT,
    AnalyticsOrder,
    DeviceSyncCheckpoint,
    RegisteredDevice,
    RestaurantProfile,
    SyncEvent,
)

FORBIDDEN_PAYLOAD_KEYS = {
    'card_number', 'cardnumber', 'pan', 'cvv', 'cvc', 'pin', 'password',
    'password_hash', 'access_token', 'refresh_token', 'private_key', 'secret',
    'track_data', 'expiry_date', 'card_expiry',
}

SUPPORTED_EVENT_TYPES = {
    'ORDER_CREATED',
    'ORDER_UPDATED',
    'ORDER_CANCELLED',
    'PAYMENT_RECORDED',
    'PAYMENT_UPDATED',
    'EXPENSE_CREATED',
    'EXPENSE_UPDATED',
    'EXPENSE_DELETED',
    'INVENTORY_UPDATED',
    'STOCK_RECEIVED',
    'STOCK_ADJUSTED',
    'KOT_CREATED',
    'KOT_UPDATED',
    'KOT_COMPLETED',
    'PRODUCT_UPDATED',
    'CUSTOMER_UPDATED',
}


def _sanitize_payload(obj):
    if isinstance(obj, dict):
        return {
            str(k): _sanitize_payload(v)
            for k, v in obj.items()
            if str(k).lower() not in FORBIDDEN_PAYLOAD_KEYS
        }
    if isinstance(obj, list):
        return [_sanitize_payload(item) for item in obj]
    return obj


def _parse_ts(val, fallback: datetime) -> datetime:
    if not val:
        return fallback
    if isinstance(val, datetime):
        dt = val
    else:
        dt = parse_datetime(str(val).strip())
    if dt is None:
        return fallback
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _parse_date_safe(val, fallback: date) -> date:
    if not val:
        return fallback
    parsed = parse_date(str(val)[:10])
    return parsed or fallback


def _safe_int(val, default: int = 0) -> int:
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _safe_float(val, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _extract_payment_splits(payments: list) -> tuple[int, int, int, int]:
    cash = upi = card = other = 0
    for p in payments or []:
        if not isinstance(p, dict):
            continue
        method = str(p.get('method') or '').upper()
        amt = _safe_int(p.get('amountMinor') or p.get('amount_minor') or 0)
        if amt <= 0:
            continue
        if method == 'CASH':
            cash += amt
        elif method == 'UPI':
            upi += amt
        elif method == 'CARD':
            card += amt
        else:
            other += amt
    return cash, upi, card, other


def _project_event(restaurant: RestaurantProfile, event_type: str, entity_id: str, entity_version: int, payload: dict, event_ts: datetime):
    if event_type in ('ORDER_CREATED', 'ORDER_UPDATED'):
        order_uuid = str(payload.get('orderUuid') or payload.get('order_uuid') or entity_id)[:128]
        existing = AnalyticsOrder.objects.filter(restaurant=restaurant, order_uuid=order_uuid).first()
        if existing and existing.entity_version > entity_version:
            return
        items = payload.get('items') if isinstance(payload.get('items'), list) else []
        items_summary = [
            {
                'name': str(it.get('itemName') or it.get('name') or '')[:120],
                'quantity': _safe_int(it.get('quantity') or 0),
                'line_total_minor': _safe_int(it.get('lineTotalMinor') or it.get('line_total_minor') or 0),
            }
            for it in items[:50]
            if isinstance(it, dict)
        ]
        cash, upi, card, other = _extract_payment_splits(payload.get('payments') or [])
        grand_total = _safe_int(payload.get('grandTotalMinor') or payload.get('grand_total_minor') or 0)
        # If single total provided without payment split array, check paymentMethod fallback
        if cash == 0 and upi == 0 and card == 0 and other == 0 and grand_total > 0:
            pm = str(payload.get('paymentMethod') or payload.get('payment_method') or '').upper()
            if pm == 'CASH':
                cash = grand_total
            elif pm == 'UPI':
                upi = grand_total
            elif pm == 'CARD':
                card = grand_total

        ordered_at = _parse_ts(payload.get('settledAt') or payload.get('createdAt') or payload.get('created_at'), event_ts)
        AnalyticsOrder.objects.update_or_create(
            restaurant=restaurant,
            order_uuid=order_uuid,
            defaults={
                'invoice_number': str(payload.get('invoiceNumber') or payload.get('invoice_number') or '')[:64],
                'order_type': str(payload.get('orderType') or payload.get('order_type') or 'DINE_IN')[:24].upper(),
                'order_status': str(payload.get('orderStatus') or payload.get('order_status') or 'COMPLETED')[:24].upper(),
                'payment_status': str(payload.get('paymentStatus') or payload.get('payment_status') or 'PAID')[:24].upper(),
                'cashier_name': str(payload.get('cashierName') or payload.get('cashier_name') or '')[:128],
                'subtotal_minor': _safe_int(payload.get('subtotalMinor') or payload.get('subtotal_minor') or 0),
                'discount_minor': _safe_int(payload.get('discountMinor') or payload.get('discount_minor') or 0),
                'tax_minor': _safe_int(payload.get('taxMinor') or payload.get('tax_minor') or 0),
                'grand_total_minor': grand_total,
                'cash_minor': cash,
                'upi_minor': upi,
                'card_minor': card,
                'other_minor': other,
                'item_count': sum(it['quantity'] for it in items_summary) if items_summary else _safe_int(payload.get('itemCount') or 0),
                'items_summary': items_summary,
                'ordered_at': ordered_at,
                'entity_version': entity_version,
            },
        )
        return

    if event_type == 'ORDER_CANCELLED':
        order_uuid = str(payload.get('orderUuid') or payload.get('order_uuid') or entity_id)[:128]
        obj = AnalyticsOrder.objects.filter(restaurant=restaurant, order_uuid=order_uuid).first()
        if obj:
            if entity_version >= obj.entity_version:
                obj.order_status = 'CANCELLED'
                obj.payment_status = 'REFUNDED'
                obj.entity_version = entity_version
                obj.save(update_fields=['order_status', 'payment_status', 'entity_version', 'updated_at'])
        else:
            AnalyticsOrder.objects.create(
                restaurant=restaurant,
                order_uuid=order_uuid,
                invoice_number=str(payload.get('invoiceNumber') or '')[:64],
                order_status='CANCELLED',
                payment_status='REFUNDED',
                ordered_at=_parse_ts(payload.get('cancelledAt'), event_ts),
                entity_version=entity_version,
            )
        return

    if event_type in ('PAYMENT_RECORDED', 'PAYMENT_UPDATED'):
        order_uuid = str(payload.get('orderUuid') or payload.get('order_uuid') or entity_id)[:128]
        obj = AnalyticsOrder.objects.filter(restaurant=restaurant, order_uuid=order_uuid).first()
        if obj:
            payments = payload.get('payments') if isinstance(payload.get('payments'), list) else [payload]
            cash, upi, card, other = _extract_payment_splits(payments)
            if cash or upi or card or other:
                obj.cash_minor = cash
                obj.upi_minor = upi
                obj.card_minor = card
                obj.other_minor = other
                obj.payment_status = str(payload.get('paymentStatus') or 'PAID')[:24].upper()
                obj.save(update_fields=['cash_minor', 'upi_minor', 'card_minor', 'other_minor', 'payment_status', 'updated_at'])
        return

    if event_type in ('EXPENSE_CREATED', 'EXPENSE_UPDATED'):
        expense_uuid = str(payload.get('expenseUuid') or payload.get('expense_uuid') or entity_id)[:128]
        existing = AnalyticsExpense.objects.filter(restaurant=restaurant, expense_uuid=expense_uuid).first()
        if existing and existing.entity_version > entity_version:
            return
        AnalyticsExpense.objects.update_or_create(
            restaurant=restaurant,
            expense_uuid=expense_uuid,
            defaults={
                'title': str(payload.get('title') or 'Expense')[:200],
                'category_name': str(payload.get('categoryName') or payload.get('category_name') or 'General')[:120],
                'expense_type': str(payload.get('expenseType') or payload.get('expense_type') or 'VARIABLE')[:32].upper(),
                'amount_minor': max(0, _safe_int(payload.get('amountMinor') or payload.get('amount_minor') or 0)),
                'payment_method': str(payload.get('paymentMethod') or payload.get('payment_method') or 'CASH')[:32].upper(),
                'expense_date': _parse_date_safe(payload.get('expenseDate') or payload.get('expense_date'), event_ts.date()),
                'is_deleted': False,
                'entity_version': entity_version,
            },
        )
        return

    if event_type == 'EXPENSE_DELETED':
        expense_uuid = str(payload.get('expenseUuid') or payload.get('expense_uuid') or entity_id)[:128]
        AnalyticsExpense.objects.filter(restaurant=restaurant, expense_uuid=expense_uuid).update(
            is_deleted=True,
            entity_version=entity_version,
        )
        return

    if event_type in ('INVENTORY_UPDATED', 'STOCK_RECEIVED', 'STOCK_ADJUSTED'):
        item_uuid = str(payload.get('itemUuid') or payload.get('item_uuid') or payload.get('inventoryItemId') or entity_id)[:128]
        existing = AnalyticsInventoryItem.objects.filter(restaurant=restaurant, item_uuid=item_uuid).first()
        if existing and existing.entity_version > entity_version:
            return
        AnalyticsInventoryItem.objects.update_or_create(
            restaurant=restaurant,
            item_uuid=item_uuid,
            defaults={
                'name': str(payload.get('name') or payload.get('itemName') or 'Inventory Item')[:200],
                'category': str(payload.get('category') or 'General')[:120],
                'unit': str(payload.get('unit') or 'pcs')[:24],
                'current_stock': _safe_float(payload.get('currentStock') or payload.get('current_stock') or payload.get('quantityAfter') or 0),
                'min_stock': _safe_float(payload.get('minStock') or payload.get('min_stock') or 0),
                'cost_per_unit_minor': max(0, _safe_int(payload.get('costPerUnitMinor') or payload.get('cost_per_unit_minor') or 0)),
                'is_active': bool(payload.get('isActive', True)),
                'entity_version': entity_version,
            },
        )
        return

    if event_type in ('KOT_CREATED', 'KOT_UPDATED', 'KOT_COMPLETED'):
        kot_uuid = str(payload.get('kotUuid') or payload.get('kot_uuid') or entity_id)[:128]
        existing = AnalyticsKOT.objects.filter(restaurant=restaurant, kot_uuid=kot_uuid).first()
        if existing and existing.entity_version > entity_version:
            return
        default_status = 'COMPLETED' if event_type == 'KOT_COMPLETED' else 'PENDING'
        AnalyticsKOT.objects.update_or_create(
            restaurant=restaurant,
            kot_uuid=kot_uuid,
            defaults={
                'kot_number': str(payload.get('kotNumber') or payload.get('kot_number') or '')[:64],
                'order_uuid': str(payload.get('orderUuid') or payload.get('order_uuid') or '')[:128],
                'order_type': str(payload.get('orderType') or payload.get('order_type') or 'DINE_IN')[:24].upper(),
                'status': str(payload.get('status') or default_status)[:24].upper(),
                'item_count': max(0, _safe_int(payload.get('itemCount') or payload.get('item_count') or 0)),
                'created_at_device': _parse_ts(payload.get('createdAt') or payload.get('created_at'), event_ts),
                'entity_version': entity_version,
            },
        )


def ingest_sync_events(
    user,
    device: RegisteredDevice,
    restaurant: RestaurantProfile,
    events: list,
    ip_address: str = '',
) -> dict:
    """
    Processes a batch of outbox events idempotently inside a transaction.
    Duplicates (same restaurant + event_id) are safely skipped and reported
    in duplicate_event_ids so the client marks them ACKED without double-counting.
    """
    now = timezone.now()
    acknowledged: list[str] = []
    duplicates: list[str] = []
    rejected: list[dict] = []
    last_seq = 0
    last_event_id = ''

    with transaction.atomic():
        for raw in events[:200]:
            if not isinstance(raw, dict):
                rejected.append({'event_id': '', 'code': 'INVALID_EVENT', 'error': 'Event must be an object.'})
                continue

            event_id = str(raw.get('event_id') or '').strip()[:64]
            event_type = str(raw.get('event_type') or '').strip().upper()[:48]
            entity_id = str(raw.get('entity_id') or '').strip()[:128]
            entity_version = max(1, _safe_int(raw.get('entity_version') or 1))
            event_ts = _parse_ts(raw.get('created_at') or raw.get('event_timestamp'), now)
            raw_payload = raw.get('payload')
            payload = _sanitize_payload(raw_payload) if isinstance(raw_payload, dict) else {}

            if not event_id or not entity_id:
                rejected.append({'event_id': event_id, 'code': 'MISSING_FIELDS', 'error': 'event_id and entity_id are required.'})
                continue
            if event_type not in SUPPORTED_EVENT_TYPES:
                rejected.append({'event_id': event_id, 'code': 'UNSUPPORTED_EVENT_TYPE', 'error': f'Unsupported event_type: {event_type}'})
                continue

            # Idempotency check
            existing = SyncEvent.objects.filter(restaurant=restaurant, event_id=event_id).only('id').first()
            if existing:
                duplicates.append(event_id)
                last_seq = max(last_seq, existing.id)
                last_event_id = event_id
                continue

            try:
                ev = SyncEvent.objects.create(
                    restaurant=restaurant,
                    subscription=device.subscription,
                    device=device,
                    event_id=event_id,
                    event_type=event_type,
                    entity_id=entity_id,
                    entity_version=entity_version,
                    payload=payload,
                    event_timestamp=event_ts,
                )
            except IntegrityError:
                duplicates.append(event_id)
                continue

            _project_event(restaurant, event_type, entity_id, entity_version, payload, event_ts)
            acknowledged.append(event_id)
            last_seq = max(last_seq, ev.id)
            last_event_id = event_id

        cp, _ = DeviceSyncCheckpoint.objects.get_or_create(
            device=device,
            defaults={'restaurant': restaurant, 'last_ack_seq': 0, 'last_event_id': ''},
        )
        cp.restaurant = restaurant
        if last_seq > cp.last_ack_seq:
            cp.last_ack_seq = last_seq
            cp.last_event_id = last_event_id
        cp.last_synced_at = now
        cp.save(update_fields=['restaurant', 'last_ack_seq', 'last_event_id', 'last_synced_at', 'updated_at'])

        device.last_sync_at = now
        device.last_seen_at = now
        if device.restaurant_id != restaurant.id:
            device.restaurant = restaurant
            device.save(update_fields=['last_sync_at', 'last_seen_at', 'restaurant', 'updated_at'])
        else:
            device.save(update_fields=['last_sync_at', 'last_seen_at', 'updated_at'])

        restaurant.last_synced_at = now
        restaurant.save(update_fields=['last_synced_at', 'updated_at'])

        if acknowledged:
            AccountAuditLog.objects.create(
                user=user,
                event_type='ANALYTICS_SYNC_RECEIVED',
                actor=user.username,
                ip_address=ip_address or None,
                installation_id=device.installation_id,
                metadata={
                    'restaurant_id': restaurant.restaurant_uuid,
                    'acknowledged': len(acknowledged),
                    'duplicates': len(duplicates),
                    'rejected': len(rejected),
                    'last_ack_seq': cp.last_ack_seq,
                },
            )

    return {
        'success': True,
        'restaurant_id': restaurant.restaurant_uuid,
        'acknowledged_event_ids': acknowledged,
        'duplicate_event_ids': duplicates,
        'rejected_events': rejected,
        'last_ack_seq': cp.last_ack_seq,
        'last_synced_at': now.isoformat(),
        'server_time': now.isoformat(),
    }


def _date_bounds(start_str: Optional[str], end_str: Optional[str], default_days: int = 30) -> tuple[date, date]:
    today = timezone.localdate()
    end_d = parse_date(end_str) if end_str else today
    if not end_d:
        end_d = today
    start_d = parse_date(start_str) if start_str else (end_d - timedelta(days=default_days - 1))
    if not start_d:
        start_d = end_d - timedelta(days=default_days - 1)
    if start_d > end_d:
        start_d, end_d = end_d, start_d
    return start_d, end_d


def _day_range_dt(start_d: date, end_d: date) -> tuple[datetime, datetime]:
    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(start_d, time.min), tz)
    end_dt = timezone.make_aware(datetime.combine(end_d, time.max), tz)
    return start_dt, end_dt


def _completed_orders_qs(restaurant: RestaurantProfile):
    return AnalyticsOrder.objects.filter(restaurant=restaurant, order_status='COMPLETED')


def build_analytics_overview(restaurant: RestaurantProfile, device: Optional[RegisteredDevice] = None) -> dict:
    now = timezone.now()
    today = timezone.localdate()
    month_start = today.replace(day=1)
    week_start = today - timedelta(days=6)

    today_start_dt, today_end_dt = _day_range_dt(today, today)
    week_start_dt, _ = _day_range_dt(week_start, today)
    month_start_dt, _ = _day_range_dt(month_start, today)

    orders = _completed_orders_qs(restaurant)

    today_agg = orders.filter(ordered_at__range=(today_start_dt, today_end_dt)).aggregate(
        total=Coalesce(Sum('grand_total_minor'), 0),
        bills=Count('id'),
        cash=Coalesce(Sum('cash_minor'), 0),
        upi=Coalesce(Sum('upi_minor'), 0),
        card=Coalesce(Sum('card_minor'), 0),
        other=Coalesce(Sum('other_minor'), 0),
        tax=Coalesce(Sum('tax_minor'), 0),
        discount=Coalesce(Sum('discount_minor'), 0),
    )

    week_agg = orders.filter(ordered_at__range=(week_start_dt, today_end_dt)).aggregate(
        total=Coalesce(Sum('grand_total_minor'), 0),
        bills=Count('id'),
    )

    month_agg = orders.filter(ordered_at__range=(month_start_dt, today_end_dt)).aggregate(
        total=Coalesce(Sum('grand_total_minor'), 0),
        bills=Count('id'),
        tax=Coalesce(Sum('tax_minor'), 0),
        discount=Coalesce(Sum('discount_minor'), 0),
    )

    month_exp = AnalyticsExpense.objects.filter(
        restaurant=restaurant,
        is_deleted=False,
        expense_date__range=(month_start, today),
    ).aggregate(total=Coalesce(Sum('amount_minor'), 0))['total']

    today_exp = AnalyticsExpense.objects.filter(
        restaurant=restaurant,
        is_deleted=False,
        expense_date=today,
    ).aggregate(total=Coalesce(Sum('amount_minor'), 0))['total']

    inv_qs = AnalyticsInventoryItem.objects.filter(restaurant=restaurant, is_active=True)
    inv_agg = inv_qs.aggregate(
        total_items=Count('id'),
        low_stock_items=Count('id', filter=Q(current_stock__lte=F('min_stock')) & Q(min_stock__gt=0)),
        out_of_stock_items=Count('id', filter=Q(current_stock__lte=0)),
    )

    kot_today = AnalyticsKOT.objects.filter(
        restaurant=restaurant,
        created_at_device__range=(today_start_dt, today_end_dt),
    ).aggregate(
        total=Count('id'),
        completed=Count('id', filter=Q(status='COMPLETED')),
        pending=Count('id', filter=Q(status__in=('PENDING', 'PREPARING', 'READY'))),
    )

    recent_bills = [
        {
            'order_uuid': o.order_uuid,
            'invoice_number': o.invoice_number,
            'order_type': o.order_type,
            'order_status': o.order_status,
            'grand_total_minor': o.grand_total_minor,
            'grand_total': round(o.grand_total_minor / 100.0, 2),
            'cash_minor': o.cash_minor,
            'upi_minor': o.upi_minor,
            'card_minor': o.card_minor,
            'tax_minor': o.tax_minor,
            'item_count': o.item_count,
            'ordered_at': o.ordered_at.isoformat(),
        }
        for o in AnalyticsOrder.objects.filter(restaurant=restaurant).order_by('-ordered_at')[:10]
    ]

    today_online = today_agg['upi'] + today_agg['card'] + today_agg['other']
    month_profit = month_agg['total'] - month_exp

    return {
        'success': True,
        'restaurant_id': restaurant.restaurant_uuid,
        'restaurant_name': restaurant.restaurant_name,
        'currency': restaurant.currency or 'INR',
        'last_synced_at': restaurant.last_synced_at.isoformat() if restaurant.last_synced_at else None,
        'server_time': now.isoformat(),
        'device_role': device.device_role if device else 'ANALYTICS_DEVICE',
        'permission_version': device.permission_version if device else 1,
        'today': {
            'total_sales': round(today_agg['total'] / 100.0, 2),
            'total_sales_minor': today_agg['total'],
            'bill_count': today_agg['bills'],
            'cash_sales': round(today_agg['cash'] / 100.0, 2),
            'cash_sales_minor': today_agg['cash'],
            'online_sales': round(today_online / 100.0, 2),
            'online_sales_minor': today_online,
            'upi_sales_minor': today_agg['upi'],
            'card_sales_minor': today_agg['card'],
            'tax_minor': today_agg['tax'],
            'discount_minor': today_agg['discount'],
            'expenses': round(today_exp / 100.0, 2),
            'expenses_minor': today_exp,
            'profit_minor': today_agg['total'] - today_exp,
        },
        'weekly': {
            'total_sales': round(week_agg['total'] / 100.0, 2),
            'total_sales_minor': week_agg['total'],
            'bill_count': week_agg['bills'],
        },
        'monthly': {
            'total_sales': round(month_agg['total'] / 100.0, 2),
            'total_sales_minor': month_agg['total'],
            'bill_count': month_agg['bills'],
            'tax_minor': month_agg['tax'],
            'discount_minor': month_agg['discount'],
            'expenses': round(month_exp / 100.0, 2),
            'expenses_minor': month_exp,
            'profit': round(month_profit / 100.0, 2),
            'profit_minor': month_profit,
        },
        'inventory_summary': inv_agg,
        'kot_today': kot_today,
        'recent_bills': recent_bills,
    }


def build_sales_series(restaurant: RestaurantProfile, granularity: str, start_str=None, end_str=None, count: int = 14) -> dict:
    today = timezone.localdate()
    if granularity == 'daily':
        days = max(1, min(90, count))
        start_d, end_d = _date_bounds(start_str, end_str, default_days=days)
        trunc_fn = TruncDate('ordered_at')
    elif granularity == 'weekly':
        weeks = max(1, min(52, count))
        start_d, end_d = _date_bounds(start_str, end_str, default_days=weeks * 7)
        trunc_fn = TruncWeek('ordered_at')
    else:
        months = max(1, min(24, count))
        start_d, end_d = _date_bounds(start_str, end_str, default_days=months * 30)
        trunc_fn = TruncMonth('ordered_at')

    start_dt, end_dt = _day_range_dt(start_d, end_d)
    rows = (
        _completed_orders_qs(restaurant)
        .filter(ordered_at__range=(start_dt, end_dt))
        .annotate(bucket=trunc_fn)
        .values('bucket')
        .annotate(
            total_sales_minor=Coalesce(Sum('grand_total_minor'), 0),
            bill_count=Count('id'),
            tax_minor=Coalesce(Sum('tax_minor'), 0),
            discount_minor=Coalesce(Sum('discount_minor'), 0),
            cash_minor=Coalesce(Sum('cash_minor'), 0),
            upi_minor=Coalesce(Sum('upi_minor'), 0),
            card_minor=Coalesce(Sum('card_minor'), 0),
        )
        .order_by('bucket')
    )
    series = []
    for r in rows:
        bucket = r['bucket']
        label = bucket.isoformat()[:10] if bucket else str(today)
        series.append({
            'period': label,
            'total_sales': round(r['total_sales_minor'] / 100.0, 2),
            'total_sales_minor': r['total_sales_minor'],
            'bill_count': r['bill_count'],
            'tax_minor': r['tax_minor'],
            'discount_minor': r['discount_minor'],
            'cash_minor': r['cash_minor'],
            'upi_minor': r['upi_minor'],
            'card_minor': r['card_minor'],
        })

    return {
        'success': True,
        'restaurant_id': restaurant.restaurant_uuid,
        'granularity': granularity,
        'start_date': start_d.isoformat(),
        'end_date': end_d.isoformat(),
        'last_synced_at': restaurant.last_synced_at.isoformat() if restaurant.last_synced_at else None,
        'series': series,
    }


def build_payments_breakdown(restaurant: RestaurantProfile, start_str=None, end_str=None) -> dict:
    start_d, end_d = _date_bounds(start_str, end_str, default_days=30)
    start_dt, end_dt = _day_range_dt(start_d, end_d)
    agg = _completed_orders_qs(restaurant).filter(ordered_at__range=(start_dt, end_dt)).aggregate(
        total=Coalesce(Sum('grand_total_minor'), 0),
        cash=Coalesce(Sum('cash_minor'), 0),
        upi=Coalesce(Sum('upi_minor'), 0),
        card=Coalesce(Sum('card_minor'), 0),
        other=Coalesce(Sum('other_minor'), 0),
        bills=Count('id'),
        cash_bills=Count('id', filter=Q(cash_minor__gt=0)),
        upi_bills=Count('id', filter=Q(upi_minor__gt=0)),
        card_bills=Count('id', filter=Q(card_minor__gt=0)),
    )
    online = agg['upi'] + agg['card'] + agg['other']
    return {
        'success': True,
        'restaurant_id': restaurant.restaurant_uuid,
        'start_date': start_d.isoformat(),
        'end_date': end_d.isoformat(),
        'last_synced_at': restaurant.last_synced_at.isoformat() if restaurant.last_synced_at else None,
        'total_sales_minor': agg['total'],
        'bill_count': agg['bills'],
        'methods': {
            'cash': {'amount_minor': agg['cash'], 'amount': round(agg['cash'] / 100.0, 2), 'bill_count': agg['cash_bills']},
            'upi': {'amount_minor': agg['upi'], 'amount': round(agg['upi'] / 100.0, 2), 'bill_count': agg['upi_bills']},
            'card': {'amount_minor': agg['card'], 'amount': round(agg['card'] / 100.0, 2), 'bill_count': agg['card_bills']},
            'other': {'amount_minor': agg['other'], 'amount': round(agg['other'] / 100.0, 2)},
        },
        'online_total_minor': online,
    }


def build_expenses_summary(restaurant: RestaurantProfile, start_str=None, end_str=None) -> dict:
    start_d, end_d = _date_bounds(start_str, end_str, default_days=30)
    qs = AnalyticsExpense.objects.filter(
        restaurant=restaurant,
        is_deleted=False,
        expense_date__range=(start_d, end_d),
    )
    total = qs.aggregate(total=Coalesce(Sum('amount_minor'), 0))['total']
    by_cat = list(
        qs.values('category_name')
        .annotate(amount_minor=Coalesce(Sum('amount_minor'), 0), count=Count('id'))
        .order_by('-amount_minor')
    )
    recent = [
        {
            'expense_uuid': e.expense_uuid,
            'title': e.title,
            'category_name': e.category_name,
            'expense_type': e.expense_type,
            'amount_minor': e.amount_minor,
            'amount': round(e.amount_minor / 100.0, 2),
            'payment_method': e.payment_method,
            'expense_date': e.expense_date.isoformat(),
        }
        for e in qs.order_by('-expense_date', '-updated_at')[:50]
    ]
    return {
        'success': True,
        'restaurant_id': restaurant.restaurant_uuid,
        'start_date': start_d.isoformat(),
        'end_date': end_d.isoformat(),
        'last_synced_at': restaurant.last_synced_at.isoformat() if restaurant.last_synced_at else None,
        'total_expenses_minor': total,
        'total_expenses': round(total / 100.0, 2),
        'by_category': by_cat,
        'recent_expenses': recent,
    }


def build_profit_loss_summary(restaurant: RestaurantProfile, start_str=None, end_str=None) -> dict:
    start_d, end_d = _date_bounds(start_str, end_str, default_days=30)
    start_dt, end_dt = _day_range_dt(start_d, end_d)
    sales_agg = _completed_orders_qs(restaurant).filter(ordered_at__range=(start_dt, end_dt)).aggregate(
        gross_sales=Coalesce(Sum('grand_total_minor'), 0),
        tax=Coalesce(Sum('tax_minor'), 0),
        discount=Coalesce(Sum('discount_minor'), 0),
        bills=Count('id'),
    )
    expenses_total = AnalyticsExpense.objects.filter(
        restaurant=restaurant,
        is_deleted=False,
        expense_date__range=(start_d, end_d),
    ).aggregate(total=Coalesce(Sum('amount_minor'), 0))['total']
    net_revenue = sales_agg['gross_sales'] - sales_agg['tax']
    estimated_profit = sales_agg['gross_sales'] - expenses_total
    return {
        'success': True,
        'restaurant_id': restaurant.restaurant_uuid,
        'start_date': start_d.isoformat(),
        'end_date': end_d.isoformat(),
        'last_synced_at': restaurant.last_synced_at.isoformat() if restaurant.last_synced_at else None,
        'gross_sales_minor': sales_agg['gross_sales'],
        'gross_sales': round(sales_agg['gross_sales'] / 100.0, 2),
        'tax_collected_minor': sales_agg['tax'],
        'discounts_minor': sales_agg['discount'],
        'net_revenue_minor': net_revenue,
        'total_expenses_minor': expenses_total,
        'total_expenses': round(expenses_total / 100.0, 2),
        'estimated_profit_minor': estimated_profit,
        'estimated_profit': round(estimated_profit / 100.0, 2),
        'bill_count': sales_agg['bills'],
    }


def build_inventory_summary(restaurant: RestaurantProfile, page: int = 1, page_size: int = 50) -> dict:
    qs = AnalyticsInventoryItem.objects.filter(restaurant=restaurant, is_active=True)
    agg = qs.aggregate(
        total_items=Count('id'),
        low_stock_items=Count('id', filter=Q(current_stock__lte=F('min_stock')) & Q(min_stock__gt=0)),
        out_of_stock_items=Count('id', filter=Q(current_stock__lte=0)),
    )
    offset = max(0, (page - 1) * page_size)
    items = [
        {
            'item_uuid': i.item_uuid,
            'name': i.name,
            'category': i.category,
            'unit': i.unit,
            'current_stock': i.current_stock,
            'min_stock': i.min_stock,
            'cost_per_unit_minor': i.cost_per_unit_minor,
            'is_low_stock': (i.min_stock > 0 and i.current_stock <= i.min_stock) or i.current_stock <= 0,
            'updated_at': i.updated_at.isoformat(),
        }
        for i in qs.order_by('name')[offset:offset + page_size]
    ]
    return {
        'success': True,
        'restaurant_id': restaurant.restaurant_uuid,
        'last_synced_at': restaurant.last_synced_at.isoformat() if restaurant.last_synced_at else None,
        'summary': agg,
        'page': page,
        'page_size': page_size,
        'items': items,
    }
