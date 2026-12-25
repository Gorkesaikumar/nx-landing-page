from django.db import models
from django.utils import timezone
from apps.orders.models import Order

class Shipment(models.Model):
    COURIER_CHOICES = [
        ('Delhivery', 'Delhivery Express'),
        ('BlueDart', 'Blue Dart Express'),
        ('DTDC', 'DTDC Courier'),
        ('IndiaPost', 'India Post Speed Post'),
        ('Shadowfax', 'Shadowfax'),
        ('EcomExpress', 'Ecom Express'),
        ('Other', 'Other Courier'),
    ]

    SHIPPING_STATUS_CHOICES = [
        ('LABEL_CREATED', 'Shipping Label Created'),
        ('PICKED_UP', 'Picked Up by Courier'),
        ('IN_TRANSIT', 'In Transit to Destination'),
        ('OUT_FOR_DELIVERY', 'Out for Delivery'),
        ('DELIVERED', 'Delivered'),
        ('RETURNED', 'Returned to Origin'),
    ]

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="shipment")
    courier_company = models.CharField(max_length=50, choices=COURIER_CHOICES, default='Delhivery')
    tracking_id = models.CharField(max_length=100, db_index=True)
    tracking_url = models.URLField(max_length=500, blank=True)
    
    dispatch_date = models.DateField(default=timezone.now)
    estimated_delivery_date = models.DateField(null=True, blank=True)
    
    current_shipping_status = models.CharField(
        max_length=30, choices=SHIPPING_STATUS_CHOICES, default='LABEL_CREATED'
    )
    admin_notes = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Shipment for {self.order.order_id} via {self.courier_company} ({self.tracking_id})"

    def save(self, *args, **kwargs):
        # Auto-generate tracking URL if standard courier
        if not self.tracking_url and self.tracking_id:
            tid = self.tracking_id.strip()
            if self.courier_company == 'Delhivery':
                self.tracking_url = f"https://www.delhivery.com/track/package/{tid}"
            elif self.courier_company == 'BlueDart':
                self.tracking_url = f"https://www.bluedart.com/tracking?trackNumber={tid}"
            elif self.courier_company == 'DTDC':
                self.tracking_url = f"https://www.dtdc.in/tracking/shipment-tracking.asp?strCnno={tid}"
            elif self.courier_company == 'IndiaPost':
                self.tracking_url = f"https://www.indiapost.gov.in/_layouts/15/dpt.cept.tracking/trackconsignment.aspx"
        super().save(*args, **kwargs)
