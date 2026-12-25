from django.db import models

class MetaConversionEvent(models.Model):
    event_id = models.CharField(max_length=150, unique=True, db_index=True)
    event_name = models.CharField(max_length=100) # PageView, ViewContent, InitiateCheckout, AddPaymentInfo, Purchase
    order_id = models.CharField(max_length=50, blank=True, null=True, db_index=True)
    event_source = models.CharField(max_length=50, default="server_capi")
    payload = models.JSONField(default=dict)
    api_response = models.JSONField(default=dict, blank=True)
    status_code = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.event_name} - {self.event_id} ({self.event_source})"
