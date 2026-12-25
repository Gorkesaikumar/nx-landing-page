from django.contrib import admin

from .models import (
    DeviceActivation,
    License,
    LicenseCertificate,
    LicenseEvent,
    LicenseRecoveryHistory,
    OtpChallenge,
)


@admin.register(License)
class LicenseAdmin(admin.ModelAdmin):
    list_display = ('license_key', 'customer', 'product_code', 'license_type', 'status', 'max_devices', 'expires_at', 'source')
    list_filter = ('status', 'license_type', 'product_code', 'source')
    search_fields = ('license_key', 'license_uuid', 'customer__full_name', 'customer__mobile_number')


@admin.register(DeviceActivation)
class DeviceActivationAdmin(admin.ModelAdmin):
    list_display = ('license', 'installation_id', 'platform', 'status', 'activated_at', 'last_seen_at')
    list_filter = ('status', 'platform')
    search_fields = ('installation_id', 'device_name', 'license__license_key')


@admin.register(LicenseCertificate)
class LicenseCertificateAdmin(admin.ModelAdmin):
    list_display = ('certificate_uuid', 'license', 'installation_id', 'product_id', 'signing_key_id', 'is_revoked', 'issued_at')
    list_filter = ('is_revoked', 'product_id', 'signing_key_id')
    search_fields = ('certificate_uuid', 'installation_id', 'license__license_key')


@admin.register(LicenseRecoveryHistory)
class LicenseRecoveryHistoryAdmin(admin.ModelAdmin):
    list_display = ('license', 'customer', 'recovery_method', 'recovery_status', 'new_installation_id', 'created_at')
    list_filter = ('recovery_method', 'recovery_status')


@admin.register(LicenseEvent)
class LicenseEventAdmin(admin.ModelAdmin):
    list_display = ('license', 'event_type', 'actor', 'installation_id', 'created_at')
    list_filter = ('event_type',)


@admin.register(OtpChallenge)
class OtpChallengeAdmin(admin.ModelAdmin):
    list_display = ('mobile_number', 'purpose', 'attempts', 'is_consumed', 'expires_at')
    list_filter = ('purpose', 'is_consumed')
