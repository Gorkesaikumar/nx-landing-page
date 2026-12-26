import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.licensing.models import License
from apps.orders.models import Customer, Order
from apps.products.models import Product, ProductPackage


class CustomerProfile(models.Model):
    """Links Django's built-in User auth record to Nextora Customer & mobile metadata."""
    customer_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='nextora_profile',
    )
    customer = models.OneToOneField(
        Customer,
        on_delete=models.PROTECT,
        related_name='account_profile',
        null=True,
        blank=True,
    )
    registered_mobile = models.CharField(max_length=20, blank=True, default='', db_index=True)
    is_suspended = models.BooleanField(default=False, db_index=True)
    suspension_reason = models.TextField(blank=True, default='')
    failed_login_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} ({self.registered_mobile or 'no mobile'})"


class POSSubscription(models.Model):
    """Authoritative server-managed subscription (default max 3 active devices)."""
    STATUS_CHOICES = [
        ('ACTIVE', 'Active'),
        ('EXPIRED', 'Expired'),
        ('SUSPENDED', 'Suspended'),
        ('CANCELLED', 'Cancelled'),
    ]

    subscription_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='subscriptions')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pos_subscriptions',
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='subscriptions',
    )
    package = models.ForeignKey(
        ProductPackage,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='subscriptions',
    )
    order = models.OneToOneField(
        Order,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pos_subscription',
    )
    legacy_license = models.OneToOneField(
        License,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='migrated_subscription',
    )
    product_code = models.CharField(max_length=50, default='NEXTORA_MINI_POS', db_index=True)
    starts_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='ACTIVE', db_index=True)
    max_devices = models.PositiveIntegerField(default=3)
    offline_grace_days = models.PositiveIntegerField(default=7)
    notes = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['customer', 'status']),
            models.Index(fields=['user', 'status']),
            models.Index(fields=['product_code', 'status']),
        ]

    def __str__(self):
        return f"Sub {self.subscription_uuid[:8]} — {self.customer.full_name} ({self.status})"

    @property
    def is_expired(self) -> bool:
        if not self.expires_at:
            return False
        return timezone.now() >= self.expires_at

    @property
    def active_device_count(self) -> int:
        return self.registered_devices.filter(status='ACTIVE').count()

    @property
    def effective_status(self) -> str:
        if self.status == 'ACTIVE' and self.is_expired:
            return 'EXPIRED'
        return self.status


class RegisteredDevice(models.Model):
    """Server-registered device bound to a POSSubscription (strict 3-device max)."""
    STATUS_CHOICES = [
        ('ACTIVE', 'Active'),
        ('REVOKED', 'Revoked'),
        ('REPLACED', 'Replaced'),
        ('BLOCKED', 'Blocked'),
    ]

    device_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='registered_devices')
    subscription = models.ForeignKey(
        POSSubscription,
        on_delete=models.CASCADE,
        related_name='registered_devices',
    )
    installation_id = models.CharField(max_length=128, db_index=True)
    device_name = models.CharField(max_length=200, blank=True, default='')
    platform = models.CharField(max_length=32, default='ANDROID')
    app_version = models.CharField(max_length=32, blank=True, default='')

    # Public verification key ONLY (SPKI DER base64). Never store private keys.
    device_public_key = models.TextField(blank=True, default='')
    device_key_fingerprint = models.CharField(max_length=64, blank=True, default='', db_index=True)
    key_algorithm = models.CharField(max_length=32, default='ECDSA_P256_SHA256')

    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='ACTIVE', db_index=True)
    registered_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    last_authenticated_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revocation_reason = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-registered_at']
        indexes = [
            models.Index(fields=['subscription', 'status']),
            models.Index(fields=['installation_id', 'status']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['subscription', 'installation_id'],
                condition=models.Q(status='ACTIVE'),
                name='uq_active_registered_device_per_sub',
            ),
        ]

    def __str__(self):
        return f"{self.installation_id} ({self.status}) — {self.device_name or self.platform}"


class RefreshTokenSession(models.Model):
    """Stores ONLY SHA-256 hash of refresh tokens to enable rotation & revocation."""
    session_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='refresh_sessions',
    )
    device = models.ForeignKey(
        RegisteredDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sessions',
    )
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    family_id = models.CharField(max_length=64, db_index=True, default=uuid.uuid4)
    replaced_by_hash = models.CharField(max_length=64, blank=True, default='')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True, default='')
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'revoked_at']),
            models.Index(fields=['family_id', 'revoked_at']),
        ]

    @property
    def is_valid(self) -> bool:
        return self.revoked_at is None and timezone.now() < self.expires_at


class DeviceProofChallenge(models.Model):
    """Short-lived single-use server nonce for device proof-of-possession."""
    challenge_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='device_challenges')
    device = models.ForeignKey(RegisteredDevice, on_delete=models.CASCADE, related_name='challenges')
    nonce_b64 = models.CharField(max_length=128, unique=True, db_index=True)
    challenge_message = models.TextField()
    is_consumed = models.BooleanField(default=False, db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class PasswordResetToken(models.Model):
    """Hashed single-use password reset token (30-min server-side TTL)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='password_reset_tokens')
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    is_consumed = models.BooleanField(default=False)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class AccountAuditLog(models.Model):
    """Immutable security audit trail (never stores passwords, tokens, or private keys)."""
    EVENT_CHOICES = [
        ('LOGIN_SUCCESS', 'Login succeeded'),
        ('LOGIN_FAILED', 'Login failed'),
        ('ACCOUNT_LOCKED', 'Account temporarily locked'),
        ('LOGOUT', 'Logout'),
        ('TOKEN_REFRESHED', 'Token refreshed'),
        ('TOKEN_REUSE_DETECTED', 'Refresh token reuse detected'),
        ('PASSWORD_CHANGED', 'Password changed'),
        ('PASSWORD_RESET_REQUESTED', 'Password reset requested'),
        ('PASSWORD_RESET_COMPLETED', 'Password reset completed'),
        ('DEVICE_REGISTERED', 'Device registered'),
        ('DEVICE_LIMIT_REJECTED', 'Device limit rejected (3/3)'),
        ('DEVICE_REVOKED', 'Device revoked'),
        ('DEVICE_REPLACED', 'Device replaced'),
        ('DEVICE_TRANSFERRED', 'Device transferred'),
        ('DEVICE_VERIFIED', 'Device challenge verified'),
        ('DEVICE_PROOF_FAILED', 'Device proof failed'),
        ('SUBSCRIPTION_RENEWED', 'Subscription renewed'),
        ('ACCOUNT_SUSPENDED', 'Account suspended'),
        ('ACCOUNT_REACTIVATED', 'Account reactivated'),
        ('LEGACY_MIGRATED', 'Legacy licence migrated'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='account_audit_logs',
    )
    event_type = models.CharField(max_length=40, choices=EVENT_CHOICES, db_index=True)
    actor = models.CharField(max_length=128, default='System')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    installation_id = models.CharField(max_length=128, blank=True, default='')
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['event_type', 'created_at']),
            models.Index(fields=['user', 'created_at']),
        ]
