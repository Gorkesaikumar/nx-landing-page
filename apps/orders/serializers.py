import re
from rest_framework import serializers
from .models import Order, Customer, OrderStatusHistory
from apps.products.models import ProductPackage

class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = ['id', 'full_name', 'mobile_number', 'email', 'created_at']

class OrderCreateSerializer(serializers.Serializer):
    # Customer Details
    full_name = serializers.CharField(max_length=200, min_length=2)
    mobile_number = serializers.CharField(max_length=15)
    email = serializers.EmailField()

    # Delivery Address
    house_flat_no = serializers.CharField(max_length=255)
    street_area = serializers.CharField(max_length=255)
    city = serializers.CharField(max_length=100)
    district = serializers.CharField(max_length=100)
    state = serializers.CharField(max_length=100)
    pincode = serializers.CharField(max_length=10)
    delivery_instructions = serializers.CharField(max_length=500, required=False, allow_blank=True)

    # Attribution / Meta parameters
    utm_source = serializers.CharField(max_length=100, required=False, allow_blank=True)
    utm_medium = serializers.CharField(max_length=100, required=False, allow_blank=True)
    utm_campaign = serializers.CharField(max_length=100, required=False, allow_blank=True)
    utm_term = serializers.CharField(max_length=100, required=False, allow_blank=True)
    utm_content = serializers.CharField(max_length=100, required=False, allow_blank=True)
    fbclid = serializers.CharField(max_length=255, required=False, allow_blank=True)
    fbp = serializers.CharField(max_length=100, required=False, allow_blank=True)
    fbc = serializers.CharField(max_length=100, required=False, allow_blank=True)
    meta_event_id = serializers.CharField(max_length=100, required=False, allow_blank=True)

    def validate_mobile_number(self, value):
        # Sanitize whitespace/dashes
        cleaned = re.sub(r'[\s\-\+\(\)]', '', value)
        # Handle country code +91 or 91
        if cleaned.startswith('91') and len(cleaned) == 12:
            cleaned = cleaned[2:]
        elif cleaned.startswith('0') and len(cleaned) == 11:
            cleaned = cleaned[1:]

        if not re.match(r'^[6-9]\d{9}$', cleaned):
            raise serializers.ValidationError("Please enter a valid 10-digit Indian mobile number.")
        return cleaned

    def validate_pincode(self, value):
        cleaned = re.sub(r'\s+', '', value)
        if not re.match(r'^\d{6}$', cleaned):
            raise serializers.ValidationError("Please enter a valid 6-digit Indian PIN code.")
        return cleaned

class OrderStatusHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderStatusHistory
        fields = ['old_status', 'new_status', 'changed_by', 'notes', 'created_at']

class OrderDetailSerializer(serializers.ModelSerializer):
    customer = CustomerSerializer(read_only=True)
    status_history = OrderStatusHistorySerializer(many=True, read_only=True)
    formatted_address = serializers.ReadOnlyField()
    shipment_details = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            'order_id', 'customer', 'package_name', 'included_machine_title',
            'base_amount', 'tax_amount', 'delivery_fee', 'total_amount', 'currency',
            'status', 'house_flat_no', 'street_area', 'city', 'district', 'state',
            'pincode', 'delivery_instructions', 'formatted_address', 'created_at',
            'paid_at', 'dispatched_at', 'delivered_at', 'status_history', 'shipment_details'
        ]

    def get_shipment_details(self, obj):
        if hasattr(obj, 'shipment') and obj.shipment:
            ship = obj.shipment
            return {
                'courier_company': ship.courier_company,
                'tracking_id': ship.tracking_id,
                'tracking_url': ship.tracking_url,
                'dispatch_date': ship.dispatch_date,
                'estimated_delivery_date': ship.estimated_delivery_date,
                'status': ship.current_shipping_status,
            }
        return None
