import uuid

from django.db import models
from django.utils import timezone

from apps.orders.models import Customer, Order


class License(models.Model):
    LICENSE_TYPE_CHOICES = [
        ('SUBSCRIPTION', 'Subscription'),
        ('PERPETUAL', 'Perpetual'),
        ('TRIAL', 'Trial'),
        ('COMMERCIAL', 'Commercial'),
    ]

    STATUS_CHOICES = [
        ('UNUSED', 'Unused'),
        ('ACTIVE', 'Active'),
        ('EXPIRED', 'Expired'),
        ('SUSPENDED', 'Suspended'),
        ('REVOKED', 'Revoked'),
    ]

    license_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    license_key = models.CharField(max_length=40, unique=True, db_index=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='licenses')
    order = models.OneToOneField(
        Order,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='license',
    )
    product_code = models.CharField(max_length=50, default='NEXTORA_MINI_POS', db_index=True)
    product_id = models.CharField(max_length=50, default='NEXTORA_MINI_POS')
    plan_code = models.CharField(max_length=64, default='NEXTORA_POS_1_YEAR')
    license_type = models.CharField(max_length=32, choices=LICENSE_TYPE_CHOICES, default='SUBSCRIPTION')
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='UNUSED', db_index=True)

    max_devices = models.PositiveIntegerField(default=1)
    license_revision = models.PositiveIntegerField(default=1)
    offline_grace_days = models.PositiveIntegerField(default=30)
    signing_key_id = models.CharField(max_length=64, blank=True, default='', db_index=True)

    purchase_date = models.DateTimeField(default=timezone.now)
    activated_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    last_renewed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revocation_reason = models.TextField(blank=True, default='')

    source = models.CharField(max_length=32, default='CENTRAL_SERVER')  # CENTRAL_SERVER | CASHFREE_ORDER | MANAGER_SYNC
    notes = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['customer', 'status']),
            models.Index(fields=['product_code', 'status']),
        ]

    def __str__(self):
        return f"{self.license_key} — {self.customer.full_name} ({self.status})"

    @property
    def active_device_count(self):
        return self.activations.filter(status='ACTIVE').count()

    @property
    def is_expired(self):
        if not self.expires_at:
            return False
        return timezone.now() >= self.expires_at


class DeviceActivation(models.Model):
    STATUS_CHOICES = [
        ('ACTIVE', 'Active'),
        ('DEACTIVATED', 'Deactivated'),
        ('REPLACED', 'Replaced'),
        ('REVOKED', 'Revoked'),
    ]

    activation_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    license = models.ForeignKey(License, on_delete=models.CASCADE, related_name='activations')
    installation_id = models.CharField(max_length=128, db_index=True)
    device_id = models.CharField(max_length=128, blank=True, default='', db_index=True)
    device_name = models.CharField(max_length=200, blank=True, default='')
    platform = models.CharField(max_length=32, default='ANDROID')
    app_version = models.CharField(max_length=32, blank=True, default='')

    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='ACTIVE', db_index=True)
    license_revision = models.PositiveIntegerField(default=1)
    certificate_json = models.TextField(blank=True, default='')
    certificate_fingerprint = models.CharField(max_length=128, blank=True, default='')

    activated_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    deactivated_at = models.DateTimeField(null=True, blank=True)
    deactivation_reason = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-activated_at']
        constraints = [
            models.UniqueConstraint(
                fields=['license', 'installation_id'],
                condition=models.Q(status='ACTIVE'),
                name='uq_active_device_per_license',
            ),
        ]
        indexes = [
            models.Index(fields=['installation_id', 'status']),
        ]

    def __str__(self):
        return f"{self.license.license_key} -> {self.installation_id} ({self.status})"


class LicenseRecoveryHistory(models.Model):
    STATUS_CHOICES = [
        ('SUCCESS', 'Success'),
        ('DENIED', 'Denied'),
        ('FAILED', 'Failed'),
    ]

    METHOD_CHOICES = [
        ('DEVICE_AUTO', 'Automatic device ID'),
        ('MOBILE_OTP', 'Registered mobile OTP'),
        ('DEVICE_REPLACEMENT', 'OTP device replacement'),
        ('ADMIN_REISSUE', 'Admin reissue'),
    ]

    recovery_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    license = models.ForeignKey(License, on_delete=models.CASCADE, related_name='recoveries')
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='licence_recoveries')
    previous_installation_id = models.CharField(max_length=128, blank=True, default='')
    new_installation_id = models.CharField(max_length=128, db_index=True)
    recovery_method = models.CharField(max_length=32, choices=METHOD_CHOICES, default='DEVICE_AUTO')
    recovery_status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='SUCCESS')
    idempotency_key = models.CharField(max_length=128, blank=True, default='', db_index=True)
    audit_metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Recovery {self.license.license_key} ({self.recovery_method} / {self.recovery_status})"


class LicenseEvent(models.Model):
    EVENT_TYPE_CHOICES = [
        ('GENERATED', 'Licence generated'),
        ('CERTIFICATE_ISSUED', 'Certificate issued'),
        ('ACTIVATED', 'Licence activated'),
        ('VERIFIED', 'Licence verified'),
        ('RECOVERED', 'Licence recovered'),
        ('DEVICE_REPLACED', 'Device replaced'),
        ('RENEWED', 'Licence renewed'),
        ('REVOKED', 'Licence revoked'),
        ('DEVICE_DEACTIVATED', 'Device deactivated'),
        ('EXPIRED', 'Licence expired'),
        ('SYNCED', 'Synced with manager'),
    ]

    license = models.ForeignKey(License, on_delete=models.CASCADE, related_name='events')
    event_type = models.CharField(max_length=32, choices=EVENT_TYPE_CHOICES, db_index=True)
    actor = models.CharField(max_length=128, default='System')
    installation_id = models.CharField(max_length=128, blank=True, default='')
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.license.license_key}: {self.event_type} ({self.created_at:%Y-%m-%d %H:%M})"


class LicenseCertificate(models.Model):
    """
    Immutable ledger of Ed25519-signed device-bound licence certificates issued
    by the Central Licence Authority. Enables byte-identical .nextora-license
    re-export, signing key rotation audit, and revocation tracking.
    """
    certificate_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    license = models.ForeignKey(License, on_delete=models.CASCADE, related_name='certificates')
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='license_certificates')
    activation = models.ForeignKey(
        DeviceActivation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='certificates',
    )
    product_id = models.CharField(max_length=50, default='NEXTORA_MINI_POS', db_index=True)
    installation_id = models.CharField(max_length=128, db_index=True)
    license_type = models.CharField(max_length=32, default='SUBSCRIPTION')
    entitlements = models.JSONField(default=list, blank=True)
    license_revision = models.PositiveIntegerField(default=1)

    issued_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    signature = models.TextField()
    signing_key_id = models.CharField(max_length=64, db_index=True)
    public_key_fingerprint = models.CharField(max_length=128)
    payload_json = models.TextField()
    envelope_json = models.TextField()
    is_revoked = models.BooleanField(default=False, db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['installation_id', 'product_id', 'is_revoked']),
            models.Index(fields=['license', 'is_revoked']),
        ]

    def __str__(self):
        return f"Cert {self.certificate_uuid[:8]} -> {self.license.license_key} / {self.installation_id}"


class OtpChallenge(models.Model):
    PURPOSE_CHOICES = [
        ('RECOVERY', 'Licence recovery'),
        ('DEACTIVATE', 'Device deactivation'),
    ]

    challenge_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    mobile_number = models.CharField(max_length=15, db_index=True)
    purpose = models.CharField(max_length=24, choices=PURPOSE_CHOICES, default='RECOVERY')
    code_hash = models.CharField(max_length=128)
    salt = models.CharField(max_length=64)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)
    is_consumed = models.BooleanField(default=False)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['mobile_number', 'purpose', 'is_consumed']),
        ]
