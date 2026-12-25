import json
import logging

from django.db import transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.analytics.services.meta_capi_service import MetaCAPIService
from apps.orders.models import Order, OrderStatusHistory
from .models import Payment, WebhookEvent
from .services.cashfree_service import CashfreeService

logger = logging.getLogger(__name__)


@method_decorator(csrf_exempt, name='dispatch')
class CashfreeWebhookAPIView(APIView):
    """
    Cashfree Payment Gateway Webhook Listener.
    1. Verifies HMAC-SHA256 signature on the raw request body (fails closed).
    2. Enforces idempotency via x-idempotency-key (fallback: type + order_id + event_time).
    3. Routes on payload.type then payment.payment_status enums.
    4. Re-verifies GET /pg/orders/{order_id} and order_amount before fulfilling.
    """
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        raw_body = request.body
        signature = request.headers.get('x-webhook-signature', '')
        timestamp = request.headers.get('x-webhook-timestamp', '')

        cashfree_service = CashfreeService()
        if not cashfree_service.verify_webhook_signature(signature, timestamp, raw_body):
            logger.warning("Rejected Cashfree webhook with invalid or missing signature.")
            return Response({"error": "Invalid signature"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            payload = json.loads(raw_body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return Response({"error": "Invalid JSON"}, status=status.HTTP_400_BAD_REQUEST)

        if not isinstance(payload, dict):
            return Response({"error": "Invalid payload"}, status=status.HTTP_400_BAD_REQUEST)

        event_type = payload.get('type') or 'UNKNOWN'
        event_time = payload.get('event_time') or ''
        data = payload.get('data') or {}
        order_data = data.get('order') or {}
        payment_data = data.get('payment') or {}
        error_data = data.get('error_details') or {}

        order_id = order_data.get('order_id')
        idempotency_key = request.headers.get('x-idempotency-key', '').strip()
        event_id = idempotency_key or f"{event_type}_{order_id}_{event_time}"

        # Idempotency check
        if WebhookEvent.objects.filter(event_id=event_id).exists():
            return Response({"status": "already_processed"}, status=status.HTTP_200_OK)

        webhook_log = WebhookEvent.objects.create(
            event_id=event_id,
            event_type=event_type,
            payload=payload,
            signature=signature,
            is_processed=False,
        )

        if not order_id:
            webhook_log.is_processed = True
            webhook_log.processed_at = timezone.now()
            webhook_log.save(update_fields=['is_processed', 'processed_at'])
            return Response({"status": "received"}, status=status.HTTP_200_OK)

        try:
            order = Order.objects.get(order_id=order_id)
        except Order.DoesNotExist:
            logger.error("Cashfree webhook received for unknown order_id=%s", order_id)
            return Response({"status": "received"}, status=status.HTTP_200_OK)

        payment_status = payment_data.get('payment_status')
        payment_group = payment_data.get('payment_group') or (
            payment_data.get('payment_method', {}).get('payment_method_type')
            if isinstance(payment_data.get('payment_method'), dict)
            else 'ONLINE'
        )
        cf_payment_id = str(payment_data.get('cf_payment_id', ''))

        if event_type == 'PAYMENT_SUCCESS_WEBHOOK':
            if payment_status == 'SUCCESS' and order.status != 'PAID':
                verification = cashfree_service.verify_order_status(
                    order.order_id,
                    expected_amount=order.total_amount,
                )
                if verification.get('order_status') == 'PAID' and verification.get('amount_matched'):
                    with transaction.atomic():
                        old_status = order.status
                        order.status = 'PAID'
                        order.paid_at = timezone.now()
                        order.save(update_fields=['status', 'paid_at', 'updated_at'])

                        payment, _ = Payment.objects.get_or_create(
                            order=order,
                            defaults={'amount': order.total_amount, 'currency': order.currency},
                        )
                        payment.payment_status = 'SUCCESS'
                        payment.cashfree_payment_id = cf_payment_id
                        payment.payment_method = str(payment_group or 'ONLINE')
                        payment.completed_at = timezone.now()
                        payment.gateway_response = payload
                        payment.signature_verified = True
                        payment.save()

                        OrderStatusHistory.objects.create(
                            order=order,
                            old_status=old_status,
                            new_status='PAID',
                            changed_by='Cashfree Webhook',
                            notes=f"Verified payment via {payment.payment_method}. Amount: ₹{order.total_amount}",
                        )

                        try:
                            MetaCAPIService().send_purchase_event(order, request=request)
                        except Exception:
                            logger.exception("Meta CAPI dispatch failed for order %s", order.order_id)

                        try:
                            from apps.licensing.services.licensing_service import ensure_license_for_paid_order
                            ensure_license_for_paid_order(order, actor='Cashfree Webhook')
                        except Exception:
                            logger.exception("Auto-licence issuance failed for order %s", order.order_id)
                else:
                    logger.warning(
                        "Cashfree webhook re-verify did not confirm PAID/amount for %s (status=%s, amount_matched=%s)",
                        order.order_id,
                        verification.get('order_status'),
                        verification.get('amount_matched'),
                    )
            elif payment_status == 'PENDING':
                # Late authorization — keep order PENDING_PAYMENT until final webhook
                Payment.objects.update_or_create(
                    order=order,
                    defaults={
                        'amount': order.total_amount,
                        'currency': order.currency,
                        'cashfree_payment_id': cf_payment_id,
                        'payment_status': 'PENDING',
                        'payment_method': str(payment_group or 'ONLINE'),
                        'signature_verified': True,
                        'gateway_response': payload,
                    },
                )

        elif event_type == 'PAYMENT_FAILED_WEBHOOK' and order.status != 'PAID':
            Payment.objects.update_or_create(
                order=order,
                defaults={
                    'amount': order.total_amount,
                    'currency': order.currency,
                    'cashfree_payment_id': cf_payment_id,
                    'payment_status': 'FAILED',
                    'payment_method': str(payment_group or 'ONLINE'),
                    'error_message': str(error_data.get('error_code') or 'PAYMENT_FAILED'),
                    'signature_verified': True,
                    'gateway_response': payload,
                },
            )

        elif event_type == 'PAYMENT_USER_DROPPED_WEBHOOK' and order.status != 'PAID':
            Payment.objects.update_or_create(
                order=order,
                defaults={
                    'amount': order.total_amount,
                    'currency': order.currency,
                    'cashfree_payment_id': cf_payment_id,
                    'payment_status': 'USER_DROPPED',
                    'payment_method': str(payment_group or 'ONLINE'),
                    'signature_verified': True,
                    'gateway_response': payload,
                },
            )

        webhook_log.is_processed = True
        webhook_log.processed_at = timezone.now()
        webhook_log.save(update_fields=['is_processed', 'processed_at'])

        return Response({"status": "received"}, status=status.HTTP_200_OK)


class SimulatePaymentAPIView(APIView):
    """
    Local developer simulation endpoint.
    Strictly disabled when DEBUG=False, CASHFREE_ENV='production', or live keys are configured.
    """
    def post(self, request):
        cashfree_service = CashfreeService()
        if not cashfree_service.can_simulate:
            return Response(
                {"error": "Simulation endpoint is disabled in this environment."},
                status=status.HTTP_403_FORBIDDEN,
            )

        order_id = request.data.get('order_id')
        simulate_action = request.data.get('action', 'success')

        try:
            order = Order.objects.get(order_id=order_id)
        except Order.DoesNotExist:
            return Response({"error": "Order not found"}, status=status.HTTP_404_NOT_FOUND)

        if simulate_action == 'success':
            with transaction.atomic():
                old_status = order.status
                order.status = 'PAID'
                order.paid_at = timezone.now()
                order.save(update_fields=['status', 'paid_at', 'updated_at'])

                payment, _ = Payment.objects.get_or_create(
                    order=order,
                    defaults={'amount': order.total_amount, 'currency': order.currency},
                )
                payment.payment_status = 'SUCCESS'
                payment.payment_method = 'UPI (Test Simulation)'
                payment.completed_at = timezone.now()
                payment.signature_verified = True
                payment.save()

                OrderStatusHistory.objects.create(
                    order=order,
                    old_status=old_status,
                    new_status='PAID',
                    changed_by='Developer Simulation',
                    notes="Simulated payment success for sandbox testing",
                )

                try:
                    MetaCAPIService().send_purchase_event(order, request=request)
                except Exception:
                    pass

            return Response({
                "success": True,
                "message": "Simulated payment successful.",
                "order_id": order.order_id,
                "status": "PAID",
            })

        if hasattr(order, 'payment'):
            order.payment.payment_status = 'FAILED'
            order.payment.error_message = 'SIMULATION_CANCELLED'
            order.payment.save()
        return Response({
            "success": False,
            "message": "Simulated payment cancelled.",
            "order_id": order.order_id,
            "status": "FAILED",
        })
