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


class RestaurantProfile(models.Model):
    """
    Central restaurant profile stored ONCE per subscription.
    Relationship: CustomerAccount -> POSSubscription -> RestaurantProfile -> RegisteredDevices.
    Prevents duplicate restaurant records across devices.
    """
    restaurant_uuid = models.CharField(max_length=64, unique=True, db_index=True, default=uuid.uuid4)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='restaurant_profiles')
    subscription = models.OneToOneField(
        POSSubscription,
        on_delete=models.CASCADE,
        related_name='restaurant_profile',
    )
    restaurant_name = models.CharField(max_length=200)
    owner_name = models.CharField(max_length=200, blank=True, default='')
    phone_number = models.CharField(max_length=32, blank=True, default='')
    address = models.TextField(blank=True, default='')
    city = models.CharField(max_length=120, blank=True, default='')
    state = models.CharField(max_length=120, blank=True, default='')
    pincode = models.CharField(max_length=20, blank=True, default='')
    gstin = models.CharField(max_length=32, blank=True, default='')
    fssai = models.CharField(max_length=32, blank=True, default='')
    restaurant_logo = models.TextField(blank=True, default='')
    currency = models.CharField(max_length=8, default='INR')
    timezone = models.CharField(max_length=64, default='Asia/Kolkata')
    receipt_configuration = models.JSONField(default=dict, blank=True)
    tax_configuration = models.JSONField(default=dict, blank=True)
    invoice_prefix = models.CharField(max_length=16, default='NX')
    profile_version = models.PositiveIntegerField(default=1)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['customer', 'subscription']),
        ]

    def __str__(self):
        return f"{self.restaurant_name} ({self.restaurant_uuid[:8]})"


class RegisteredDevice(models.Model):
    """Server-registered device bound to a POSSubscription (strict 3-device max, 0 or 1 BILLING_DEVICE)."""
    ROLE_CHOICES = [
        ('BILLING_DEVICE', 'Billing Device'),
        ('ANALYTICS_DEVICE', 'Analytics Device'),
    ]

    STATUS_CHOICES = [
        ('ACTIVE', 'Active'),
        ('PENDING', 'Pending'),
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
    restaurant = models.ForeignKey(
        RestaurantProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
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

    device_role = models.CharField(
        max_length=24,
        choices=ROLE_CHOICES,
        default='ANALYTICS_DEVICE',
        db_index=True,
    )
    permission_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='ACTIVE', db_index=True)
    registered_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    last_authenticated_at = models.DateTimeField(default=timezone.now)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revocation_reason = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-registered_at']
        indexes = [
            models.Index(fields=['subscription', 'status']),
            models.Index(fields=['subscription', 'status', 'device_role']),
            models.Index(fields=['installation_id', 'status']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['subscription', 'installation_id'],
                condition=models.Q(status='ACTIVE'),
                name='uq_active_registered_device_per_sub',
            ),
            models.UniqueConstraint(
                fields=['subscription'],
                condition=models.Q(status='ACTIVE', device_role='BILLING_DEVICE'),
                name='uq_one_active_billing_device_per_sub',
            ),
        ]

    def __str__(self):
        return f"{self.installation_id} ({self.device_role}/{self.status}) — {self.device_name or self.platform}"


class RestaurantProfileHistory(models.Model):
    """Immutable audit log of restaurant configuration changes."""
    restaurant = models.ForeignKey(
        RestaurantProfile,
        on_delete=models.CASCADE,
        related_name='history',
    )
    version = models.PositiveIntegerField()
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='restaurant_profile_changes',
    )
    changed_by_device = models.ForeignKey(
        RegisteredDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='restaurant_profile_changes',
    )
    actor_label = models.CharField(max_length=128, default='System')
    changes = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['restaurant', 'version']),
        ]


class SyncEvent(models.Model):
    """Idempotent cloud event ledger fed by the BILLING_DEVICE transactional outbox."""
    restaurant = models.ForeignKey(
        RestaurantProfile,
        on_delete=models.CASCADE,
        related_name='sync_events',
    )
    subscription = models.ForeignKey(
        POSSubscription,
        on_delete=models.CASCADE,
        related_name='sync_events',
    )
    device = models.ForeignKey(
        RegisteredDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sync_events',
    )
    event_id = models.CharField(max_length=64)
    event_type = models.CharField(max_length=48, db_index=True)
    entity_id = models.CharField(max_length=128, db_index=True)
    entity_version = models.PositiveIntegerField(default=1)
    payload = models.JSONField(default=dict, blank=True)
    event_timestamp = models.DateTimeField(db_index=True)
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['restaurant', 'event_id'],
                name='uq_sync_event_restaurant_event_id',
            ),
        ]
        indexes = [
            models.Index(fields=['restaurant', 'event_type', 'event_timestamp']),
        ]


class AnalyticsOrder(models.Model):
    """Read-optimized bill projection for cloud analytics (no sensitive card data)."""
    restaurant = models.ForeignKey(
        RestaurantProfile,
        on_delete=models.CASCADE,
        related_name='analytics_orders',
    )
    order_uuid = models.CharField(max_length=128)
    invoice_number = models.CharField(max_length=64, blank=True, default='')
    order_type = models.CharField(max_length=24, default='DINE_IN')
    order_status = models.CharField(max_length=24, default='COMPLETED', db_index=True)
    payment_status = models.CharField(max_length=24, default='PAID')
    cashier_name = models.CharField(max_length=128, blank=True, default='')
    subtotal_minor = models.BigIntegerField(default=0)
    discount_minor = models.BigIntegerField(default=0)
    tax_minor = models.BigIntegerField(default=0)
    grand_total_minor = models.BigIntegerField(default=0)
    cash_minor = models.BigIntegerField(default=0)
    upi_minor = models.BigIntegerField(default=0)
    card_minor = models.BigIntegerField(default=0)
    other_minor = models.BigIntegerField(default=0)
    item_count = models.PositiveIntegerField(default=0)
    items_summary = models.JSONField(default=list, blank=True)
    ordered_at = models.DateTimeField(db_index=True)
    entity_version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-ordered_at']
        constraints = [
            models.UniqueConstraint(
                fields=['restaurant', 'order_uuid'],
                name='uq_analytics_order_restaurant_uuid',
            ),
        ]
        indexes = [
            models.Index(fields=['restaurant', 'order_status', 'ordered_at']),
        ]


class AnalyticsExpense(models.Model):
    """Read-optimized expense projection for cloud P&L analytics."""
    restaurant = models.ForeignKey(
        RestaurantProfile,
        on_delete=models.CASCADE,
        related_name='analytics_expenses',
    )
    expense_uuid = models.CharField(max_length=128)
    title = models.CharField(max_length=200)
    category_name = models.CharField(max_length=120, default='General')
    expense_type = models.CharField(max_length=32, default='VARIABLE')
    amount_minor = models.BigIntegerField(default=0)
    payment_method = models.CharField(max_length=32, default='CASH')
    expense_date = models.DateField(db_index=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    entity_version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-expense_date', '-updated_at']
        constraints = [
            models.UniqueConstraint(
                fields=['restaurant', 'expense_uuid'],
                name='uq_analytics_expense_restaurant_uuid',
            ),
        ]
        indexes = [
            models.Index(fields=['restaurant', 'is_deleted', 'expense_date']),
        ]


class AnalyticsInventoryItem(models.Model):
    """Read-optimized inventory snapshot synced from the BILLING_DEVICE."""
    restaurant = models.ForeignKey(
        RestaurantProfile,
        on_delete=models.CASCADE,
        related_name='analytics_inventory',
    )
    item_uuid = models.CharField(max_length=128)
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=120, default='General')
    unit = models.CharField(max_length=24, default='pcs')
    current_stock = models.FloatField(default=0)
    min_stock = models.FloatField(default=0)
    cost_per_unit_minor = models.BigIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    entity_version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['restaurant', 'item_uuid'],
                name='uq_analytics_inventory_restaurant_uuid',
            ),
        ]
        indexes = [
            models.Index(fields=['restaurant', 'is_active']),
        ]


class AnalyticsKOT(models.Model):
    """Read-optimized KOT summary projection for order statistics."""
    restaurant = models.ForeignKey(
        RestaurantProfile,
        on_delete=models.CASCADE,
        related_name='analytics_kots',
    )
    kot_uuid = models.CharField(max_length=128)
    kot_number = models.CharField(max_length=64, blank=True, default='')
    order_uuid = models.CharField(max_length=128, blank=True, default='')
    order_type = models.CharField(max_length=24, default='DINE_IN')
    status = models.CharField(max_length=24, default='PENDING', db_index=True)
    item_count = models.PositiveIntegerField(default=0)
    created_at_device = models.DateTimeField(db_index=True)
    entity_version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at_device']
        constraints = [
            models.UniqueConstraint(
                fields=['restaurant', 'kot_uuid'],
                name='uq_analytics_kot_restaurant_uuid',
            ),
        ]
        indexes = [
            models.Index(fields=['restaurant', 'status', 'created_at_device']),
        ]


class DeviceSyncCheckpoint(models.Model):
    """Tracks last acknowledged event sequence per billing device."""
    restaurant = models.ForeignKey(
        RestaurantProfile,
        on_delete=models.CASCADE,
        related_name='sync_checkpoints',
    )
    device = models.OneToOneField(
        RegisteredDevice,
        on_delete=models.CASCADE,
        related_name='sync_checkpoint',
    )
    last_ack_seq = models.BigIntegerField(default=0)
    last_event_id = models.CharField(max_length=64, blank=True, default='')
    last_synced_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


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
        ('DEVICE_ROLE_CHANGED', 'Device role changed'),
        ('DEVICE_VERIFIED', 'Device challenge verified'),
        ('DEVICE_PROOF_FAILED', 'Device proof failed'),
        ('RESTAURANT_PROFILE_CREATED', 'Restaurant profile created'),
        ('RESTAURANT_PROFILE_UPDATED', 'Restaurant profile updated'),
        ('ANALYTICS_SYNC_RECEIVED', 'Analytics events synced'),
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
