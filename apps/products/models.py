from decimal import Decimal, ROUND_HALF_UP
from django.db import models
from django.utils.text import slugify

class Product(models.Model):
    name = models.CharField(max_length=150, default="Nextora POS")
    slug = models.SlugField(unique=True, default="nextora-pos")
    tagline = models.CharField(max_length=255, default="Billing | Inventory | Reports")
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

class ProductPackage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="packages")
    name = models.CharField(max_length=150, default="Nextora POS Annual Package")
    slug = models.SlugField(unique=True, default="annual-package")
    original_price = models.DecimalField(max_digits=10, decimal_places=2, default=5999.00, db_index=True)
    promotional_price = models.DecimalField(max_digits=10, decimal_places=2, default=3999.00)
    currency = models.CharField(max_length=10, default="INR")
    billing_cycle = models.CharField(max_length=50, default="1 Year")
    included_machine_title = models.CharField(max_length=200, default="58mm High-Speed POS Thermal Billing Machine")
    included_machine_worth = models.DecimalField(max_digits=10, decimal_places=2, default=3000.00)
    is_machine_free = models.BooleanField(default=True)
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    gst_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=18.00)
    is_featured = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['order', '-is_featured']

    def __str__(self):
        return f"{self.name} - ₹{self.promotional_price}"

    @property
    def savings_amount(self):
        return (
            Decimal(str(self.original_price))
            + Decimal(str(self.included_machine_worth))
            - Decimal(str(self.promotional_price))
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    @property
    def base_amount(self):
        # Base amount before GST using exact Decimal arithmetic
        promo = Decimal(str(self.promotional_price))
        gst_pct = Decimal(str(self.gst_percentage))
        gst_multiplier = Decimal('1') + (gst_pct / Decimal('100'))
        return (promo / gst_multiplier).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    @property
    def tax_amount(self):
        promo = Decimal(str(self.promotional_price))
        return (promo - self.base_amount).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

class PackageInclusion(models.Model):
    package = models.ForeignKey(ProductPackage, on_delete=models.CASCADE, related_name="inclusions")
    title = models.CharField(max_length=255)
    description = models.CharField(max_length=255, blank=True)
    is_highlight = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['order']

    def __str__(self):
        return self.title

class HardwareSpec(models.Model):
    package = models.ForeignKey(ProductPackage, on_delete=models.CASCADE, related_name="hardware_specs")
    label = models.CharField(max_length=150)
    value = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['order']

    def __str__(self):
        return f"{self.label}: {self.value}"

class SoftwareSpec(models.Model):
    package = models.ForeignKey(ProductPackage, on_delete=models.CASCADE, related_name="software_specs")
    label = models.CharField(max_length=150)
    value = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['order']

    def __str__(self):
        return f"{self.label}: {self.value}"
