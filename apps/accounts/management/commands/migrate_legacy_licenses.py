"""
Safe legacy Ed25519 License -> POSSubscription migration command.
- Preserves ALL existing License records, signing keys, and payment history.
- Defaults to --dry-run unless --apply is explicitly passed.
- Flags ambiguous records for administrator review.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import AccountAuditLog, CustomerProfile, POSSubscription
from apps.licensing.models import License

User = get_user_model()


class Command(BaseCommand):
    help = 'Safely maps legacy Ed25519 License records to server-managed POSSubscription records.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Apply migration changes (default is dry-run).')

    def handle(self, *args, **options):
        apply_changes = bool(options.get('apply'))
        self.stdout.write(f"Legacy licence migration ({'APPLY' if apply_changes else 'DRY-RUN'})")

        migrated = 0
        skipped = 0
        flagged = 0

        for lic in License.objects.select_related('customer', 'order').all():
            if POSSubscription.objects.filter(legacy_license=lic).exists():
                skipped += 1
                continue

            cust = lic.customer
            if not cust or not cust.mobile_number:
                self.stdout.write(self.style.WARNING(f'FLAGGED (missing customer/mobile): {lic.license_key}'))
                flagged += 1
                continue

            status_map = {
                'ACTIVE': 'ACTIVE',
                'UNUSED': 'ACTIVE',
                'EXPIRED': 'EXPIRED',
                'SUSPENDED': 'SUSPENDED',
                'REVOKED': 'CANCELLED',
            }
            sub_status = status_map.get(lic.status, 'SUSPENDED')
            max_devs = max(3, int(lic.max_devices or 1))

            if not apply_changes:
                self.stdout.write(
                    f'WOULD MIGRATE: {lic.license_key} -> customer={cust.full_name} status={sub_status} max_devices={max_devs} expires={lic.expires_at}'
                )
                migrated += 1
                continue

            with transaction.atomic():
                profile = CustomerProfile.objects.filter(customer=cust).select_related('user').first()
                user = profile.user if profile else None
                if not user:
                    username = f'cust_{cust.mobile_number}'
                    user = User.objects.filter(username=username).first()
                    if not user:
                        user = User(username=username, email=cust.email or '', first_name=cust.full_name[:30])
                        user.set_unusable_password()
                        user.save()
                    CustomerProfile.objects.get_or_create(
                        user=user,
                        defaults={'customer': cust, 'registered_mobile': cust.mobile_number},
                    )

                POSSubscription.objects.create(
                    customer=cust,
                    user=user,
                    order=lic.order if (lic.order and not POSSubscription.objects.filter(order=lic.order).exists()) else None,
                    legacy_license=lic,
                    product_code=lic.product_code,
                    starts_at=lic.activated_at or lic.purchase_date,
                    expires_at=lic.expires_at,
                    status=sub_status,
                    max_devices=max_devs,
                    offline_grace_days=7,
                    notes=f'Migrated from legacy licence {lic.license_key}',
                )
                AccountAuditLog.objects.create(
                    user=user,
                    event_type='LEGACY_MIGRATED',
                    actor='Migration Command',
                    metadata={'legacy_license_key': lic.license_key, 'preserved_expiry': str(lic.expires_at)},
                )
                migrated += 1

        self.stdout.write(self.style.SUCCESS(f'Summary: migrated={migrated} skipped={skipped} flagged={flagged}'))
