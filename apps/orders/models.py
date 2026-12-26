import uuid
from django.db import models
from django.utils import timezone
from apps.products.models import ProductPackage

class Customer(models.Model):
    full_name = models.CharField(max_length=200)
    mobile_number = models.CharField(max_length=15, db_index=True)
    email = models.EmailField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.full_name} ({self.mobile_number})"

class Order(models.Model):
    STATUS_CHOICES = [
        ('PENDING_PAYMENT', 'Pending Payment'),
        ('PAID', 'Payment Verified / Confirmed'),
        ('PROCESSING', 'Processing Order'),
        ('PACKED', 'Hardware Packed'),
        ('SHIPPED', 'Shipped via Courier'),
        ('OUT_FOR_DELIVERY', 'Out for Delivery'),
        ('DELIVERED', 'Delivered to Customer'),
        ('CANCELLED', 'Cancelled'),
        ('REFUNDED', 'Refunded'),
    ]

    order_id = models.CharField(max_length=50, unique=True, db_index=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="orders")
    package = models.ForeignKey(ProductPackage, on_delete=models.PROTECT, related_name="orders")
    
    # Snapshot fields so historical orders remain immutable if packages change
    package_name = models.CharField(max_length=200)
    included_machine_title = models.CharField(max_length=255)
    
    # Authoritative financials calculated exclusively on server
    base_amount = models.DecimalField(max_digits=10, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2)
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=10, default="INR")
    
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='PENDING_PAYMENT', db_index=True)
    
    # Shipping & Delivery Address details
    house_flat_no = models.CharField(max_length=255)
    street_area = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    district = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    pincode = models.CharField(max_length=10)
    delivery_instructions = models.TextField(blank=True, default="")
    
    # Meta Ads / UTM & Attribution tracking fields
    utm_source = models.CharField(max_length=100, blank=True, null=True)
    utm_medium = models.CharField(max_length=100, blank=True, null=True)
    utm_campaign = models.CharField(max_length=100, blank=True, null=True)
    utm_term = models.CharField(max_length=100, blank=True, null=True)
    utm_content = models.CharField(max_length=100, blank=True, null=True)
    fbclid = models.CharField(max_length=255, blank=True, null=True)
    fbp = models.CharField(max_length=100, blank=True, null=True)
    fbc = models.CharField(max_length=100, blank=True, null=True)
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    user_agent = models.TextField(blank=True, null=True)
    
    # Meta CAPI Event ID for browser / server deduplication
    meta_event_id = models.CharField(max_length=100, blank=True, null=True)
    # Client/request idempotency key to prevent duplicate orders on repeated requests
    idempotency_key = models.CharField(max_length=100, unique=True, null=True, blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.order_id} - {self.customer.full_name} ({self.status})"

    @classmethod
    def generate_order_id(cls):
        date_str = timezone.now().strftime('%Y%m%d')
        unique_suffix = uuid.uuid4().hex[:6].upper()
        return f"NX-{date_str}-{unique_suffix}"

    @property
    def formatted_address(self):
        parts = [
            self.house_flat_no,
            self.street_area,
            f"{self.city}, {self.district}",
            f"{self.state} - {self.pincode}"
        ]
        return ", ".join(p for p in parts if p)

class OrderStatusHistory(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="status_history")
    old_status = models.CharField(max_length=30)
    new_status = models.CharField(max_length=30)
    changed_by = models.CharField(max_length=100, default="System")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.order.order_id}: {self.old_status} -> {self.new_status}"
