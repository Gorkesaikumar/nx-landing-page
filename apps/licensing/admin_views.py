"""
Deprecated legacy Central Licences Admin Portal view.

Historical database records (`License`, `DeviceActivation`, `LicenseCertificate`,
`LicenseEvent`, `LicenseRecoveryHistory`) and the Central Authority signing key
are intentionally preserved for migration and audit reference.

New customer access management lives exclusively under:
  Accounts -> Subscriptions & devices (`/admin-portal/accounts/`).
"""
from django.contrib import messages
from django.http import HttpResponseGone
from django.shortcuts import redirect
from django.views import View

from apps.orders.admin_views import _staff_required_redirect


class AdminLicensingDashboardView(View):
    """Redirects legacy `/admin-portal/licensing/` URL to `/admin-portal/accounts/`."""

    def get(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        messages.info(
            request,
            'Central Licences has been retired from the Admin Portal. '
            'Manage customer accounts, subscriptions, and registered devices here.',
        )
        return redirect('/admin-portal/accounts/')

    def post(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        return HttpResponseGone(
            'Legacy certificate-based licensing actions are deprecated. '
            'Use /admin-portal/accounts/ to manage subscriptions and devices.'
        )
