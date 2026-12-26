from django.core.management.base import BaseCommand

from apps.licensing.services.licensing_service import ensure_license_for_paid_order
from apps.orders.models import Order
from apps.payments.services.fulfillment import PAID_OR_FULFILLED_STATUSES


class Command(BaseCommand):
    help = "Finds PAID/fulfilled orders missing a Licence record and idempotently issues them."

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='List orders missing licences without creating records.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        missing_qs = (
            Order.objects.select_related('customer')
            .filter(status__in=PAID_OR_FULFILLED_STATUSES, license__isnull=True)
            .order_by('paid_at', 'created_at')
        )
        total = missing_qs.count()
        if total == 0:
            self.stdout.write(self.style.SUCCESS("All paid orders already have a licence record."))
            return

        self.stdout.write(f"Found {total} paid order(s) missing a licence.")
        issued = 0
        failed = 0
        for order in missing_qs:
            if dry_run:
                self.stdout.write(f"[DRY-RUN] Missing licence for order {order.order_id} (status={order.status})")
                continue
            try:
                lic = ensure_license_for_paid_order(order, actor='Reconciliation Command')
                if lic:
                    issued += 1
                    self.stdout.write(self.style.SUCCESS(f"Issued licence {lic.license_key} for order {order.order_id}"))
            except Exception as exc:
                failed += 1
                self.stderr.write(self.style.ERROR(f"Failed for order {order.order_id}: {exc}"))

        if not dry_run:
            self.stdout.write(f"Reconciliation complete: issued={issued}, failed={failed}")
