from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from apps.orders.admin_views import _staff_required_redirect
from apps.orders.models import Customer
from apps.products.models import ProductPackage
from .models import DeviceActivation, DeviceCredential, License, LicenseCertificate, LicenseEvent, LicenseRecoveryHistory
from .services.device_credential_service import revoke_device_credential
from .services.licensing_service import (
    deactivate_device,
    export_certificate_file,
    issue_device_bound_license,
    reissue_certificate,
    renew_license,
    revoke_license,
)
from .services.otp_service import normalize_mobile


def _can_manage_licences(user) -> bool:
    """Role-based permission check for issuing, renewing, reissuing, or revoking licences."""
    return bool(
        user.is_authenticated
        and user.is_staff
        and (
            user.is_superuser
            or user.has_perm('licensing.change_license')
            or user.has_perm('licensing.add_license')
        )
    )


class AdminLicensingDashboardView(View):
    template_name = 'admin/licensing_dashboard.html'

    def get(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        download_cert = (request.GET.get('download_cert') or '').strip()
        if download_cert:
            inst_id = (request.GET.get('installation_id') or '').strip()
            exported = export_certificate_file(download_cert, inst_id)
            if not exported:
                messages.error(request, 'No signed certificate is stored for that licence yet.')
                return redirect('/admin-portal/licensing/')
            filename, content = exported
            resp = HttpResponse(content, content_type='application/json')
            resp['Content-Disposition'] = f'attachment; filename="{filename}"'
            resp['X-Content-Type-Options'] = 'nosniff'
            return resp

        status_filter = request.GET.get('status', 'ALL').upper()
        q = request.GET.get('q', '').strip()

        qs = (
            License.objects.select_related('customer', 'order')
            .prefetch_related('activations', 'certificates', 'recoveries', 'events')
            .all()
        )
        if status_filter != 'ALL':
            qs = qs.filter(status=status_filter)
        if q:
            qs = qs.filter(
                Q(license_key__icontains=q)
                | Q(customer__full_name__icontains=q)
                | Q(customer__mobile_number__icontains=q)
                | Q(customer__email__icontains=q)
                | Q(activations__installation_id__icontains=q)
            ).distinct()

        licenses_list = list(qs[:200])
        for lic in licenses_list:
            active_act = next((a for a in lic.activations.all() if a.status == 'ACTIVE'), None)
            lic.primary_installation_id = active_act.installation_id if active_act else ''
            lic.has_certificate = any(True for _ in lic.certificates.all()) or bool(active_act and active_act.certificate_json)
            lic.active_bindings = [a for a in lic.activations.all() if a.status == 'ACTIVE']
            lic.recent_events = list(lic.events.all()[:10])

        context = {
            'licenses': licenses_list,
            'status_filter': status_filter,
            'search_query': q,
            'total_licences': License.objects.count(),
            'active_licences': License.objects.filter(status='ACTIVE').count(),
            'unused_licences': License.objects.filter(status='UNUSED').count(),
            'expired_licences': License.objects.filter(status='EXPIRED').count(),
            'revoked_licences': License.objects.filter(status='REVOKED').count(),
            'active_devices': DeviceActivation.objects.filter(status='ACTIVE').count(),
            'recovery_count': LicenseRecoveryHistory.objects.count(),
            'recent_recoveries': LicenseRecoveryHistory.objects.select_related('license', 'customer')[:15],
            'device_credentials': DeviceCredential.objects.select_related('license', 'activation')[:50],
            'active_credentials': DeviceCredential.objects.filter(status='ACTIVE').count(),
            'recent_activity': LicenseEvent.objects.select_related('license')[:15],
            'checkout_available': ProductPackage.objects.filter(is_active=True, product__is_active=True).exists(),
            'admin_user_label': request.user.get_full_name() or request.user.username,
            'can_manage_licences': _can_manage_licences(request.user),
        }
        return render(request, self.template_name, context)

    def post(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        action = request.POST.get('action')
        actor = request.user.get_full_name() or request.user.username

        if not _can_manage_licences(request.user):
            messages.error(request, 'You do not have permission to modify licences.')
            return redirect('/admin-portal/licensing/')

        if action == 'issue':
            name = request.POST.get('full_name', '').strip()
            mobile = normalize_mobile(request.POST.get('mobile_number', ''))
            email = request.POST.get('email', '').strip()
            installation_id = request.POST.get('installation_id', '').strip()
            product_code = (request.POST.get('product_code') or 'NEXTORA_MINI_POS').strip().upper()
            license_type = (request.POST.get('license_type') or 'SUBSCRIPTION').strip().upper()
            device_name = request.POST.get('device_name', '').strip()
            duration = int(request.POST.get('duration_days') or 365)
            max_devices = int(request.POST.get('max_devices') or 1)

            if not installation_id:
                messages.error(request, 'Device Installation ID is mandatory to issue a device-bound licence.')
                return redirect('/admin-portal/licensing/')

            if not name or len(mobile) != 10:
                messages.error(request, 'Provide customer name and valid 10-digit mobile number.')
                return redirect('/admin-portal/licensing/')

            customer, _ = Customer.objects.update_or_create(
                mobile_number=mobile,
                defaults={'full_name': name, 'email': email or f'{mobile}@nextora.local'},
            )
            ok, payload, _ = issue_device_bound_license(
                customer=customer,
                installation_id=installation_id,
                product_code=product_code,
                duration_days=duration,
                max_devices=max_devices,
                license_type=license_type,
                device_name=device_name,
                source='CENTRAL_SERVER',
                actor=actor,
                notes='Device-bound licence issued via Admin Portal',
            )
            if ok:
                messages.success(
                    request,
                    f"Issued device-bound licence {payload['license_key']} bound to {payload['installation_id']}.",
                )
            else:
                messages.error(request, payload.get('error') or 'Could not issue device-bound licence.')

        elif action == 'renew':
            lic = get_object_or_404(License, license_uuid=request.POST.get('license_uuid'))
            renew_license(lic, duration_days=int(request.POST.get('duration_days') or 365), actor=actor)
            messages.success(request, f'Renewed licence {lic.license_key}.')

        elif action == 'revoke':
            lic = get_object_or_404(License, license_uuid=request.POST.get('license_uuid'))
            revoke_license(lic, reason=request.POST.get('reason') or 'Revoked by admin', actor=actor)
            messages.success(request, f'Revoked licence {lic.license_key}.')

        elif action == 'reissue':
            lic = get_object_or_404(License, license_uuid=request.POST.get('license_uuid'))
            inst_id = (request.POST.get('installation_id') or '').strip()
            ok, payload, _ = reissue_certificate(lic, installation_id=inst_id, actor=actor)
            if ok:
                messages.success(
                    request,
                    f"Reissued signed certificate for {lic.license_key} (rev {payload['license_revision']}).",
                )
            else:
                messages.error(request, payload.get('error') or 'Could not reissue certificate.')

        elif action == 'deactivate_device':
            lic = get_object_or_404(License, license_uuid=request.POST.get('license_uuid'))
            inst_id = request.POST.get('installation_id', '').strip()
            if deactivate_device(lic, inst_id, reason='Deactivated by admin', actor=actor):
                # Also revoke active device credentials for the detached device
                for cred in DeviceCredential.objects.filter(license=lic, installation_id=inst_id, status='ACTIVE'):
                    revoke_device_credential(cred, reason='Device detached by admin', actor=actor)
                messages.success(request, f'Deactivated device {inst_id}.')
            else:
                messages.error(request, 'Active device binding not found.')

        elif action == 'revoke_credential':
            cred = get_object_or_404(DeviceCredential, credential_uuid=request.POST.get('credential_uuid'))
            reason = request.POST.get('reason') or 'Revoked by admin'
            revoke_device_credential(cred, reason=reason, actor=actor)
            messages.success(request, f'Revoked device credential {cred.public_key_fingerprint[:12]} for {cred.installation_id}.')

        return redirect('/admin-portal/licensing/')
