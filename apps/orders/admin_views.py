import csv
import re

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.db.models import Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from apps.orders.models import Customer, Order, OrderStatusHistory
from apps.products.models import ProductPackage
from apps.shipping.models import Shipment

PAID_STATUSES = [
    'PAID',
    'PROCESSING',
    'PACKED',
    'SHIPPED',
    'OUT_FOR_DELIVERY',
    'DELIVERED',
]


def _staff_required_redirect(request):
    """Redirects unauthenticated or non-staff users to the admin login page."""
    if not request.user.is_authenticated or not request.user.is_staff:
        next_url = request.get_full_path()
        return redirect(f"/admin-portal/login/?next={next_url}")
    return None


class AdminLoginView(View):
    template_name = "admin/login.html"

    def get(self, request):
        if request.user.is_authenticated and request.user.is_staff:
            return redirect('/admin-portal/')
        return render(request, self.template_name, {
            'next': request.GET.get('next', '/admin-portal/'),
        })

    def post(self, request):
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        next_url = request.POST.get('next', '/admin-portal/').strip() or '/admin-portal/'

        if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            next_url = '/admin-portal/'

        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_active and user.is_staff:
            login(request, user)
            return redirect(next_url)

        return render(request, self.template_name, {
            'error': 'Invalid credentials or this account does not have staff access.',
            'username': username,
            'next': next_url,
        }, status=401)


class AdminLogoutView(View):
    def post(self, request):
        logout(request)
        return redirect('/admin-portal/login/')

    def get(self, request):
        logout(request)
        return redirect('/admin-portal/login/')


class AdminOrderDashboardView(View):
    template_name = "admin/order_dashboard.html"

    def get(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        active_view = request.GET.get('view', 'orders')  # orders | members | pending | shipped
        status_filter = request.GET.get('status', 'ALL')
        search_query = request.GET.get('q', '').strip()

        orders_qs = (
            Order.objects.select_related('customer', 'package', 'shipment', 'payment')
            .prefetch_related('status_history')
            .all()
        )

        # Sidebar view scoping
        if active_view == 'members':
            orders_qs = orders_qs.filter(status__in=PAID_STATUSES)
        elif active_view == 'pending':
            orders_qs = orders_qs.filter(status__in=['PAID', 'PROCESSING', 'PACKED'])
        elif active_view == 'shipped':
            orders_qs = orders_qs.filter(status__in=['SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED'])

        # Status chip filter
        if status_filter and status_filter != 'ALL':
            orders_qs = orders_qs.filter(status=status_filter)

        # Search across order, buyer, contact, address, AWB
        if search_query:
            orders_qs = orders_qs.filter(
                Q(order_id__icontains=search_query)
                | Q(customer__full_name__icontains=search_query)
                | Q(customer__mobile_number__icontains=search_query)
                | Q(customer__email__icontains=search_query)
                | Q(city__icontains=search_query)
                | Q(state__icontains=search_query)
                | Q(pincode__icontains=search_query)
                | Q(shipment__tracking_id__icontains=search_query)
            )

        # Core summary metrics (numbers only)
        all_paid = Order.objects.filter(status__in=PAID_STATUSES)
        total_orders = Order.objects.count()
        paid_orders_count = all_paid.count()
        purchased_members_count = all_paid.values('customer_id').distinct().count()
        total_revenue = all_paid.aggregate(total=Sum('total_amount'))['total'] or 0
        pending_shipments = Order.objects.filter(status__in=['PAID', 'PROCESSING', 'PACKED']).count()
        shipped_orders = Order.objects.filter(status__in=['SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED']).count()
        pending_payment_count = Order.objects.filter(status='PENDING_PAYMENT').count()
        checkout_available = ProductPackage.objects.filter(is_active=True, product__is_active=True).exists()

        context = {
            'orders': orders_qs[:200],
            'result_count': orders_qs.count(),
            'active_view': active_view,
            'current_status': status_filter,
            'search_query': search_query,
            'purchased_members_count': purchased_members_count,
            'paid_orders_count': paid_orders_count,
            'total_orders': total_orders,
            'total_revenue': total_revenue,
            'pending_shipments': pending_shipments,
            'shipped_orders': shipped_orders,
            'pending_payment_count': pending_payment_count,
            'checkout_available': checkout_available,
            'status_choices': Order.STATUS_CHOICES,
            'courier_choices': Shipment.COURIER_CHOICES,
            'paid_statuses': PAID_STATUSES,
            'admin_user_label': request.user.get_full_name() or request.user.username,
        }
        return render(request, self.template_name, context)

    def post(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        action = request.POST.get('action')
        order_id = request.POST.get('order_id')
        order = get_object_or_404(Order, order_id=order_id)
        actor = request.user.get_full_name() or request.user.username

        if action == 'update_status':
            new_status = request.POST.get('new_status')
            admin_notes = request.POST.get('notes', '').strip() or 'Status updated from admin portal'
            if new_status and new_status in dict(Order.STATUS_CHOICES):
                old_status = order.status
                order.status = new_status
                if new_status == 'PAID' and not order.paid_at:
                    order.paid_at = timezone.now()
                elif new_status == 'SHIPPED' and not order.dispatched_at:
                    order.dispatched_at = timezone.now()
                elif new_status == 'DELIVERED' and not order.delivered_at:
                    order.delivered_at = timezone.now()
                order.save()

                OrderStatusHistory.objects.create(
                    order=order,
                    old_status=old_status,
                    new_status=new_status,
                    changed_by=actor,
                    notes=admin_notes,
                )
                messages.success(request, f"Updated {order.order_id} to {order.get_status_display()}.")

        elif action == 'update_shipment':
            courier = request.POST.get('courier_company', 'Delhivery')
            tracking_id = request.POST.get('tracking_id', '').strip()
            notes = request.POST.get('notes', '').strip()

            if tracking_id:
                Shipment.objects.update_or_create(
                    order=order,
                    defaults={
                        'courier_company': courier,
                        'tracking_id': tracking_id,
                        'admin_notes': notes,
                        'current_shipping_status': 'IN_TRANSIT',
                        'dispatch_date': timezone.now().date(),
                    },
                )

                if order.status in ('PAID', 'PROCESSING', 'PACKED'):
                    old_status = order.status
                    order.status = 'SHIPPED'
                    order.dispatched_at = timezone.now()
                    order.save(update_fields=['status', 'dispatched_at', 'updated_at'])

                    OrderStatusHistory.objects.create(
                        order=order,
                        old_status=old_status,
                        new_status='SHIPPED',
                        changed_by=actor,
                        notes=f"Dispatched via {courier} (AWB: {tracking_id})",
                    )

                messages.success(request, f"Saved shipment details for {order.order_id}.")
            else:
                messages.error(request, "Enter a valid courier tracking ID (AWB).")

        view_param = request.POST.get('active_view', 'orders')
        status_param = request.POST.get('current_status', 'ALL')
        return redirect(f"/admin-portal/?view={view_param}&status={status_param}")


class AdminOrderDetailAPIView(View):
    """Returns full buyer, address, payment, attribution, shipment, and audit history for one order."""

    def get(self, request, order_id):
        if not request.user.is_authenticated or not request.user.is_staff:
            return JsonResponse({'error': 'Authentication required'}, status=401)

        order = get_object_or_404(
            Order.objects.select_related('customer', 'package', 'shipment', 'payment')
            .prefetch_related('status_history'),
            order_id=order_id,
        )

        payment = getattr(order, 'payment', None)
        shipment = getattr(order, 'shipment', None)

        return JsonResponse({
            'order_id': order.order_id,
            'status': order.status,
            'status_label': order.get_status_display(),
            'package_name': order.package_name,
            'included_machine_title': order.included_machine_title,
            'base_amount': str(order.base_amount),
            'tax_amount': str(order.tax_amount),
            'delivery_fee': str(order.delivery_fee),
            'total_amount': str(order.total_amount),
            'currency': order.currency,
            'created_at': timezone.localtime(order.created_at).strftime('%d %b %Y, %I:%M %p'),
            'paid_at': timezone.localtime(order.paid_at).strftime('%d %b %Y, %I:%M %p') if order.paid_at else '',
            'dispatched_at': timezone.localtime(order.dispatched_at).strftime('%d %b %Y, %I:%M %p') if order.dispatched_at else '',
            'delivered_at': timezone.localtime(order.delivered_at).strftime('%d %b %Y, %I:%M %p') if order.delivered_at else '',
            'customer': {
                'full_name': order.customer.full_name,
                'mobile_number': order.customer.mobile_number,
                'email': order.customer.email,
                'whatsapp_url': f"https://wa.me/91{re.sub(r'\\D', '', order.customer.mobile_number)[-10:]}",
            },
            'address': {
                'house_flat_no': order.house_flat_no,
                'street_area': order.street_area,
                'city': order.city,
                'district': order.district,
                'state': order.state,
                'pincode': order.pincode,
                'delivery_instructions': order.delivery_instructions or '',
                'formatted': order.formatted_address,
            },
            'payment': {
                'status': payment.payment_status if payment else 'NOT_INITIATED',
                'method': payment.payment_method if payment and payment.payment_method else '—',
                'cashfree_order_id': payment.cashfree_order_id if payment and payment.cashfree_order_id else '—',
                'cashfree_payment_id': payment.cashfree_payment_id if payment and payment.cashfree_payment_id else '—',
                'signature_verified': bool(payment.signature_verified) if payment else False,
                'error_message': payment.error_message if payment and payment.error_message else '',
            },
            'shipment': {
                'courier_company': shipment.courier_company if shipment else '',
                'tracking_id': shipment.tracking_id if shipment else '',
                'tracking_url': shipment.tracking_url if shipment else '',
                'dispatch_date': str(shipment.dispatch_date) if shipment and shipment.dispatch_date else '',
                'admin_notes': shipment.admin_notes if shipment else '',
            },
            'attribution': {
                'utm_source': order.utm_source or '—',
                'utm_medium': order.utm_medium or '—',
                'utm_campaign': order.utm_campaign or '—',
                'utm_term': order.utm_term or '—',
                'utm_content': order.utm_content or '—',
                'fbclid': order.fbclid or '—',
                'ip_address': order.ip_address or '—',
            },
            'history': [
                {
                    'old_status': h.old_status or 'NEW',
                    'new_status': h.new_status,
                    'changed_by': h.changed_by,
                    'notes': h.notes,
                    'created_at': timezone.localtime(h.created_at).strftime('%d %b %Y, %I:%M %p'),
                }
                for h in order.status_history.all()
            ],
        })


class AdminExportCSVView(View):
    """Exports filtered orders and complete member details as CSV."""

    def get(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        active_view = request.GET.get('view', 'orders')
        status_filter = request.GET.get('status', 'ALL')

        qs = Order.objects.select_related('customer', 'shipment', 'payment').all()
        if active_view == 'members':
            qs = qs.filter(status__in=PAID_STATUSES)
        elif active_view == 'pending':
            qs = qs.filter(status__in=['PAID', 'PROCESSING', 'PACKED'])
        elif active_view == 'shipped':
            qs = qs.filter(status__in=['SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED'])

        if status_filter and status_filter != 'ALL':
            qs = qs.filter(status=status_filter)

        response = HttpResponse(content_type='text/csv')
        filename = f"nextora-purchases-{timezone.now().strftime('%Y%m%d')}.csv"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow([
            'Order ID', 'Created At', 'Order Status', 'Paid At',
            'Member Name', 'Mobile', 'Email',
            'House/Flat', 'Street/Area', 'City', 'District', 'State', 'PIN Code', 'Instructions',
            'Package', 'Base Amount', 'GST', 'Total Amount', 'Currency',
            'Payment Status', 'Payment Method', 'Cashfree Order ID', 'Cashfree Payment ID',
            'Courier', 'Tracking AWB', 'UTM Source', 'UTM Campaign', 'FBCLID',
        ])

        for o in qs:
            pay = getattr(o, 'payment', None)
            ship = getattr(o, 'shipment', None)
            writer.writerow([
                o.order_id,
                timezone.localtime(o.created_at).strftime('%Y-%m-%d %H:%M:%S'),
                o.status,
                timezone.localtime(o.paid_at).strftime('%Y-%m-%d %H:%M:%S') if o.paid_at else '',
                o.customer.full_name,
                o.customer.mobile_number,
                o.customer.email,
                o.house_flat_no,
                o.street_area,
                o.city,
                o.district,
                o.state,
                o.pincode,
                o.delivery_instructions,
                o.package_name,
                o.base_amount,
                o.tax_amount,
                o.total_amount,
                o.currency,
                pay.payment_status if pay else '',
                pay.payment_method if pay else '',
                pay.cashfree_order_id if pay else '',
                pay.cashfree_payment_id if pay else '',
                ship.courier_company if ship else '',
                ship.tracking_id if ship else '',
                o.utm_source or '',
                o.utm_campaign or '',
                o.fbclid or '',
            ])

        return response


class AdminPrintInvoiceView(View):
    """Renders printable dispatch invoice & packing slip (staff only)."""

    def get(self, request, order_id):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        order = get_object_or_404(
            Order.objects.select_related('customer', 'package', 'shipment', 'payment'),
            order_id=order_id,
        )
        return render(request, "admin/print_invoice.html", {'order': order})
