from django.db import models
from apps.orders.models import Order

class Payment(models.Model):
    STATUS_CHOICES = [
        ('PENDING', 'Pending Initiation'),
        ('INITIATED', 'Session Created'),
        ('SUCCESS', 'Payment Successful'),
        ('FAILED', 'Payment Failed'),
        ('USER_DROPPED', 'User Abandoned'),
        ('CANCELLED', 'Cancelled'),
    ]

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="payment")
    cashfree_order_id = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    cashfree_payment_session_id = models.CharField(max_length=255, blank=True, null=True)
    cashfree_payment_id = models.CharField(max_length=100, blank=True, null=True)
    
    payment_method = models.CharField(max_length=50, blank=True, default="ONLINE")
    payment_status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='PENDING', db_index=True)
    
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=10, default="INR")
    
    gateway_response = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True, null=True)
    signature_verified = models.BooleanField(default=False)
    
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Payment for {self.order.order_id} - ₹{self.amount} ({self.payment_status})"

class WebhookEvent(models.Model):
    event_id = models.CharField(max_length=150, unique=True, db_index=True)
    event_type = models.CharField(max_length=100)
    payload = models.JSONField(default=dict)
    signature = models.TextField(blank=True)
    is_processed = models.BooleanField(default=False)
    processed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Webhook {self.event_type} - {self.event_id}"
