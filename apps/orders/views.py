import logging
import re

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.analytics.services.meta_capi_service import MetaCAPIService
from apps.payments.models import Payment
from apps.payments.services.cashfree_service import CashfreeService
from apps.products.models import ProductPackage
from .models import Customer, Order, OrderStatusHistory
from .serializers import OrderCreateSerializer, OrderDetailSerializer

logger = logging.getLogger(__name__)


def _mark_order_paid_from_verification(order, verification_result, request=None):
    """Idempotently transitions an order to PAID after authoritative Cashfree verification."""
    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        if locked_order.status == 'PAID':
            return locked_order

        old_status = locked_order.status
        locked_order.status = 'PAID'
        locked_order.paid_at = timezone.now()
        locked_order.save(update_fields=['status', 'paid_at', 'updated_at'])

        payment, _ = Payment.objects.get_or_create(
            order=locked_order,
            defaults={'amount': locked_order.total_amount, 'currency': locked_order.currency},
        )
        payment.payment_status = 'SUCCESS'
        payment.completed_at = timezone.now()
        payment.gateway_response = verification_result
        payment.save()

        OrderStatusHistory.objects.create(
            order=locked_order,
            old_status=old_status,
            new_status='PAID',
            changed_by='Cashfree Server Verification',
            notes=f"Verified amount ₹{locked_order.total_amount}",
        )

        try:
            MetaCAPIService().send_purchase_event(locked_order, request=request)
        except Exception:
            logger.exception("Meta CAPI dispatch failed for order %s", locked_order.order_id)

        try:
            from apps.licensing.services.licensing_service import ensure_license_for_paid_order
            ensure_license_for_paid_order(locked_order, actor='Cashfree Server Verification')
        except Exception:
            logger.exception("Auto-licence issuance failed for order %s", locked_order.order_id)

        return locked_order


class LandingPageView(TemplateView):
    template_name = "landing.html"


class OrderConfirmationPageView(TemplateView):
    template_name = "order_confirmation.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        order_id = kwargs.get('order_id') or self.request.GET.get('order_id')
        if order_id:
            try:
                order = Order.objects.select_related('customer', 'package', 'shipment').get(order_id=order_id)
                # Server-side verify on return from Cashfree redirect (never trust URL params)
                if order.status == 'PENDING_PAYMENT':
                    cashfree_service = CashfreeService()
                    if cashfree_service.is_configured:
                        result = cashfree_service.verify_order_status(
                            order.order_id,
                            expected_amount=order.total_amount,
                        )
                        if result.get('order_status') == 'PAID' and result.get('amount_matched'):
                            order = _mark_order_paid_from_verification(order, result, request=self.request)
                        else:
                            ctx['cf_order_status'] = result.get('order_status')
                ctx['order'] = order
            except Order.DoesNotExist:
                ctx['order_not_found'] = True
        return ctx


class OrderTrackingPageView(TemplateView):
    template_name = "order_tracking.html"


class OrderCreateAPIView(APIView):
    """
    Authoritative order creation endpoint.
    Computes pricing strictly on the backend, saves customer & address,
    and initializes Cashfree payment session.
    """
    @transaction.atomic
    def post(self, request):
        serializer = OrderCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data

        package = ProductPackage.objects.filter(is_active=True).first()
        if not package:
            return Response(
                {"error": "No active Nextora POS package is currently available for purchase."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        customer, _ = Customer.objects.update_or_create(
            mobile_number=data['mobile_number'],
            defaults={
                'full_name': data['full_name'],
                'email': data['email'],
            },
        )

        order_id = Order.generate_order_id()

        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        ip_address = x_forwarded_for.split(',')[0].strip() if x_forwarded_for else request.META.get('REMOTE_ADDR')
        user_agent = request.META.get('HTTP_USER_AGENT', '')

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
        )

        OrderStatusHistory.objects.create(
            order=order,
            old_status="",
            new_status="PENDING_PAYMENT",
            changed_by="Customer Checkout",
            notes="Order initiated via landing page checkout",
        )

        cashfree_service = CashfreeService()
        return_url_base = getattr(settings, 'CASHFREE_RETURN_URL_BASE', '').strip().rstrip('/')
        if return_url_base:
            return_url = f"{return_url_base}/order-confirmation/{order.order_id}/"
        else:
            return_url = request.build_absolute_uri(f"/order-confirmation/{order.order_id}/")

        try:
            cf_session_data = cashfree_service.create_order_session(order, return_url)
        except Exception as exc:
            logger.error("Order %s session creation failed: %s", order.order_id, exc)
            return Response(
                {"error": "Unable to start payment session. Please try again shortly."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        Payment.objects.update_or_create(
            order=order,
            defaults={
                'cashfree_order_id': cf_session_data.get('cf_order_id'),
                'cashfree_payment_session_id': cf_session_data.get('payment_session_id'),
                'payment_status': 'INITIATED',
                'amount': order.total_amount,
                'currency': order.currency,
                'gateway_response': cf_session_data.get('raw_response', {}),
            },
        )

        return Response({
            "success": True,
            "order_id": order.order_id,
            "total_amount": float(order.total_amount),
            "currency": order.currency,
            "payment_session_id": cf_session_data['payment_session_id'],
            "cf_order_id": cf_session_data.get('cf_order_id'),
            "is_simulation": cf_session_data.get('is_simulation', False),
            "cf_environment": cf_session_data.get('cf_environment', 'sandbox'),
            "meta_event_id": order.meta_event_id,
        }, status=status.HTTP_201_CREATED)


class OrderVerifyPaymentAPIView(APIView):
    """
    Server-side verification of order payment status.
    Verifies both order_status == 'PAID' and authoritative amount match.
    """
    def post(self, request, order_id):
        order = get_object_or_404(Order, order_id=order_id)

        if order.status == 'PAID':
            return Response({
                "success": True,
                "status": "PAID",
                "message": "Payment already confirmed.",
                "order": OrderDetailSerializer(order).data,
            })

        cashfree_service = CashfreeService()
        verification_result = cashfree_service.verify_order_status(
            order.order_id,
            expected_amount=order.total_amount,
        )
        cf_status = verification_result.get('order_status')
        amount_matched = verification_result.get('amount_matched', False)

        if cf_status == 'PAID' and amount_matched:
            order = _mark_order_paid_from_verification(order, verification_result, request=request)
            return Response({
                "success": True,
                "status": "PAID",
                "message": "Payment verified and order confirmed.",
                "order": OrderDetailSerializer(order).data,
            })

        return Response({
            "success": False,
            "status": order.status,
            "cf_status": cf_status,
            "message": "Payment is not yet confirmed or is still pending.",
        })


class OrderTrackAPIView(APIView):
    """
    Public order tracking endpoint for customers.
    Requires matching order_id and 10-digit mobile number.
    """
    def post(self, request):
        order_id = request.data.get('order_id', '').strip()
        mobile_number = request.data.get('mobile_number', '').strip()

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
