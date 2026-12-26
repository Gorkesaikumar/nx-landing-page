import hmac
import logging

from django.conf import settings
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.orders.models import Customer
from django.db import connection
from django.http import HttpResponse
from .models import DeviceActivation, DeviceCredential, DeviceRecoveryChallenge, License, LicenseCertificate, LicenseEvent, LicenseRecoveryHistory
from .services.device_credential_service import (
    issue_sync_challenge,
    register_device_credential,
    revoke_device_credential,
    verify_sync_challenge_and_issue,
)
from .services.licensing_service import (
    activate_license,
    deactivate_device,
    export_certificate_file,
    issue_device_bound_license,
    issue_manual_license,
    recover_by_device,
    recover_with_verified_mobile,
    renew_license,
    revoke_license,
    validate_installation_id_for_issuance,
    verify_license,
)
from .services.otp_service import issue_otp, normalize_mobile, verify_otp
from .services.signing_service import get_public_key_info

logger = logging.getLogger(__name__)


def _client_ip(request) -> str:
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR') or ''


def _require_admin_token(request) -> bool:
    configured = getattr(settings, 'LICENSING_ADMIN_API_TOKEN', '').strip()
    if not configured:
        return False
    auth = request.headers.get('Authorization', '')
    if not auth.lower().startswith('bearer '):
        return False
    provided = auth[7:].strip()
    return bool(provided) and hmac.compare_digest(provided, configured)


class LicensingHealthAPIView(APIView):
    """Public health probe for Nginx / uptime monitors / Nextora POS Mobile."""
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        db_ok = False
        try:
            with connection.cursor() as cur:
                cur.execute('SELECT 1')
                db_ok = cur.fetchone() == (1,)
        except Exception:
            db_ok = False

        signing_ok = False
        key_id = None
        try:
            info = get_public_key_info()
            signing_ok = True
            key_id = info.get('keyId')
        except RuntimeError:
            signing_ok = False

        healthy = db_ok and signing_ok
        return Response(
            {
                'status': 'ok' if healthy else 'degraded',
                'service': 'Nextora Central Licence Authority',
                'version': '2.0.0',
                'database': 'ok' if db_ok else 'error',
                'signing': 'ready' if signing_ok else 'unconfigured',
                'key_id': key_id,
                'server_time': timezone.now().isoformat(),
            },
            status=200 if healthy else 503,
        )


class LicensingCheckRenewalAPIView(APIView):
    """Mobile renewal check endpoint matching NextoraMiniPOS `checkRenewalOnline`."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        license_ref = (
            request.data.get('license_id')
            or request.data.get('licenseId')
            or request.data.get('license_key')
            or ''
        )
        device_id = request.data.get('device_id') or request.data.get('installation_id') or ''
        ok, data, _ = verify_license(license_ref, device_id)
        if not ok:
            return Response(
                {
                    'renewed': False,
                    'status': data.get('status'),
                    'reason': data.get('reason'),
                    'message': data.get('error'),
                    'server_time': timezone.now().isoformat(),
                },
                status=200,
            )

        expires_at = data.get('expires_at')
        days_remaining = None
        if expires_at:
            from datetime import datetime
            try:
                exp_dt = datetime.fromisoformat(expires_at.replace('Z', '+00:00'))
                days_remaining = max(0, (exp_dt - timezone.now()).days)
            except ValueError:
                pass
        return Response(
            {
                'renewed': True,
                'status': data.get('status'),
                'reason': 'LICENSE_ACTIVE',
                'expires_at': expires_at,
                'days_remaining': days_remaining,
                'entitlement': data.get('entitlement'),
                'server_time': data.get('server_time'),
                'message': 'Licence is active and up to date.',
            },
            status=200,
        )


class LicensingPublicKeyAPIView(APIView):
    """Returns the server's public Ed25519 verification key (never private)."""
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        try:
            return Response({'success': True, **get_public_key_info()})
        except RuntimeError:
            return Response({'success': False, 'error': 'Signing key not configured.'}, status=503)


class LicensingSendOtpAPIView(APIView):
    """Rate-limited, enumeration-safe OTP challenge endpoint for mobile recovery."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        mobile = request.data.get('mobile_number') or request.data.get('phone') or ''
        purpose = (request.data.get('purpose') or 'RECOVERY').upper()
        if purpose not in ('RECOVERY', 'DEACTIVATE'):
            purpose = 'RECOVERY'

        ok, data = issue_otp(mobile, purpose=purpose, ip_address=_client_ip(request))
        if not ok:
            http_code = 429 if data.get('code') == 'RATE_LIMITED' else 400
            return Response({'success': False, **data}, status=http_code)
        return Response({'success': True, **data}, status=200)


class LicensingActivateAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        license_key = request.data.get('license_key') or request.data.get('licenseKey') or ''
        device_id = request.data.get('device_id') or request.data.get('installation_id') or ''
        device_name = request.data.get('device_name') or ''
        platform = request.data.get('platform') or 'ANDROID'
        app_version = request.data.get('app_version') or ''

        _, data, code = activate_license(
            license_key=license_key,
            installation_id=device_id,
            device_name=device_name,
            platform=platform,
            app_version=app_version,
        )
        # Optional cryptographic device credential registration during authorized activation
        device_pub_key = (request.data.get('device_public_key') or '').strip()
        if code == 200 and data.get('success') and device_pub_key:
            lic = License.objects.filter(license_uuid=data.get('license_id')).first()
            act = DeviceActivation.objects.filter(license=lic, installation_id=device_id.strip().upper().replace(' ', ''), status='ACTIVE').first() if lic else None
            if lic and act:
                reg_ok, reg_data, _ = register_device_credential(
                    license_obj=lic,
                    activation=act,
                    public_key_spki_b64=device_pub_key,
                    algorithm=request.data.get('device_key_algorithm') or 'ECDSA_P256_SHA256',
                    actor='Mobile App Activation',
                )
                if reg_ok:
                    data['device_credential'] = reg_data
        return Response(data, status=code)


class LicensingVerifyAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        license_ref = (
            request.data.get('license_id')
            or request.data.get('licenseId')
            or request.data.get('license_key')
            or request.data.get('licenseKey')
            or ''
        )
        device_id = request.data.get('device_id') or request.data.get('installation_id') or ''
        client_rev = request.data.get('license_revision')
        if client_rev is not None:
            try:
                client_rev = int(client_rev)
            except (TypeError, ValueError):
                client_rev = None

        _, data, code = verify_license(license_ref, device_id, client_revision=client_rev)
        return Response(data, status=code)


class LicensingRecoverAPIView(APIView):
    """
    Hybrid licence recovery:
    - If `mobile_number` + `otp` provided: OTP-verified recovery (works on new phone / factory reset!).
    - Else: same-device `device_id` auto-recovery (reinstall on same phone).
    """
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        device_id = request.data.get('device_id') or request.data.get('installation_id') or ''
        device_name = request.data.get('device_name') or ''
        platform = request.data.get('platform') or 'ANDROID'
        app_version = request.data.get('app_version') or ''
        idempotency_key = request.data.get('idempotency_key') or request.headers.get('X-Idempotency-Key', '')

        mobile = request.data.get('mobile_number') or request.data.get('phone') or ''
        otp = request.data.get('otp') or ''

        if mobile and otp:
            ok, norm_mobile, err_code = verify_otp(mobile, otp, purpose='RECOVERY')
            if not ok:
                return Response(
                    {
                        'success': False,
                        'valid': False,
                        'reason': err_code,
                        'error': 'Invalid or expired verification code.',
                    },
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            replace_existing = request.data.get('replace_existing', True)
            if isinstance(replace_existing, str):
                replace_existing = replace_existing.lower() in ('1', 'true', 'yes')

            _, data, code = recover_with_verified_mobile(
                mobile_number=norm_mobile,
                new_installation_id=device_id,
                replace_existing=bool(replace_existing),
                device_name=device_name,
                platform=platform,
                app_version=app_version,
                idempotency_key=idempotency_key,
            )
            # Register new Android Keystore public key after successful OTP verification
            device_pub_key = (request.data.get('device_public_key') or '').strip()
            if code == 200 and data.get('success') and device_pub_key:
                lic = License.objects.filter(license_uuid=data.get('license_id')).first()
                act = DeviceActivation.objects.filter(license=lic, installation_id=device_id.strip().upper().replace(' ', ''), status='ACTIVE').first() if lic else None
                if lic and act:
                    reg_ok, reg_data, _ = register_device_credential(
                        license_obj=lic,
                        activation=act,
                        public_key_spki_b64=device_pub_key,
                        algorithm=request.data.get('device_key_algorithm') or 'ECDSA_P256_SHA256',
                        actor='OTP Recovery',
                    )
                    if reg_ok:
                        data['device_credential'] = reg_data
            return Response(data, status=code)

        _, data, code = recover_by_device(
            installation_id=device_id,
            device_name=device_name,
            app_version=app_version,
            idempotency_key=idempotency_key,
        )
        return Response(data, status=code)


class LicensingStatusAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        device_id = (request.GET.get('device_id') or request.GET.get('installation_id') or '').strip()
        license_ref = (request.GET.get('license_id') or request.GET.get('license_key') or '').strip()

        if license_ref and device_id:
            _, data, code = verify_license(license_ref, device_id)
            return Response(data, status=code)
        if device_id:
            _, data, code = recover_by_device(device_id)
            return Response(data, status=code)
        return Response({'error': 'Provide device_id (and optionally license_id).'}, status=400)


class LicensingDeviceRegisterAPIView(APIView):
    """Registers or heartbeats a device on an existing valid licence."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        license_key = request.data.get('license_key') or ''
        device_id = request.data.get('device_id') or request.data.get('installation_id') or ''
        _, data, code = activate_license(
            license_key=license_key,
            installation_id=device_id,
            device_name=request.data.get('device_name') or '',
            platform=request.data.get('platform') or 'ANDROID',
            app_version=request.data.get('app_version') or '',
        )
        return Response(data, status=code)


class LicensingDeactivateDeviceAPIView(APIView):
    """Requires Bearer admin token OR verified OTP for the owning customer."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        license_ref = request.data.get('license_id') or request.data.get('license_key') or ''
        device_id = request.data.get('device_id') or request.data.get('installation_id') or ''
        reason = request.data.get('reason') or 'Deactivated via API'

        lic = (
            License.objects.select_related('customer').filter(license_uuid=license_ref).first()
            or License.objects.select_related('customer').filter(license_key=license_ref.upper()).first()
        )
        if not lic:
            return Response({'success': False, 'error': 'Licence not found.'}, status=404)

        is_admin = _require_admin_token(request)
        if not is_admin:
            mobile = request.data.get('mobile_number') or ''
            otp = request.data.get('otp') or ''
            ok, norm_mobile, _ = verify_otp(mobile, otp, purpose='DEACTIVATE')
            if not ok or norm_mobile != normalize_mobile(lic.customer.mobile_number):
                return Response({'success': False, 'error': 'Unauthorized.'}, status=401)

        actor = 'Admin API' if is_admin else 'Customer OTP'
        removed = deactivate_device(lic, device_id, reason=reason, actor=actor)
        if not removed:
            return Response({'success': False, 'error': 'Active device binding not found.'}, status=404)
        return Response({'success': True, 'license_revision': lic.license_revision})


class LicensingRenewAPIView(APIView):
    """Admin-only (Bearer token) licence renewal endpoint."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        if not _require_admin_token(request):
            return Response({'success': False, 'error': 'Unauthorized.'}, status=401)

        license_ref = request.data.get('license_id') or request.data.get('license_key') or ''
        duration_days = int(request.data.get('duration_days') or 365)
        notes = request.data.get('notes') or ''

        lic = (
            License.objects.filter(license_uuid=license_ref).first()
            or License.objects.filter(license_key=license_ref.upper()).first()
        )
        if not lic:
            return Response({'success': False, 'error': 'Licence not found.'}, status=404)

        updated = renew_license(lic, duration_days=duration_days, actor='Manager API', notes=notes)
        return Response({
            'success': True,
            'license_id': updated.license_uuid,
            'license_key': updated.license_key,
            'status': updated.status,
            'expires_at': updated.expires_at.isoformat() if updated.expires_at else None,
            'license_revision': updated.license_revision,
        })


class LicensingAdminSummaryAPIView(APIView):
    """Manager dashboard stats (Bearer token protected)."""
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        if not _require_admin_token(request):
            return Response({'success': False, 'error': 'Unauthorized.'}, status=401)

        return Response({
            'total_licences': License.objects.count(),
            'active_licences': License.objects.filter(status='ACTIVE').count(),
            'unused_licences': License.objects.filter(status='UNUSED').count(),
            'expired_licences': License.objects.filter(status='EXPIRED').count(),
            'revoked_licences': License.objects.filter(status='REVOKED').count(),
            'active_devices': DeviceActivation.objects.filter(status='ACTIVE').count(),
            'recovery_requests': LicenseRecoveryHistory.objects.count(),
            'server_time': timezone.now().isoformat(),
        })


class LicensingAdminListAPIView(APIView):
    """Manager sync list/search (Bearer token protected)."""
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        if not _require_admin_token(request):
            return Response({'success': False, 'error': 'Unauthorized.'}, status=401)

        q = (request.GET.get('q') or '').strip()
        status_filter = (request.GET.get('status') or 'ALL').upper()

        qs = License.objects.select_related('customer').prefetch_related('activations').all()
        if status_filter != 'ALL':
            qs = qs.filter(status=status_filter)
        if q:
            qs = qs.filter(
                Q(license_key__icontains=q)
                | Q(license_uuid__icontains=q)
                | Q(customer__full_name__icontains=q)
                | Q(customer__mobile_number__icontains=q)
                | Q(customer__email__icontains=q)
            )

        items = []
        for lic in qs[:200]:
            items.append({
                'license_id': lic.license_uuid,
                'license_key': lic.license_key,
                'product_code': lic.product_code,
                'license_type': lic.license_type,
                'status': lic.status,
                'max_devices': lic.max_devices,
                'active_devices': lic.activations.filter(status='ACTIVE').count(),
                'license_revision': lic.license_revision,
                'purchase_date': lic.purchase_date.isoformat(),
                'expires_at': lic.expires_at.isoformat() if lic.expires_at else None,
                'last_verified_at': lic.last_verified_at.isoformat() if lic.last_verified_at else None,
                'customer': {
                    'name': lic.customer.full_name,
                    'mobile_number': lic.customer.mobile_number,
                    'email': lic.customer.email,
                },
                'devices': [
                    {
                        'installation_id': a.installation_id,
                        'device_name': a.device_name,
                        'platform': a.platform,
                        'status': a.status,
                        'last_seen_at': a.last_seen_at.isoformat(),
                    }
                    for a in lic.activations.all()[:10]
                ],
            })
        return Response({'success': True, 'count': len(items), 'licenses': items})


class LicensingAdminIssueAPIView(APIView):
    """
    Authoritative Central Licence Issuance API for NEXTORA-POS-MANAGER.
    ENFORCES: NO INSTALLATION ID = NO DEVICE-BOUND LICENCE ISSUANCE.
    Only explicit `mode='ORDER_ENTITLEMENT'` may create an unbound UNUSED record
    for pre-install paid e-commerce orders.
    """
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        if not _require_admin_token(request):
            return Response({'success': False, 'error': 'Unauthorized.'}, status=401)

        mobile = normalize_mobile(request.data.get('mobile_number') or '')
        full_name = (request.data.get('full_name') or '').strip()
        email = (request.data.get('email') or '').strip()
        if not mobile or not full_name:
            return Response({'success': False, 'error': 'full_name and mobile_number are required.'}, status=400)

        mode = (request.data.get('mode') or 'DEVICE_BOUND').strip().upper()
        installation_id = (
            request.data.get('installation_id')
            or request.data.get('device_id')
            or ''
        ).strip()

        if mode != 'ORDER_ENTITLEMENT' and not installation_id:
            return Response(
                {
                    'success': False,
                    'code': 'INSTALLATION_ID_REQUIRED',
                    'error': 'Device Installation ID is mandatory to issue a device-bound licence.',
                },
                status=400,
            )

        customer, _ = Customer.objects.update_or_create(
            mobile_number=mobile,
            defaults={'full_name': full_name, 'email': email or f'{mobile}@nextora.local'},
        )

        if mode == 'ORDER_ENTITLEMENT':
            try:
                lic = issue_manual_license(
                    customer=customer,
                    product_code=request.data.get('product_code') or 'NEXTORA_MINI_POS',
                    duration_days=int(request.data.get('duration_days') or 365),
                    max_devices=int(request.data.get('max_devices') or 1),
                    license_type=request.data.get('license_type') or 'SUBSCRIPTION',
                    license_key=request.data.get('license_key') or None,
                    license_uuid=request.data.get('license_uuid') or None,
                    source=request.data.get('source') or 'MANAGER_SYNC',
                    actor='Manager Sync API',
                    notes=request.data.get('notes') or '',
                )
            except ValueError as exc:
                return Response({'success': False, 'error': str(exc)}, status=409)
            return Response({
                'success': True,
                'license_id': lic.license_uuid,
                'license_key': lic.license_key,
                'status': lic.status,
                'expires_at': lic.expires_at.isoformat() if lic.expires_at else None,
            }, status=201)

        _, payload, http_code = issue_device_bound_license(
            customer=customer,
            installation_id=installation_id,
            product_code=request.data.get('product_code') or 'NEXTORA_MINI_POS',
            duration_days=int(request.data.get('duration_days') or 365),
            max_devices=int(request.data.get('max_devices') or 1),
            license_type=request.data.get('license_type') or 'SUBSCRIPTION',
            license_key=request.data.get('license_key') or None,
            license_uuid=request.data.get('license_uuid') or None,
            device_name=request.data.get('device_name') or '',
            platform=request.data.get('platform') or '',
            app_version=request.data.get('app_version') or '',
            source=request.data.get('source') or 'DESKTOP_MANAGER',
            actor=request.data.get('actor') or 'Desktop Manager',
            notes=request.data.get('notes') or '',
        )
        return Response(payload, status=http_code)


class LicensingAdminValidateInstallationAPIView(APIView):
    """Pre-flight Installation ID validation & conflict check (Bearer protected)."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        if not _require_admin_token(request):
            return Response({'success': False, 'error': 'Unauthorized.'}, status=401)
        installation_id = request.data.get('installation_id') or request.data.get('device_id') or ''
        product_code = request.data.get('product_code') or 'NEXTORA_MINI_POS'
        result = validate_installation_id_for_issuance(installation_id, product_code)
        return Response(result, status=200 if result['valid'] else 400)


class LicensingAdminCertificateDownloadAPIView(APIView):
    """Downloads exact stored .nextora-license JSON without re-signing (Bearer protected)."""
    authentication_classes = []
    permission_classes = []

    def get(self, request, license_id):
        if not _require_admin_token(request):
            return Response({'success': False, 'error': 'Unauthorized.'}, status=401)
        inst_id = (request.GET.get('installation_id') or '').strip()
        exported = export_certificate_file(license_id, inst_id)
        if not exported:
            return Response({'success': False, 'error': 'No signed certificate found for this licence.'}, status=404)
        filename, content = exported
        resp = HttpResponse(content, content_type='application/json')
        resp['Content-Disposition'] = f'attachment; filename="{filename}"'
        return resp


class LicensingAdminRevokeAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request, license_id):
        if not _require_admin_token(request):
            return Response({'success': False, 'error': 'Unauthorized.'}, status=401)
        lic = get_object_or_404(License, license_uuid=license_id)
        reason = request.data.get('reason') or 'Revoked via Manager API'
        revoke_license(lic, reason=reason, actor='Manager API')
        return Response({'success': True, 'license_id': lic.license_uuid, 'status': lic.status})


class LicensingAdminEventsAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, license_id):
        if not _require_admin_token(request):
            return Response({'success': False, 'error': 'Unauthorized.'}, status=401)
        lic = get_object_or_404(License, license_uuid=license_id)
        events = LicenseEvent.objects.filter(license=lic)[:100]
        return Response({
            'success': True,
            'events': [
                {
                    'event_type': e.event_type,
                    'actor': e.actor,
                    'installation_id': e.installation_id,
                    'metadata': e.metadata,
                    'created_at': e.created_at.isoformat(),
                }
                for e in events
            ],
        })


class LicensingSyncChallengeAPIView(APIView):
    """Issues a short-lived single-use challenge nonce for registered device proof."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        installation_id = request.data.get('installation_id') or request.data.get('device_id') or ''
        public_key_fp = request.data.get('public_key_fingerprint') or request.data.get('fingerprint') or ''
        product_code = request.data.get('product_code') or 'NEXTORA_MINI_POS'
        _, data, code = issue_sync_challenge(
            installation_id=installation_id,
            public_key_fingerprint=public_key_fp,
            product_code=product_code,
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)


class LicensingSyncVerifyAPIView(APIView):
    """Verifies signed device proof, consumes nonce atomically, and returns Ed25519 licence."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        idempotency_key = request.data.get('idempotency_key') or request.headers.get('X-Idempotency-Key', '')
        _, data, code = verify_sync_challenge_and_issue(
            challenge_id=request.data.get('challenge_id') or '',
            nonce_b64=request.data.get('nonce') or '',
            installation_id=request.data.get('installation_id') or request.data.get('device_id') or '',
            signature_b64=request.data.get('signature') or '',
            product_code=request.data.get('product_code') or 'NEXTORA_MINI_POS',
            device_name=request.data.get('device_name') or '',
            app_version=request.data.get('app_version') or '',
            idempotency_key=idempotency_key,
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)


class LicensingDeviceCredentialRegisterAPIView(APIView):
    """
    Registers a device's asymmetric public key (SPKI DER base64).
    Requires proof of ownership: valid active licence_key bound to device OR verified OTP.
    """
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        installation_id = (request.data.get('installation_id') or request.data.get('device_id') or '').strip().upper().replace(' ', '')
        public_key_spki_b64 = request.data.get('public_key') or request.data.get('device_public_key') or ''
        algorithm = request.data.get('algorithm') or request.data.get('device_key_algorithm') or 'ECDSA_P256_SHA256'
        license_key = (request.data.get('license_key') or '').strip().upper()
        mobile = request.data.get('mobile_number') or request.data.get('phone') or ''
        otp = request.data.get('otp') or ''

        if not installation_id or not public_key_spki_b64:
            return Response({'success': False, 'error': 'installation_id and public_key are required.'}, status=400)

        lic = None
        act = None
        actor = 'Mobile App'

        if mobile and otp:
            ok, norm_mobile, err_code = verify_otp(mobile, otp, purpose='RECOVERY')
            if not ok:
                return Response({'success': False, 'reason': err_code, 'error': 'Invalid or expired verification code.'}, status=401)
            lic = License.objects.select_related('customer').filter(customer__mobile_number=norm_mobile, status='ACTIVE').order_by('-created_at').first()
            act = DeviceActivation.objects.filter(license=lic, installation_id=installation_id, status='ACTIVE').first() if lic else None
            actor = 'OTP Verification'
        elif license_key:
            lic = License.objects.filter(license_key=license_key, status='ACTIVE').first()
            act = DeviceActivation.objects.filter(license=lic, installation_id=installation_id, status='ACTIVE').first() if lic else None
            actor = 'Licence Key Verification'
        else:
            return Response({'success': False, 'error': 'Provide license_key or verified mobile_number + otp to register device credential.'}, status=401)

        if not lic or not act:
            return Response({'success': False, 'error': 'No active matching device binding found.'}, status=403)

        _, data, code = register_device_credential(
            license_obj=lic,
            activation=act,
            public_key_spki_b64=public_key_spki_b64,
            algorithm=algorithm,
            actor=actor,
        )
        return Response(data, status=code)


class LicensingDeviceCredentialRevokeAPIView(APIView):
    """Revokes a registered device credential (Bearer admin token OR owning customer OTP)."""
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        credential_id = (request.data.get('credential_id') or '').strip()
        reason = request.data.get('reason') or 'Revoked via API'
        cred = DeviceCredential.objects.select_related('license', 'license__customer').filter(credential_uuid=credential_id).first()
        if not cred:
            return Response({'success': False, 'error': 'Device credential not found.'}, status=404)

        is_admin = _require_admin_token(request)
        if not is_admin:
            mobile = request.data.get('mobile_number') or ''
            otp = request.data.get('otp') or ''
            ok, norm_mobile, _ = verify_otp(mobile, otp, purpose='DEACTIVATE')
            if not ok or norm_mobile != normalize_mobile(cred.license.customer.mobile_number):
                return Response({'success': False, 'error': 'Unauthorized.'}, status=401)

        revoke_device_credential(cred, reason=reason, actor='Admin API' if is_admin else 'Customer OTP')
        return Response({'success': True, 'credential_id': cred.credential_uuid, 'status': cred.status})
