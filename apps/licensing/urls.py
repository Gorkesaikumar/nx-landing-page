from django.urls import path

from .views import (
    LicensingActivateAPIView,
    LicensingAdminCertificateDownloadAPIView,
    LicensingAdminEventsAPIView,
    LicensingAdminIssueAPIView,
    LicensingAdminListAPIView,
    LicensingAdminRevokeAPIView,
    LicensingAdminSummaryAPIView,
    LicensingAdminValidateInstallationAPIView,
    LicensingCheckRenewalAPIView,
    LicensingDeactivateDeviceAPIView,
    LicensingDeviceRegisterAPIView,
    LicensingHealthAPIView,
    LicensingPublicKeyAPIView,
    LicensingRecoverAPIView,
    LicensingRenewAPIView,
    LicensingSendOtpAPIView,
    LicensingStatusAPIView,
    LicensingVerifyAPIView,
)

urlpatterns = [
    path('health/', LicensingHealthAPIView.as_view(), name='licensing_health'),
    path('public-key/', LicensingPublicKeyAPIView.as_view(), name='licensing_public_key'),
    path('otp/send/', LicensingSendOtpAPIView.as_view(), name='licensing_otp_send'),
    path('activate/', LicensingActivateAPIView.as_view(), name='licensing_activate'),
    path('verify/', LicensingVerifyAPIView.as_view(), name='licensing_verify'),
    path('recover/', LicensingRecoverAPIView.as_view(), name='licensing_recover'),
    path('renew/', LicensingRenewAPIView.as_view(), name='licensing_renew'),
    path('check-renewal/', LicensingCheckRenewalAPIView.as_view(), name='licensing_check_renewal'),
    path('deactivate-device/', LicensingDeactivateDeviceAPIView.as_view(), name='licensing_deactivate_device'),
    path('device/deactivate/', LicensingDeactivateDeviceAPIView.as_view(), name='licensing_device_deactivate'),
    path('status/', LicensingStatusAPIView.as_view(), name='licensing_status'),
    path('device/register/', LicensingDeviceRegisterAPIView.as_view(), name='licensing_device_register'),

    # Admin / Desktop Manager Sync API (Bearer token protected)
    path('admin/summary/', LicensingAdminSummaryAPIView.as_view(), name='licensing_admin_summary'),
    path('admin/licenses/', LicensingAdminListAPIView.as_view(), name='licensing_admin_licenses'),
    path('admin/licenses/issue/', LicensingAdminIssueAPIView.as_view(), name='licensing_admin_issue'),
    path('admin/installation/validate/', LicensingAdminValidateInstallationAPIView.as_view(), name='licensing_admin_validate_installation'),
    path('admin/licenses/<str:license_id>/certificate/', LicensingAdminCertificateDownloadAPIView.as_view(), name='licensing_admin_certificate'),
    path('admin/licenses/<str:license_id>/revoke/', LicensingAdminRevokeAPIView.as_view(), name='licensing_admin_revoke'),
    path('admin/licenses/<str:license_id>/events/', LicensingAdminEventsAPIView.as_view(), name='licensing_admin_events'),
]
