import logging

from django.db import transaction
from django.utils import timezone

from apps.analytics.services.meta_capi_service import MetaCAPIService
from apps.orders.models import Order, OrderStatusHistory
from apps.payments.models import Payment
from .cashfree_service import sanitize_gateway_payload

logger = logging.getLogger(__name__)

# Orders in any of these states are considered paid/fulfilled and must NEVER be
# downgraded by late or out-of-order payment callbacks.
PAID_OR_FULFILLED_STATUSES = frozenset({
    'PAID',
    'PROCESSING',
    'PACKED',
    'SHIPPED',
    'OUT_FOR_DELIVERY',
    'DELIVERED',
    'REFUNDED',
})


def is_order_paid_or_fulfilled(order_status: str) -> bool:
    return (order_status or '').upper() in PAID_OR_FULFILLED_STATUSES


def is_verification_strictly_paid(verification_result: dict) -> bool:
    """True only when Cashfree confirms PAID AND all integrity checks match."""
    if not isinstance(verification_result, dict):
        return False
    return (
        verification_result.get('order_status') == 'PAID'
        and verification_result.get('amount_matched') is True
        and verification_result.get('currency_matched', False) is True
        and verification_result.get('order_id_matched', False) is True
        and verification_result.get('cf_order_id_matched', False) is True
    )


def mark_order_paid(
    order: Order,
    verification_result: dict,
    *,
    cf_payment_id: str = '',
    payment_method: str = '',
    changed_by: str = 'Cashfree Server Verification',
    signature_verified: bool = False,
    raw_event: dict = None,
):
    """
    Atomically transitions an eligible order to PAID under a row lock.
    Returns (order, newly_paid). External side effects (licence issuance, Meta CAPI)
    MUST be executed outside this transaction via `run_post_payment_side_effects`.
    """
    now = timezone.now()
    sanitized_verify = sanitize_gateway_payload(verification_result)
    sanitized_event = sanitize_gateway_payload(raw_event) if raw_event else None

    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order.pk)

        if is_order_paid_or_fulfilled(locked_order.status):
            # Already paid/fulfilled — never downgrade or duplicate history.
            if signature_verified:
                payment = Payment.objects.filter(order=locked_order).first()
                if payment and not payment.signature_verified:
                    payment.signature_verified = True
                    payment.save(update_fields=['signature_verified'])
            return locked_order, False

        if locked_order.status != 'PENDING_PAYMENT':
            logger.error(
                "ORDER_INVALID_TRANSITION: refused %s -> PAID for order=%s",
                locked_order.status,
                locked_order.order_id,
            )
            return locked_order, False

        old_status = locked_order.status
        locked_order.status = 'PAID'
        locked_order.paid_at = locked_order.paid_at or now
        locked_order.save(update_fields=['status', 'paid_at', 'updated_at'])

        payment, _ = Payment.objects.select_for_update().get_or_create(
            order=locked_order,
            defaults={'amount': locked_order.total_amount, 'currency': locked_order.currency},
        )
        payment.payment_status = 'SUCCESS'
        if cf_payment_id:
            payment.cashfree_payment_id = str(cf_payment_id)[:100]
        if verification_result.get('cf_order_id') and not payment.cashfree_order_id:
            payment.cashfree_order_id = str(verification_result['cf_order_id'])[:100]
        if payment_method:
            payment.payment_method = str(payment_method)[:50]
        elif not payment.payment_method:
            payment.payment_method = 'ONLINE'
        payment.completed_at = payment.completed_at or now
        payment.signature_verified = bool(payment.signature_verified or signature_verified)
        payment.error_message = ''

        existing_resp = payment.gateway_response if isinstance(payment.gateway_response, dict) else {}
        merged_resp = {
            **existing_resp,
            'verification': sanitized_verify,
        }
        if sanitized_event:
            merged_resp['webhook_event'] = sanitized_event
        payment.gateway_response = merged_resp
        payment.save()

        OrderStatusHistory.objects.create(
            order=locked_order,
            old_status=old_status,
            new_status='PAID',
            changed_by=changed_by,
            notes=f"Verified payment via {payment.payment_method}. Amount: {locked_order.currency} {locked_order.total_amount}",
        )

        logger.info(
            "ORDER_PAYMENT_CONFIRMED: order=%s old_status=%s new_status=PAID method=%s by=%s",
            locked_order.order_id,
            old_status,
            payment.payment_method,
            changed_by,
        )
        return locked_order, True


def record_non_paid_attempt(
    order: Order,
    new_payment_status: str,
    *,
    cf_payment_id: str = '',
    payment_method: str = '',
    error_code: str = '',
    raw_event: dict = None,
    signature_verified: bool = False,
):
    """
    Records a PENDING, FAILED, or USER_DROPPED payment attempt without ever
    downgrading a PAID/fulfilled order or corrupting a SUCCESS payment record.
    Order.status remains PENDING_PAYMENT so customer retries and late successes work.
    """
    allowed = ('PENDING', 'FAILED', 'USER_DROPPED')
    if new_payment_status not in allowed:
        logger.warning("PAYMENT_INVALID_STATUS_IGNORED: order=%s status=%s", order.order_id, new_payment_status)
        return False

    sanitized_event = sanitize_gateway_payload(raw_event) if raw_event else None

    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        if is_order_paid_or_fulfilled(locked_order.status):
            logger.info(
                "PAYMENT_DOWNGRADE_PREVENTED: order=%s order_status=%s ignored=%s",
                locked_order.order_id,
                locked_order.status,
                new_payment_status,
            )
            return False

        payment, _ = Payment.objects.select_for_update().get_or_create(
            order=locked_order,
            defaults={'amount': locked_order.total_amount, 'currency': locked_order.currency},
        )
        if payment.payment_status == 'SUCCESS':
            logger.info(
                "PAYMENT_SUCCESS_PROTECTED: order=%s ignored=%s",
                locked_order.order_id,
                new_payment_status,
            )
            return False

        # Do not let an older FAILED attempt overwrite a newer PENDING attempt from a different payment ID
        if (
            payment.payment_status == 'PENDING'
            and new_payment_status in ('FAILED', 'USER_DROPPED')
            and payment.cashfree_payment_id
            and cf_payment_id
            and str(payment.cashfree_payment_id) != str(cf_payment_id)
        ):
            logger.info(
                "PAYMENT_STALE_ATTEMPT_IGNORED: order=%s current_cf_id=%s incoming_cf_id=%s incoming_status=%s",
                locked_order.order_id,
                payment.cashfree_payment_id,
                cf_payment_id,
                new_payment_status,
            )
            return False

        payment.payment_status = new_payment_status
        if cf_payment_id:
            payment.cashfree_payment_id = str(cf_payment_id)[:100]
        if payment_method:
            payment.payment_method = str(payment_method)[:50]
        if error_code:
            payment.error_message = str(error_code)[:200]
        payment.signature_verified = bool(payment.signature_verified or signature_verified)

        if sanitized_event:
            existing_resp = payment.gateway_response if isinstance(payment.gateway_response, dict) else {}
            payment.gateway_response = {
                **existing_resp,
                'last_non_paid_event': sanitized_event,
            }
        payment.save()

        logger.info(
            "PAYMENT_ATTEMPT_RECORDED: order=%s payment_status=%s error_code=%s",
            locked_order.order_id,
            new_payment_status,
            error_code or 'NONE',
        )
        return True


def run_post_payment_side_effects(order: Order, request=None, actor: str = 'Cashfree Verified', dispatch_capi: bool = True):
    """
    Executes recoverable, idempotent post-payment operations OUTSIDE the main
    payment database transaction so failures never lose the confirmed payment.
    """
    licence_obj = None
    if not is_order_paid_or_fulfilled(order.status):
        return licence_obj

    try:
        from apps.licensing.services.licensing_service import ensure_license_for_paid_order
        licence_obj = ensure_license_for_paid_order(order, actor=actor)
        if licence_obj:
            logger.info("LICENCE_ENSURED: order=%s license_id=%s", order.order_id, licence_obj.license_uuid)
    except Exception:
        logger.exception("LICENCE_ISSUANCE_FAILED: order=%s (recoverable via reconciliation)", order.order_id)

    try:
        from apps.accounts.services import ensure_subscription_for_paid_order
        sub_obj = ensure_subscription_for_paid_order(order, actor=actor)
        if sub_obj:
            logger.info("SUBSCRIPTION_ENSURED: order=%s sub_id=%s", order.order_id, sub_obj.subscription_uuid)
    except Exception:
        logger.exception("SUBSCRIPTION_ISSUANCE_FAILED: order=%s (recoverable via reconciliation)", order.order_id)

    if dispatch_capi:
        try:
            MetaCAPIService().send_purchase_event(order, request=request)
        except Exception:
            logger.exception("META_CAPI_DISPATCH_FAILED: order=%s", order.order_id)

    return licence_obj
