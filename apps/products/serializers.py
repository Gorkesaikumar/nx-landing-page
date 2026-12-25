from rest_framework import serializers
from .models import ProductPackage, PackageInclusion, HardwareSpec, SoftwareSpec

class PackageInclusionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PackageInclusion
        fields = ['id', 'title', 'description', 'is_highlight', 'order']

class HardwareSpecSerializer(serializers.ModelSerializer):
    class Meta:
        model = HardwareSpec
        fields = ['id', 'label', 'value', 'order']

class SoftwareSpecSerializer(serializers.ModelSerializer):
    class Meta:
        model = SoftwareSpec
        fields = ['id', 'label', 'value', 'order']

class ProductPackageSerializer(serializers.ModelSerializer):
    inclusions = PackageInclusionSerializer(many=True, read_only=True)
    hardware_specs = HardwareSpecSerializer(many=True, read_only=True)
    software_specs = SoftwareSpecSerializer(many=True, read_only=True)
    base_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    tax_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    savings_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = ProductPackage
        fields = [
            'id', 'name', 'slug', 'original_price', 'promotional_price',
            'currency', 'billing_cycle', 'included_machine_title',
            'included_machine_worth', 'is_machine_free', 'delivery_fee',
            'gst_percentage', 'is_featured', 'base_amount', 'tax_amount',
            'savings_amount', 'inclusions', 'hardware_specs', 'software_specs'
        ]
