from django.contrib import admin
from .models import Shipment

@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ('order', 'courier_company', 'tracking_id', 'current_shipping_status', 'dispatch_date', 'estimated_delivery_date')
    list_filter = ('courier_company', 'current_shipping_status', 'dispatch_date')
    search_fields = ('order__order_id', 'tracking_id', 'order__customer__full_name')
