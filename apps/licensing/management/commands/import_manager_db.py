"""
Backward-compatible importer for NEXTORA-POS-MANAGER SQLite database records.
Opens the source database strictly read-only (`mode=ro`) and NEVER modifies it.

Usage:
  python manage.py import_manager_db --db "C:\\Users\\praveen\\AppData\\Roaming\\nextora-license-manager\\license-manager.db" --dry-run
  python manage.py import_manager_db --db "<path>" --apply
"""
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone as dt_tz

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.licensing.models import DeviceActivation, License, LicenseCertificate, LicenseEvent
from apps.licensing.services.installation_id import canonical_product_code, normalize_identifier
from apps.licensing.services.otp_service import normalize_mobile
from apps.orders.models import Customer


def _parse_iso(raw):
    if not raw:
        return None
    try:
        s = str(raw).replace('Z', '+00:00')
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=dt_tz.utc)
        return dt
    except ValueError:
        return None


def _map_status(raw_status):
    s = (raw_status or 'UNUSED').strip().upper()
    if s == 'DELETED':
        return 'REVOKED'
    if s in ('UNUSED', 'ACTIVE', 'EXPIRED', 'SUSPENDED', 'REVOKED'):
        return s
    return 'UNUSED'


class Command(BaseCommand):
    help = 'Safely audit (--dry-run) or idempotently import NEXTORA-POS-MANAGER SQLite licences (read-only source).'

    def add_arguments(self, parser):
        parser.add_argument('--db', required=True, help='Path to license-manager.db')
        parser.add_argument('--apply', action='store_true', help='Write imported records to central Django DB')
        parser.add_argument('--dry-run', action='store_true', help='Preview without modifying central DB (default)')

    def handle(self, *args, **options):
        db_path = options['db']
        do_apply = bool(options['apply']) and not bool(options['dry_run'])

        if not os.path.exists(db_path):
            raise CommandError(f'Source database not found: {db_path}')

        con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        cur = con.cursor()

        try:
            customers = {r['id']: dict(r) for r in cur.execute('SELECT * FROM customers').fetchall()}
            products = {r['id']: dict(r) for r in cur.execute('SELECT * FROM products').fetchall()}
            licenses_rows = [dict(r) for r in cur.execute('SELECT * FROM licenses ORDER BY id').fetchall()]
            activations_rows = [dict(r) for r in cur.execute('SELECT * FROM activations ORDER BY id').fetchall()]
        finally:
            con.close()

        # Detect cross-licence duplicate active Installation IDs before writing
        active_by_install = {}
        for act in activations_rows:
            if (act.get('status') or '').upper() == 'ACTIVE':
                nid = normalize_identifier(act.get('installation_id') or '')
                active_by_install.setdefault(nid, set()).add(act['license_id'])

        duplicates = {k: sorted(v) for k, v in active_by_install.items() if len(v) > 1}
        self.stdout.write(
            f"Source DB summary: {len(customers)} customers, {len(products)} products, "
            f"{len(licenses_rows)} licences, {len(activations_rows)} activations."
        )
        if duplicates:
            self.stdout.write(self.style.WARNING(
                f"Flagged {len(duplicates)} duplicate active Installation ID(s) across licences: {duplicates}"
            ))

        if not do_apply:
            self.stdout.write(self.style.SUCCESS(
                'Dry-run complete. Re-run with --apply (after backing up db.sqlite3) to import idempotently.'
            ))
            return

        created_lic = 0
        skipped_lic = 0
        created_act = 0

        with transaction.atomic():
            lic_map = {}
            for row in licenses_rows:
                cust_row = customers.get(row['customer_id'])
                prod_row = products.get(row['product_id'])
                if not cust_row or not prod_row:
                    continue

                raw_phone = cust_row.get('phone') or ''
                mobile = normalize_mobile(raw_phone)
                if len(mobile) < 10:
                    mobile = f"999{int(row['customer_id']):07d}"[-10:]

                customer, _ = Customer.objects.get_or_create(
                    mobile_number=mobile,
                    defaults={
                        'full_name': (cust_row.get('business_name') or cust_row.get('owner_name') or 'Customer').strip(),
                        'email': (cust_row.get('email') or '').strip() or f'{mobile}@nextora.local',
                    },
                )

                existing = License.objects.filter(license_key=row['license_key'].strip().upper()).first()
                if existing:
                    lic_map[row['id']] = existing
                    skipped_lic += 1
                    continue

                canon_prod = canonical_product_code(prod_row.get('product_code') or 'NXMV')
                mapped_status = _map_status(row.get('status'))
                lic = License.objects.create(
                    license_uuid=row.get('license_uuid') or str(uuid.uuid4()),
                    license_key=row['license_key'].strip().upper(),
                    customer=customer,
                    product_code=canon_prod,
                    product_id=canon_prod,
                    plan_code=row.get('license_type') or 'SUBSCRIPTION',
                    license_type=(row.get('license_type') or 'SUBSCRIPTION').upper(),
                    status=mapped_status,
                    max_devices=max(1, int(row.get('max_devices') or 1)),
                    license_revision=max(1, int(row.get('license_revision') or 1)),
                    purchase_date=_parse_iso(row.get('created_at')) or datetime.now(dt_tz.utc),
                    expires_at=_parse_iso(row.get('expires_at')),
                    revoked_at=_parse_iso(row.get('revoked_at')) if mapped_status == 'REVOKED' else None,
                    revocation_reason=row.get('revocation_reason') or row.get('deletion_reason') or '',
                    source='MANAGER_MIGRATION',
                    notes=f"Migrated from Desktop Manager DB (original status={row.get('status')}). {row.get('notes') or ''}".strip(),
                )
                LicenseEvent.objects.create(
                    license=lic,
                    event_type='SYNCED',
                    actor='import_manager_db',
                    metadata={'original_id': row['id'], 'original_status': row.get('status')},
                )
                lic_map[row['id']] = lic
                created_lic += 1

            for act in activations_rows:
                lic = lic_map.get(act['license_id'])
                if not lic:
                    continue
                norm_id = normalize_identifier(act.get('installation_id') or '')
                if not norm_id:
                    continue
                if DeviceActivation.objects.filter(activation_uuid=act.get('activation_uuid')).exists():
                    continue

                raw_act_status = (act.get('status') or 'ACTIVE').upper()
                if raw_act_status == 'ACTIVE' and lic.status != 'REVOKED':
                    mapped_act_status = 'ACTIVE'
                elif raw_act_status == 'TRANSFERRED':
                    mapped_act_status = 'REPLACED'
                elif raw_act_status == 'REVOKED_IN_RECORDS':
                    mapped_act_status = 'REVOKED'
                else:
                    mapped_act_status = 'DEACTIVATED'

                # Guard against partial unique index collisions inside same licence
                if mapped_act_status == 'ACTIVE' and DeviceActivation.objects.filter(
                    license=lic, installation_id=norm_id, status='ACTIVE'
                ).exists():
                    mapped_act_status = 'DEACTIVATED'

                dev_act = DeviceActivation.objects.create(
                    activation_uuid=act.get('activation_uuid') or str(uuid.uuid4()),
                    license=lic,
                    installation_id=norm_id,
                    device_id=norm_id,
                    device_name=(act.get('device_name') or '')[:200],
                    platform='DESKTOP' if lic.product_code == 'NEXTORA_DESKTOP' else 'ANDROID',
                    app_version=(act.get('app_version') or '')[:32],
                    status=mapped_act_status,
                    license_revision=lic.license_revision,
                    certificate_json=act.get('certificate') or '',
                    certificate_fingerprint=(act.get('certificate_fingerprint') or '')[:128],
                    activated_at=_parse_iso(act.get('activated_at')) or datetime.now(dt_tz.utc),
                    last_seen_at=_parse_iso(act.get('updated_at')) or datetime.now(dt_tz.utc),
                    deactivated_at=_parse_iso(act.get('deactivated_at')),
                    deactivation_reason=(act.get('deactivation_reason') or '')[:500],
                )
                created_act += 1

                if act.get('certificate'):
                    try:
                        env = json.loads(act['certificate'])
                        fp = env.get('publicKeyFingerprint') or (act.get('certificate_fingerprint') or '')
                        LicenseCertificate.objects.create(
                            certificate_uuid=str(uuid.uuid4()),
                            license=lic,
                            customer=lic.customer,
                            activation=dev_act,
                            product_id=lic.product_code,
                            installation_id=norm_id,
                            license_type=lic.license_type,
                            entitlements=env.get('payload', {}).get('features', ['ALL']),
                            license_revision=lic.license_revision,
                            issued_at=_parse_iso(env.get('payload', {}).get('issuedAt')) or datetime.now(dt_tz.utc),
                            expires_at=_parse_iso(env.get('payload', {}).get('expiresAt')),
                            signature=env.get('signature') or '',
                            signing_key_id=fp[:16],
                            public_key_fingerprint=fp,
                            payload_json=json.dumps(env.get('payload', {})),
                            envelope_json=act['certificate'],
                            is_revoked=(mapped_act_status in ('REVOKED', 'REPLACED') or lic.status == 'REVOKED'),
                        )
                    except (ValueError, TypeError):
                        pass

        self.stdout.write(self.style.SUCCESS(
            f'Migration complete: {created_lic} licences created, {skipped_lic} skipped (existing), {created_act} activations imported.'
        ))
