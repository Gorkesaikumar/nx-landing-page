from django.contrib import admin
from .models import Customer, Order, OrderStatusHistory
from apps.shipping.models import Shipment
from apps.payments.models import Payment

class ShipmentInline(admin.StackedInline):
    model = Shipment
    extra = 0

class PaymentInline(admin.StackedInline):
    model = Payment
    extra = 0
    readonly_fields = ('cashfree_order_id', 'cashfree_payment_session_id', 'cashfree_payment_id', 'gateway_response', 'created_at', 'completed_at')

class OrderStatusHistoryInline(admin.TabularInline):
    model = OrderStatusHistory
    extra = 0
    readonly_fields = ('old_status', 'new_status', 'changed_by', 'notes', 'created_at')

@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'mobile_number', 'email', 'created_at')
    search_fields = ('full_name', 'mobile_number', 'email')
    ordering = ('-created_at',)

@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('order_id', 'customer', 'package_name', 'total_amount', 'status', 'created_at', 'paid_at')
    list_filter = ('status', 'created_at', 'paid_at', 'state')
    search_fields = ('order_id', 'customer__full_name', 'customer__mobile_number', 'customer__email', 'city', 'pincode')
    readonly_fields = ('order_id', 'created_at', 'updated_at', 'paid_at')
    inlines = [ShipmentInline, PaymentInline, OrderStatusHistoryInline]
    ordering = ('-created_at',)
