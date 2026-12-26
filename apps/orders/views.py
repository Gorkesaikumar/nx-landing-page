import logging
import re
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.payments.models import Payment
from apps.payments.services.cashfree_service import CashfreeService
from apps.payments.services.fulfillment import (
    is_order_paid_or_fulfilled,
    is_verification_strictly_paid,
    mark_order_paid,
    run_post_payment_side_effects,
)
from apps.products.models import ProductPackage
from .models import Customer, Order, OrderStatusHistory
from .serializers import OrderCreateSerializer, OrderDetailSerializer

logger = logging.getLogger(__name__)


def _mask_mobile(mobile: str) -> str:
    digits = re.sub(r'\D', '', mobile or '')
    if len(digits) < 4:
        return '****'
    return f"******{digits[-4:]}"


def _mask_email(email: str) -> str:
    val = (email or '').strip()
    if '@' not in val:
        return '***'
    local, domain = val.split('@', 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def _remember_session_order(request, order_id: str) -> None:
    """Stores recently created order IDs in the buyer's session for confirmation view access."""
    try:
        recent = list(request.session.get('recent_order_ids', []))
        if order_id not in recent:
            recent.append(order_id)
            request.session['recent_order_ids'] = recent[-10:]
    except Exception:
        pass


def _build_return_url(request, order_id: str) -> str:
    return_url_base = (getattr(settings, 'CASHFREE_RETURN_URL_BASE', '') or '').strip().rstrip('/')
    if return_url_base:
        return f"{return_url_base}/order-confirmation/{order_id}/"
    return request.build_absolute_uri(f"/order-confirmation/{order_id}/")


def _public_verify_payload(order: Order, cf_status: str = None, message: str = '', success: bool = False) -> dict:
    """
    Returns a safe public payment-verification payload WITHOUT exposing
    customer PII (mobile, email, full street address) to callers who only know an order_id.
    """
    licence_ready = hasattr(order, 'license') and order.license is not None
    payload = {
        "success": success,
        "order_id": order.order_id,
        "status": order.status,
        "total_amount": str(order.total_amount),
        "currency": order.currency,
        "package_name": order.package_name,
        "paid_at": order.paid_at.isoformat() if order.paid_at else None,
        "licence_ready": licence_ready,
        "message": message,
    }
    if cf_status is not None:
        payload["cf_status"] = cf_status
    return payload


class LandingPageView(TemplateView):
    template_name = "landing.html"


class OrderConfirmationPageView(TemplateView):
    template_name = "order_confirmation.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        order_id = (kwargs.get('order_id') or self.request.GET.get('order_id') or '').strip()
        if order_id:
            try:
                order = Order.objects.select_related('customer', 'package', 'shipment', 'payment').get(order_id=order_id)
                session_orders = set(self.request.session.get('recent_order_ids', [])) if hasattr(self.request, 'session') else set()
                is_owner_session = order.order_id in session_orders

                # Server-side verify on return from Cashfree redirect (never trust URL params)
                if order.status == 'PENDING_PAYMENT':
                    try:
                        cashfree_service = CashfreeService()
                    except ValueError:
                        cashfree_service = None
                    if cashfree_service and cashfree_service.is_configured:
                        existing_payment = getattr(order, 'payment', None)
                        result = cashfree_service.verify_order_status(
                            order.order_id,
                            expected_amount=order.total_amount,
                            expected_currency=order.currency,
                            expected_cf_order_id=existing_payment.cashfree_order_id if existing_payment else None,
                        )
                        if is_verification_strictly_paid(result):
                            order, newly_paid = mark_order_paid(
                                order,
                                result,
                                changed_by='Cashfree Redirect Verification',
                                signature_verified=False,
                            )
                            run_post_payment_side_effects(
                                order,
                                request=self.request,
                                actor='Cashfree Redirect Verification',
                                dispatch_capi=newly_paid,
                            )
                        else:
                            ctx['cf_order_status'] = result.get('order_status')
                elif is_order_paid_or_fulfilled(order.status):
                    # Self-heal missing licence on already-paid orders without duplicating CAPI.
                    run_post_payment_side_effects(
                        order,
                        request=self.request,
                        actor='Cashfree Confirmation Self-Heal',
                        dispatch_capi=False,
                    )

                ctx['order'] = order
                ctx['is_owner_session'] = is_owner_session
                ctx['masked_mobile'] = _mask_mobile(order.customer.mobile_number)
                ctx['masked_email'] = _mask_email(order.customer.email)
            except Order.DoesNotExist:
                ctx['order_not_found'] = True
        return ctx


class OrderTrackingPageView(TemplateView):
    template_name = "order_tracking.html"


class OrderCreateAPIView(APIView):
    """
    Authoritative order creation endpoint.
    Computes pricing strictly on the backend, prevents duplicate orders via
    Idempotency-Key, and creates the Cashfree payment session outside DB locks.
    """
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'order_create'

    def post(self, request):
        serializer = OrderCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data

        # Validate active package AND active product; NEVER trust frontend amounts/currency.
        package_slug = (request.data.get('package_slug') or '').strip()
        package_qs = ProductPackage.objects.select_related('product').filter(
            is_active=True,
            product__is_active=True,
        )
        package = package_qs.filter(slug=package_slug).first() if package_slug else package_qs.first()
        if not package:
            return Response(
                {"error": "No active Nextora POS package is currently available for purchase."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if package.promotional_price is None or package.promotional_price <= Decimal('0.00'):
            logger.error("ORDER_CREATE_INVALID_PRICE: package=%s price=%s", package.slug, package.promotional_price)
            return Response(
                {"error": "Package pricing is currently unavailable. Please contact support."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_idem_key = (
            request.headers.get('Idempotency-Key')
            or request.headers.get('X-Idempotency-Key')
            or request.data.get('idempotency_key')
            or ''
        ).strip()
        idem_key = raw_idem_key[:100] if raw_idem_key else None

        # Validate Cashfree configuration BEFORE creating an orphaned order row.
        try:
            cashfree_service = CashfreeService()
        except ValueError:
            logger.error("ORDER_CREATE_GATEWAY_CONFIG_INVALID")
            return Response(
                {"error": "Payment gateway is temporarily unavailable. Please try again shortly."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        if not cashfree_service.is_configured and not cashfree_service.can_simulate:
            logger.error("CASHFREE_CONFIG_MISSING: Rejecting order create in env=%s", cashfree_service.env)
            return Response(
                {"error": "Payment gateway is not configured. Please contact support."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # Return existing order/session cleanly for idempotent retries / double-clicks.
        if idem_key:
            existing_order = Order.objects.select_related('payment').filter(idempotency_key=idem_key).first()
            if existing_order:
                existing_payment = getattr(existing_order, 'payment', None)
                if existing_payment and existing_payment.cashfree_payment_session_id and existing_payment.payment_status == 'INITIATED':
                    _remember_session_order(request, existing_order.order_id)
                    logger.info("ORDER_CREATE_IDEMPOTENT_REPLAY: order=%s", existing_order.order_id)
                    return Response({
                        "success": True,
                        "order_id": existing_order.order_id,
                        "total_amount": str(existing_order.total_amount),
                        "currency": existing_order.currency,
                        "payment_session_id": existing_payment.cashfree_payment_session_id,
                        "cf_order_id": existing_payment.cashfree_order_id,
                        "is_simulation": existing_payment.cashfree_payment_session_id.startswith('sim_session_'),
                        "cf_environment": cashfree_service.env,
                        "meta_event_id": existing_order.meta_event_id,
                        "idempotent_replay": True,
                    }, status=status.HTTP_200_OK)
                if is_order_paid_or_fulfilled(existing_order.status):
                    return Response(
                        {"success": False, "error": "This order has already been paid.", "order_id": existing_order.order_id, "status": existing_order.status},
                        status=status.HTTP_409_CONFLICT,
                    )

        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        ip_address = x_forwarded_for.split(',')[0].strip() if x_forwarded_for else request.META.get('REMOTE_ADDR')
        user_agent = request.META.get('HTTP_USER_AGENT', '')

        # Step 1: Short atomic DB transaction to create Customer + Order + initial Payment.
        order = None
        for _ in range(5):
            order_id = Order.generate_order_id()
            try:
                with transaction.atomic():
                    customer, _ = Customer.objects.update_or_create(
                        mobile_number=data['mobile_number'],
                        defaults={
                            'full_name': data['full_name'],
                            'email': data['email'],
                        },
                    )
                    order = Order.objects.create(
                        order_id=order_id,
                        customer=customer,
                        package=package,
                        package_name=package.name,
                        included_machine_title=package.included_machine_title,
                        base_amount=package.base_amount,
                        tax_amount=package.tax_amount,
                        delivery_fee=package.delivery_fee,
                        total_amount=package.promotional_price,
                        currency=package.currency,
                        status='PENDING_PAYMENT',
                        house_flat_no=data['house_flat_no'],
                        street_area=data['street_area'],
                        city=data['city'],
                        district=data['district'],
                        state=data['state'],
                        pincode=data['pincode'],
                        delivery_instructions=data.get('delivery_instructions', ''),
                        utm_source=data.get('utm_source'),
                        utm_medium=data.get('utm_medium'),
                        utm_campaign=data.get('utm_campaign'),
                        utm_term=data.get('utm_term'),
                        utm_content=data.get('utm_content'),
                        fbclid=data.get('fbclid'),
                        fbp=data.get('fbp'),
                        fbc=data.get('fbc'),
                        ip_address=ip_address,
                        user_agent=user_agent,
                        meta_event_id=data.get('meta_event_id') or f"purchase_{order_id}",
                        idempotency_key=idem_key,
                    )
                    OrderStatusHistory.objects.create(
                        order=order,
                        old_status="",
                        new_status="PENDING_PAYMENT",
                        changed_by="Customer Checkout",
                        notes="Order initiated via landing page checkout",
                    )
                    Payment.objects.create(
                        order=order,
                        payment_status='PENDING',
                        amount=order.total_amount,
                        currency=order.currency,
                    )
                break
            except IntegrityError:
                if idem_key:
                    existing_order = Order.objects.select_related('payment').filter(idempotency_key=idem_key).first()
                    if existing_order:
                        existing_payment = getattr(existing_order, 'payment', None)
                        if existing_payment and existing_payment.cashfree_payment_session_id:
                            return Response({
                                "success": True,
                                "order_id": existing_order.order_id,
                                "total_amount": str(existing_order.total_amount),
                                "currency": existing_order.currency,
                                "payment_session_id": existing_payment.cashfree_payment_session_id,
                                "cf_order_id": existing_payment.cashfree_order_id,
                                "is_simulation": existing_payment.cashfree_payment_session_id.startswith('sim_session_'),
                                "cf_environment": cashfree_service.env,
                                "meta_event_id": existing_order.meta_event_id,
                                "idempotent_replay": True,
                            }, status=status.HTTP_200_OK)
                        return Response(
                            {"error": "Duplicate order request is currently being processed. Please wait."},
                            status=status.HTTP_409_CONFLICT,
                        )
                continue

        if order is None:
            logger.error("ORDER_ID_GENERATION_EXHAUSTED")
            return Response(
                {"error": "Unable to generate a unique order ID. Please try again."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # Step 2: External Cashfree API call OUTSIDE any database transaction.
        return_url = _build_return_url(request, order.order_id)
        try:
            cf_session_data = cashfree_service.create_order_session(
                order,
                return_url,
                idempotency_key=idem_key or order.order_id,
            )
        except Exception:
            logger.error("ORDER_CREATE_SESSION_FAILED: order=%s", order.order_id)
            Payment.objects.filter(order=order, payment_status='PENDING').update(
                payment_status='FAILED',
                error_message='CASHFREE_SESSION_ERROR',
            )
            return Response(
                {"error": "Unable to start payment session. Please try again shortly."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # Step 3: Store validated Cashfree session details. Never mark order PAID here.
        Payment.objects.filter(order=order).update(
            cashfree_order_id=cf_session_data.get('cf_order_id'),
            cashfree_payment_session_id=cf_session_data.get('payment_session_id'),
            payment_status='INITIATED',
            amount=order.total_amount,
            currency=order.currency,
            gateway_response=cf_session_data.get('raw_response', {}),
        )
        _remember_session_order(request, order.order_id)
        logger.info("ORDER_CREATED: order=%s amount=%s currency=%s", order.order_id, order.total_amount, order.currency)

        return Response({
            "success": True,
            "order_id": order.order_id,
            "total_amount": str(order.total_amount),
            "currency": order.currency,
            "payment_session_id": cf_session_data['payment_session_id'],
            "cf_order_id": cf_session_data.get('cf_order_id'),
            "is_simulation": cf_session_data.get('is_simulation', False),
            "cf_environment": cf_session_data.get('cf_environment', cashfree_service.env),
            "meta_event_id": order.meta_event_id,
        }, status=status.HTTP_201_CREATED)


class OrderVerifyPaymentAPIView(APIView):
    """
    Server-side verification of order payment status.
    Verifies order_status == 'PAID', exact Decimal amount, currency, and order IDs.
    Returns a PII-safe status summary without leaking customer contact details.
    """
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'order_verify'

    def post(self, request, order_id):
        order = get_object_or_404(
            Order.objects.select_related('customer', 'package', 'payment'),
            order_id=order_id,
        )

        if is_order_paid_or_fulfilled(order.status):
            # Idempotently self-heal missing licence if prior issuance failed.
            run_post_payment_side_effects(
                order,
                request=request,
                actor='Cashfree Verify Self-Heal',
                dispatch_capi=False,
            )
            return Response(
                _public_verify_payload(
                    order,
                    cf_status='PAID',
                    message="Payment already confirmed.",
                    success=True,
                )
            )

        try:
            cashfree_service = CashfreeService()
        except ValueError:
            return Response(
                _public_verify_payload(
                    order,
                    cf_status='CONFIG_ERROR',
                    message="Payment verification is temporarily unavailable.",
                    success=False,
                ),
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        existing_payment = getattr(order, 'payment', None)
        expected_cf_order_id = existing_payment.cashfree_order_id if existing_payment else None

        verification_result = cashfree_service.verify_order_status(
            order.order_id,
            expected_amount=order.total_amount,
            expected_currency=order.currency,
            expected_cf_order_id=expected_cf_order_id,
        )
        cf_status = verification_result.get('order_status')

        if is_verification_strictly_paid(verification_result):
            order, newly_paid = mark_order_paid(
                order,
                verification_result,
                payment_method=verification_result.get('payment_method', ''),
                changed_by='Cashfree Server Verification',
                signature_verified=False,
            )
            run_post_payment_side_effects(
                order,
                request=request,
                actor='Cashfree Server Verification',
                dispatch_capi=newly_paid,
            )
            return Response(
                _public_verify_payload(
                    order,
                    cf_status='PAID',
                    message="Payment verified and order confirmed.",
                    success=True,
                )
            )

        if cf_status == 'PAID':
            logger.error("ORDER_VERIFY_MISMATCH: order=%s", order.order_id)
            return Response(
                _public_verify_payload(
                    order,
                    cf_status='VERIFICATION_MISMATCH',
                    message="Payment could not be verified due to a mismatch. Please contact support.",
                    success=False,
                ),
                status=status.HTTP_409_CONFLICT,
            )

        if cf_status in ('NETWORK_ERROR', 'API_ERROR', 'CONFIG_ERROR'):
            return Response(
                _public_verify_payload(
                    order,
                    cf_status=cf_status,
                    message="Payment gateway is temporarily unreachable. Please retry in a moment.",
                    success=False,
                ),
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response(
            _public_verify_payload(
                order,
                cf_status=cf_status,
                message="Payment is not yet confirmed or is still pending.",
                success=False,
            )
        )


class OrderTrackAPIView(APIView):
    """
    Public order tracking endpoint for customers.
    Requires matching order_id and 10-digit mobile number.
    """
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'order_track'

    def post(self, request):
        order_id = str(request.data.get('order_id') or '').strip()
        mobile_number = str(request.data.get('mobile_number') or '').strip()

        if not order_id or not mobile_number:
            return Response(
                {"error": "Please provide both Order ID and registered Mobile Number."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cleaned_mobile = re.sub(r'[\s\-\+\(\)]', '', mobile_number)
        if cleaned_mobile.startswith('91') and len(cleaned_mobile) == 12:
            cleaned_mobile = cleaned_mobile[2:]

        order = Order.objects.filter(
            order_id__iexact=order_id,
            customer__mobile_number=cleaned_mobile,
        ).select_related('customer', 'package', 'shipment').first()

        if not order:
            return Response(
                {"error": "No order found matching the provided Order ID and Mobile Number."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(OrderDetailSerializer(order).data)
