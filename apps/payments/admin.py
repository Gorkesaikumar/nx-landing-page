from django.contrib import admin
from .models import Payment, WebhookEvent

@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ('order', 'amount', 'currency', 'payment_status', 'payment_method', 'cashfree_order_id', 'created_at')
    list_filter = ('payment_status', 'payment_method', 'created_at')
    search_fields = ('order__order_id', 'cashfree_order_id', 'cashfree_payment_id')
    readonly_fields = ('gateway_response', 'created_at', 'completed_at')

@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ('event_id', 'event_type', 'is_processed', 'processed_at', 'created_at')
    list_filter = ('event_type', 'is_processed', 'created_at')
    search_fields = ('event_id', 'event_type')
    readonly_fields = ('payload', 'created_at')
