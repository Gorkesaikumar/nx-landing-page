from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from django.views import View
from django.utils import timezone
from django.db.models import Sum, Count, Q
from django.http import JsonResponse
from apps.orders.models import Order, OrderStatusHistory
from apps.shipping.models import Shipment
from apps.payments.models import Payment

class AdminOrderDashboardView(View):
    template_name = "admin/order_dashboard.html"

    def get(self, request):
        status_filter = request.GET.get('status', 'ALL')
        search_query = request.GET.get('q', '').strip()

        orders_qs = Order.objects.select_related('customer', 'package', 'shipment', 'payment').all()

        if status_filter and status_filter != 'ALL':
            orders_qs = orders_qs.filter(status=status_filter)

        if search_query:
            orders_qs = orders_qs.filter(
                Q(order_id__icontains=search_query) |
                Q(customer__full_name__icontains=search_query) |
                Q(customer__mobile_number__icontains=search_query) |
                Q(city__icontains=search_query)
            )

        # Dashboard Metrics
        total_orders = Order.objects.count()
        paid_orders = Order.objects.filter(status__in=['PAID', 'PROCESSING', 'PACKED', 'SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED']).count()
        total_revenue = Order.objects.filter(status__in=['PAID', 'PROCESSING', 'PACKED', 'SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED']).aggregate(total=Sum('total_amount'))['total'] or 0
        pending_shipments = Order.objects.filter(status__in=['PAID', 'PROCESSING', 'PACKED']).count()
        shipped_orders = Order.objects.filter(status__in=['SHIPPED', 'OUT_FOR_DELIVERY', 'DELIVERED']).count()

        context = {
            'orders': orders_qs[:100],
            'total_orders': total_orders,
            'paid_orders': paid_orders,
            'total_revenue': total_revenue,
            'pending_shipments': pending_shipments,
            'shipped_orders': shipped_orders,
            'current_status': status_filter,
            'search_query': search_query,
            'status_choices': Order.STATUS_CHOICES,
            'courier_choices': Shipment.COURIER_CHOICES,
        }
        return render(request, self.template_name, context)

    def post(self, request):
        """
        Handles shipment update or order status change from admin dashboard.
        """
        action = request.POST.get('action')
        order_id = request.POST.get('order_id')
        order = get_object_or_404(Order, order_id=order_id)

        if action == 'update_status':
            new_status = request.POST.get('new_status')
            admin_notes = request.POST.get('notes', 'Status updated by Admin')
            if new_status and new_status in dict(Order.STATUS_CHOICES):
                old_status = order.status
                order.status = new_status
                if new_status == 'SHIPPED' and not order.dispatched_at:
                    order.dispatched_at = timezone.now()
                elif new_status == 'DELIVERED' and not order.delivered_at:
                    order.delivered_at = timezone.now()
                order.save()

                OrderStatusHistory.objects.create(
                    order=order,
                    old_status=old_status,
                    new_status=new_status,
                    changed_by="Store Administrator",
                    notes=admin_notes
                )
                messages.success(request, f"Order {order.order_id} status updated to {new_status}")

        elif action == 'update_shipment':
            courier = request.POST.get('courier_company', 'Delhivery')
            tracking_id = request.POST.get('tracking_id', '').strip()
            notes = request.POST.get('notes', '')

            if tracking_id:
                shipment, created = Shipment.objects.update_or_create(
                    order=order,
                    defaults={
                        'courier_company': courier,
                        'tracking_id': tracking_id,
                        'admin_notes': notes,
                        'current_shipping_status': 'IN_TRANSIT',
                        'dispatch_date': timezone.now().date(),
                    }
                )
                
                # Auto update order status to SHIPPED
                if order.status in ('PAID', 'PROCESSING', 'PACKED'):
                    old_status = order.status
                    order.status = 'SHIPPED'
                    order.dispatched_at = timezone.now()
                    order.save(update_fields=['status', 'dispatched_at', 'updated_at'])

                    OrderStatusHistory.objects.create(
                        order=order,
                        old_status=old_status,
                        new_status='SHIPPED',
                        changed_by="Store Administrator",
                        notes=f"Dispatched via {courier} (AWB: {tracking_id})"
                    )

                messages.success(request, f"Shipment details updated for Order {order.order_id}")
            else:
                messages.error(request, "Please provide a valid Courier Tracking ID (AWB).")

        return redirect(f"/admin-portal/?status={request.POST.get('current_status', 'ALL')}")

class AdminPrintInvoiceView(View):
    """
    Renders clean, printable dispatch invoice & packing slip.
    """
    def get(self, request, order_id):
        order = get_object_or_404(Order.objects.select_related('customer', 'package', 'shipment', 'payment'), order_id=order_id)
        return render(request, "admin/print_invoice.html", {'order': order})
