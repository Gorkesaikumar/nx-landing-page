from django.contrib import admin
from .models import Product, ProductPackage, PackageInclusion, HardwareSpec, SoftwareSpec

class PackageInclusionInline(admin.TabularInline):
    model = PackageInclusion
    extra = 1

class HardwareSpecInline(admin.TabularInline):
    model = HardwareSpec
    extra = 1

class SoftwareSpecInline(admin.TabularInline):
    model = SoftwareSpec
    extra = 1

@admin.register(ProductPackage)
class ProductPackageAdmin(admin.ModelAdmin):
    list_display = ('name', 'promotional_price', 'original_price', 'billing_cycle', 'is_active', 'is_featured')
    list_editable = ('promotional_price', 'original_price', 'is_active')
    prepopulated_fields = {'slug': ('name',)}
    inlines = [PackageInclusionInline, HardwareSpecInline, SoftwareSpecInline]

@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'is_active', 'created_at')
    prepopulated_fields = {'slug': ('name',)}
