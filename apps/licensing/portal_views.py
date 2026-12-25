"""
Customer Self-Service Licence Portal (`/my-licence/`).
Protected by server-side OTP-verified session (`customer_portal_mobile`).
Never exposes licence details, Installation IDs, or certificates to unauthenticated visitors.
"""
from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views import View

from apps.licensing.models import License, LicenseRecoveryHistory
from apps.licensing.services.installation_id import check_installation_product_compatibility
from apps.licensing.services.licensing_service import (
    export_certificate_file,
    recover_with_verified_mobile,
)
from apps.licensing.services.otp_service import issue_otp, normalize_mobile, verify_otp

SESSION_MOBILE_KEY = 'customer_portal_mobile'
SESSION_PENDING_MOBILE_KEY = 'customer_portal_pending_mobile'


def _client_ip(request) -> str:
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR') or ''


class CustomerLicencePortalView(View):
    template_name = 'licensing/my_licence.html'

    def get(self, request):
        verified_mobile = request.session.get(SESSION_MOBILE_KEY, '')
        if not verified_mobile:
            pending_mobile = request.session.get(SESSION_PENDING_MOBILE_KEY, '')
            dev_otp = request.session.pop('customer_portal_dev_otp', '')
            return render(
                request,
                self.template_name,
                {
                    'authenticated': False,
                    'pending_mobile': pending_mobile,
                    'dev_otp': dev_otp if (settings.DEBUG and settings.LICENSING_OTP_PROVIDER == 'console') else '',
                },
            )

        # Handle authenticated certificate download strictly scoped to verified mobile
        dl_uuid = (request.GET.get('download') or '').strip()
        if dl_uuid:
            lic = License.objects.filter(
                license_uuid=dl_uuid,
                customer__mobile_number=verified_mobile,
            ).first()
            if not lic:
                messages.error(request, 'Licence not found for this verified mobile number.')
                return redirect('/my-licence/')
            exported = export_certificate_file(lic.license_uuid)
            if not exported:
                messages.error(request, 'No signed device certificate exists yet. Activate or restore a device below.')
                return redirect('/my-licence/')
            filename, content = exported
            resp = HttpResponse(content, content_type='application/json')
            resp['Content-Disposition'] = f'attachment; filename="{filename}"'
            return resp

        licenses = list(
            License.objects.filter(customer__mobile_number=verified_mobile)
            .select_related('customer', 'order')
            .prefetch_related('activations', 'certificates')
            .order_by('-created_at')
        )
        for lic in licenses:
            lic.active_activations = [a for a in lic.activations.all() if a.status == 'ACTIVE']
            lic.has_cert = bool(lic.certificates.all()) or any(a.certificate_json for a in lic.active_activations)

        recoveries = LicenseRecoveryHistory.objects.filter(
            customer__mobile_number=verified_mobile
        ).select_related('license')[:20]

        return render(
            request,
            self.template_name,
            {
                'authenticated': True,
                'verified_mobile': verified_mobile,
                'licenses': licenses,
                'recoveries': recoveries,
            },
        )

    def post(self, request):
        action = (request.POST.get('action') or '').strip()

        if action == 'logout':
            request.session.pop(SESSION_MOBILE_KEY, None)
            request.session.pop(SESSION_PENDING_MOBILE_KEY, None)
            request.session.pop('customer_portal_dev_otp', None)
            messages.success(request, 'You have signed out of the licence portal.')
            return redirect('/my-licence/')

        if action == 'send_otp':
            mobile = normalize_mobile(request.POST.get('mobile_number', ''))
            ok, data = issue_otp(mobile, purpose='RECOVERY', ip_address=_client_ip(request))
            if not ok:
                messages.error(request, data.get('error') or 'Could not send verification code.')
                return redirect('/my-licence/')
            request.session[SESSION_PENDING_MOBILE_KEY] = mobile
            if settings.DEBUG and settings.LICENSING_OTP_PROVIDER == 'console' and data.get('dev_otp'):
                request.session['customer_portal_dev_otp'] = data['dev_otp']
            messages.success(request, 'If a licence is registered for this number, a verification code has been sent.')
            return redirect('/my-licence/')

        if action == 'verify_otp':
            mobile = normalize_mobile(
                request.POST.get('mobile_number') or request.session.get(SESSION_PENDING_MOBILE_KEY, '')
            )
            otp = (request.POST.get('otp') or '').strip()
            ok, norm_mobile, err = verify_otp(mobile, otp, purpose='RECOVERY')
            if not ok:
                messages.error(request, 'Invalid or expired verification code. Please try again.')
                return redirect('/my-licence/')
            request.session[SESSION_MOBILE_KEY] = norm_mobile
            request.session.pop(SESSION_PENDING_MOBILE_KEY, None)
            request.session.pop('customer_portal_dev_otp', None)
            messages.success(request, 'Mobile number verified.')
            return redirect('/my-licence/')

        if action == 'change_mobile':
            request.session.pop(SESSION_PENDING_MOBILE_KEY, None)
            request.session.pop('customer_portal_dev_otp', None)
            return redirect('/my-licence/')

        verified_mobile = request.session.get(SESSION_MOBILE_KEY, '')
        if not verified_mobile:
            messages.error(request, 'Please verify your mobile number first.')
            return redirect('/my-licence/')

        if action == 'recover_device':
            new_installation_id = (request.POST.get('new_installation_id') or '').strip()
            device_name = (request.POST.get('device_name') or 'Customer recovery').strip()[:120]
            compat_ok, compat_err = check_installation_product_compatibility(new_installation_id, 'NEXTORA_MINI_POS')
            if not compat_ok:
                messages.error(request, compat_err)
                return redirect('/my-licence/')

            ok, data, _ = recover_with_verified_mobile(
                mobile_number=verified_mobile,
                new_installation_id=new_installation_id,
                replace_existing=True,
                device_name=device_name,
                platform='ANDROID',
                app_version='portal',
            )
            if ok:
                messages.success(
                    request,
                    f"Licence restored to {data.get('entitlement', {}).get('payload', {}).get('installationId', new_installation_id)}. You can download the signed .nextora-license file below.",
                )
            else:
                messages.error(request, data.get('error') or 'Could not restore licence to this device.')
            return redirect('/my-licence/')

        return redirect('/my-licence/')
