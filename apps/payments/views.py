import hashlib
import json
import logging

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.orders.models import Order
from .models import Payment, WebhookEvent
from .services.cashfree_service import CashfreeService, sanitize_gateway_payload
from .services.fulfillment import (
    is_verification_strictly_paid,
    mark_order_paid,
    record_non_paid_attempt,
    run_post_payment_side_effects,
)

logger = logging.getLogger(__name__)


def _derive_webhook_event_id(idempotency_key: str, event_type: str, order_id: str, event_time: str, cf_payment_id: str, payment_status: str) -> str:
    """Produces a deterministic, collision-resistant event ID always fitting within 150 chars."""
    raw_key = (idempotency_key or '').strip()
    if raw_key:
        if len(raw_key) <= 150:
            return raw_key
        digest = hashlib.sha256(raw_key.encode('utf-8')).hexdigest()
        return f"idem_{digest}"
    composite = f"{event_type}|{order_id or ''}|{event_time or ''}|{cf_payment_id or ''}|{payment_status or ''}"
    digest = hashlib.sha256(composite.encode('utf-8')).hexdigest()
    return f"evt_{digest}"


def _extract_payment_group(payment_data: dict) -> str:
    if not isinstance(payment_data, dict):
        return 'ONLINE'
    pg = payment_data.get('payment_group')
    if pg:
        return str(pg)[:50]
    pm = payment_data.get('payment_method')
    if isinstance(pm, dict):
        if pm.get('payment_method_type'):
            return str(pm['payment_method_type'])[:50]
        if pm:
            return str(next(iter(pm.keys())))[:50]
    return 'ONLINE'


def _claim_webhook_event(event_id: str, event_type: str, order_id: str, sanitized_payload: dict, signature: str):
    """
    Atomically registers or claims a WebhookEvent row using DB uniqueness.
    Returns (webhook_event, action) where action is one of:
      'process' | 'already_processed' | 'in_progress'
    """
    try:
        with transaction.atomic():
            evt, created = WebhookEvent.objects.get_or_create(
                event_id=event_id,
                defaults={
                    'event_type': event_type[:100],
                    'order_id_ref': (order_id or '')[:64],
                    'status': 'PROCESSING',
                    'attempt_count': 1,
                    'payload': sanitized_payload,
                    'signature': signature,
                    'is_processed': False,
                },
            )
            if created:
                return evt, 'process'
    except IntegrityError:
        pass

    # Concurrent duplicate or retry of an existing event — acquire row lock.
    with transaction.atomic():
        evt = WebhookEvent.objects.select_for_update().get(event_id=event_id)
        if evt.is_processed or evt.status in ('PROCESSED', 'IGNORED'):
            return evt, 'already_processed'
        if evt.status == 'PROCESSING':
            return evt, 'in_progress'
        # Recoverable prior state (FAILED_RETRYABLE / UNKNOWN_ORDER / RECEIVED)
        evt.status = 'PROCESSING'
        evt.attempt_count = F('attempt_count') + 1
        evt.last_error = ''
        evt.save(update_fields=['status', 'attempt_count', 'last_error', 'updated_at'])
        evt.refresh_from_db(fields=['attempt_count'])
        return evt, 'process'


@method_decorator(csrf_exempt, name='dispatch')
class CashfreeWebhookAPIView(APIView):
    """
    Cashfree Payment Gateway Webhook Listener.
    1. Verifies HMAC-SHA256 signature on the exact raw request body (fails closed).
    2. Atomically enforces idempotency with DB-level uniqueness on event_id.
    3. Routes on payload.type then payment.payment_status enums.
    4. Re-verifies GET /pg/orders/{order_id} (status, amount, currency, order IDs) OUTSIDE DB locks.
    5. Returns HTTP 503 on recoverable errors so Cashfree retries; HTTP 404 on unknown orders.
    """
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        raw_body = request.body
        signature = request.headers.get('x-webhook-signature', '').strip()
        timestamp = request.headers.get('x-webhook-timestamp', '').strip()

        try:
            cashfree_service = CashfreeService()
        except ValueError:
            logger.error("WEBHOOK_CONFIG_INVALID: Invalid Cashfree environment configuration.")
            return Response({"error": "Gateway configuration error"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        if not cashfree_service.verify_webhook_signature(signature, timestamp, raw_body):
            logger.warning("WEBHOOK_SIGNATURE_REJECTED: Invalid or missing signature headers.")
            return Response({"error": "Invalid signature"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            payload = json.loads(raw_body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            logger.warning("WEBHOOK_INVALID_JSON: Failed to parse request body.")
            return Response({"error": "Invalid JSON"}, status=status.HTTP_400_BAD_REQUEST)

        if not isinstance(payload, dict):
            return Response({"error": "Invalid payload"}, status=status.HTTP_400_BAD_REQUEST)

        event_type = str(payload.get('type') or 'UNKNOWN').strip().upper()
        event_time = str(payload.get('event_time') or '').strip()
        data = payload.get('data') if isinstance(payload.get('data'), dict) else {}
        order_data = data.get('order') if isinstance(data.get('order'), dict) else {}
        payment_data = data.get('payment') if isinstance(data.get('payment'), dict) else {}
        error_data = data.get('error_details') if isinstance(data.get('error_details'), dict) else {}

        order_id = str(order_data.get('order_id') or '').strip()
        payment_status = str(payment_data.get('payment_status') or '').strip().upper()
        payment_group = _extract_payment_group(payment_data)
        cf_payment_id = str(payment_data.get('cf_payment_id') or '').strip()
        idempotency_key = request.headers.get('x-idempotency-key', '').strip()

        event_id = _derive_webhook_event_id(
            idempotency_key,
            event_type,
            order_id,
            event_time,
            cf_payment_id,
            payment_status,
        )
        sanitized_payload = sanitize_gateway_payload(payload)

        webhook_log, action = _claim_webhook_event(
            event_id=event_id,
            event_type=event_type,
            order_id=order_id,
            sanitized_payload=sanitized_payload,
            signature=signature,
        )

        if action == 'already_processed':
            logger.info("WEBHOOK_DUPLICATE_SKIPPED: event_id=%s type=%s", event_id, event_type)
            return Response({"status": "already_processed"}, status=status.HTTP_200_OK)
        if action == 'in_progress':
            logger.info("WEBHOOK_CONCURRENT_IN_PROGRESS: event_id=%s type=%s", event_id, event_type)
            return Response({"status": "in_progress"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        if event_type not in (
            'PAYMENT_SUCCESS_WEBHOOK',
            'PAYMENT_FAILED_WEBHOOK',
            'PAYMENT_USER_DROPPED_WEBHOOK',
        ):
            webhook_log.status = 'IGNORED'
            webhook_log.is_processed = True
            webhook_log.processed_at = timezone.now()
            webhook_log.save(update_fields=['status', 'is_processed', 'processed_at', 'updated_at'])
            logger.info("WEBHOOK_EVENT_IGNORED: event_id=%s type=%s", event_id, event_type)
            return Response({"status": "ignored"}, status=status.HTTP_200_OK)

        if not order_id:
            webhook_log.status = 'IGNORED'
            webhook_log.is_processed = True
            webhook_log.last_error = 'MISSING_ORDER_ID'
            webhook_log.processed_at = timezone.now()
            webhook_log.save(update_fields=['status', 'is_processed', 'last_error', 'processed_at', 'updated_at'])
            logger.warning("WEBHOOK_MISSING_ORDER_ID: event_id=%s type=%s", event_id, event_type)
            return Response({"status": "ignored"}, status=status.HTTP_200_OK)

        try:
            order = Order.objects.select_related('customer', 'package').get(order_id=order_id)
        except Order.DoesNotExist:
            webhook_log.status = 'UNKNOWN_ORDER'
            webhook_log.is_processed = False
            webhook_log.last_error = 'ORDER_NOT_FOUND'
            webhook_log.save(update_fields=['status', 'is_processed', 'last_error', 'updated_at'])
            logger.error("WEBHOOK_UNKNOWN_ORDER: event_id=%s order_id=%s type=%s", event_id, order_id, event_type)
            return Response({"status": "order_not_found"}, status=status.HTTP_404_NOT_FOUND)

        if event_type == 'PAYMENT_SUCCESS_WEBHOOK':
            if payment_status == 'SUCCESS':
                existing_payment = Payment.objects.filter(order=order).first()
                expected_cf_order_id = existing_payment.cashfree_order_id if existing_payment else None

                # Authoritative server-side verification OUTSIDE DB transaction locks.
                verification = cashfree_service.verify_order_status(
                    order.order_id,
                    expected_amount=order.total_amount,
                    expected_currency=order.currency,
                    expected_cf_order_id=expected_cf_order_id,
                )
                cf_status = verification.get('order_status')

                if cf_status in ('NETWORK_ERROR', 'API_ERROR', 'CONFIG_ERROR', 'UNKNOWN', 'ACTIVE', 'PENDING'):
                    webhook_log.status = 'FAILED_RETRYABLE'
                    webhook_log.is_processed = False
                    webhook_log.last_error = f"VERIFY_RETRYABLE:{cf_status}"
                    webhook_log.save(update_fields=['status', 'is_processed', 'last_error', 'updated_at'])
                    logger.warning(
                        "WEBHOOK_VERIFY_RETRYABLE: event_id=%s order=%s cf_status=%s",
                        event_id,
                        order.order_id,
                        cf_status,
                    )
                    return Response(
                        {"status": "retry_required", "reason": cf_status},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE,
                    )

                if is_verification_strictly_paid(verification):
                    order, newly_paid = mark_order_paid(
                        order,
                        verification,
                        cf_payment_id=cf_payment_id,
                        payment_method=payment_group,
                        changed_by='Cashfree Webhook',
                        signature_verified=True,
                        raw_event=payload,
                    )
                    webhook_log.status = 'PROCESSED'
                    webhook_log.is_processed = True
                    webhook_log.processed_at = timezone.now()
                    webhook_log.save(update_fields=['status', 'is_processed', 'processed_at', 'updated_at'])

                    # Recoverable side effects outside DB lock (also retries missing licence on paid order).
                    run_post_payment_side_effects(
                        order,
                        request=None,
                        actor='Cashfree Webhook',
                        dispatch_capi=newly_paid,
                    )
                    return Response({"status": "processed"}, status=status.HTTP_200_OK)

                if cf_status == 'PAID':
                    # Cashfree says PAID but amount/currency/order ID mismatch — refuse fulfilment.
                    mismatch_flags = [
                        flag
                        for flag in ('amount_matched', 'currency_matched', 'order_id_matched', 'cf_order_id_matched')
                        if not verification.get(flag)
                    ]
                    err_code = f"VERIFICATION_MISMATCH:{','.join(mismatch_flags)}"
                    webhook_log.status = 'IGNORED'
                    webhook_log.is_processed = False
                    webhook_log.last_error = err_code
                    webhook_log.save(update_fields=['status', 'is_processed', 'last_error', 'updated_at'])
                    logger.error(
                        "WEBHOOK_VERIFICATION_MISMATCH: event_id=%s order=%s details=%s",
                        event_id,
                        order.order_id,
                        err_code,
                    )
                    return Response({"status": "verification_mismatch"}, status=status.HTTP_200_OK)

                # Terminal non-paid status (EXPIRED / TERMINATED)
                webhook_log.status = 'PROCESSED'
                webhook_log.is_processed = True
                webhook_log.last_error = f"NON_PAID_ORDER_STATUS:{cf_status}"
                webhook_log.processed_at = timezone.now()
                webhook_log.save(update_fields=['status', 'is_processed', 'last_error', 'processed_at', 'updated_at'])
                logger.warning(
                    "WEBHOOK_NON_PAID_TERMINAL: event_id=%s order=%s cf_status=%s",
                    event_id,
                    order.order_id,
                    cf_status,
                )
                return Response({"status": "received"}, status=status.HTTP_200_OK)

            elif payment_status == 'PENDING':
                record_non_paid_attempt(
                    order,
                    'PENDING',
                    cf_payment_id=cf_payment_id,
                    payment_method=payment_group,
                    raw_event=payload,
                    signature_verified=True,
                )
            else:
                logger.warning(
                    "WEBHOOK_UNEXPECTED_PAYMENT_STATUS: event_id=%s order=%s type=%s payment_status=%s",
                    event_id,
                    order.order_id,
                    event_type,
                    payment_status,
                )

        elif event_type == 'PAYMENT_FAILED_WEBHOOK':
            record_non_paid_attempt(
                order,
                'FAILED',
                cf_payment_id=cf_payment_id,
                payment_method=payment_group,
                error_code=str(error_data.get('error_code') or 'PAYMENT_FAILED'),
                raw_event=payload,
                signature_verified=True,
            )

        elif event_type == 'PAYMENT_USER_DROPPED_WEBHOOK':
            record_non_paid_attempt(
                order,
                'USER_DROPPED',
                cf_payment_id=cf_payment_id,
                payment_method=payment_group,
                error_code=str(error_data.get('error_code') or 'USER_DROPPED'),
                raw_event=payload,
                signature_verified=True,
            )

        webhook_log.status = 'PROCESSED'
        webhook_log.is_processed = True
        webhook_log.processed_at = timezone.now()
        webhook_log.save(update_fields=['status', 'is_processed', 'processed_at', 'updated_at'])
        return Response({"status": "received"}, status=status.HTTP_200_OK)


class SimulatePaymentAPIView(APIView):
    """
    Local developer simulation endpoint.
    Strictly disabled when DEBUG=False, CASHFREE_ENV='production', or live keys are configured.
    """
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'payment_simulate'

    def post(self, request):
        try:
            cashfree_service = CashfreeService()
        except ValueError:
            return Response(
                {"error": "Simulation endpoint is disabled in this environment."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not cashfree_service.can_simulate:
            return Response(
                {"error": "Simulation endpoint is disabled in this environment."},
                status=status.HTTP_403_FORBIDDEN,
            )

        order_id = str(request.data.get('order_id') or '').strip()
        simulate_action = str(request.data.get('action') or 'success').strip().lower()

        try:
            order = Order.objects.select_related('customer', 'package').get(order_id=order_id)
        except Order.DoesNotExist:
            return Response({"error": "Order not found"}, status=status.HTTP_404_NOT_FOUND)

        if simulate_action == 'success':
            order, newly_paid = mark_order_paid(
                order,
                {
                    'order_status': 'PAID',
                    'order_amount': str(order.total_amount),
                    'order_currency': order.currency,
                    'amount_matched': True,
                    'currency_matched': True,
                    'order_id_matched': True,
                    'cf_order_id_matched': True,
                    'is_simulation': True,
                },
                payment_method='UPI (Test Simulation)',
                changed_by='Developer Simulation',
                signature_verified=True,
            )
            run_post_payment_side_effects(
                order,
                request=request,
                actor='Developer Simulation',
                dispatch_capi=newly_paid,
            )
            return Response({
                "success": True,
                "message": "Simulated payment successful.",
                "order_id": order.order_id,
                "status": "PAID",
            })

        record_non_paid_attempt(
            order,
            'FAILED',
            error_code='SIMULATION_CANCELLED',
            signature_verified=False,
        )
        return Response({
            "success": False,
            "message": "Simulated payment cancelled.",
            "order_id": order.order_id,
            "status": "FAILED",
        })
