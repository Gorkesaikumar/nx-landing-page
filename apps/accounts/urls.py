from django.urls import path

from .views import (
    AuthChangePasswordAPIView,
    AuthForgotPasswordAPIView,
    AuthLoginAPIView,
    AuthLogoutAPIView,
    AuthMeAPIView,
    AuthResetPasswordAPIView,
    AuthRefreshAPIView,
    DevicesChallengeAPIView,
    DevicesCurrentAPIView,
    DevicesHeartbeatAPIView,
    DevicesListAPIView,
    DevicesRegisterAPIView,
    DevicesRevokeAPIView,
    DevicesTransferAPIView,
    DevicesVerifyChallengeAPIView,
    SubscriptionStatusAPIView,
)

urlpatterns = [
    # Authentication
    path('auth/login/', AuthLoginAPIView.as_view(), name='accounts_login'),
    path('auth/refresh/', AuthRefreshAPIView.as_view(), name='accounts_refresh'),
    path('auth/logout/', AuthLogoutAPIView.as_view(), name='accounts_logout'),
    path('auth/me/', AuthMeAPIView.as_view(), name='accounts_me'),
    path('auth/change-password/', AuthChangePasswordAPIView.as_view(), name='accounts_change_password'),
    path('auth/forgot-password/', AuthForgotPasswordAPIView.as_view(), name='accounts_forgot_password'),
    path('auth/reset-password/', AuthResetPasswordAPIView.as_view(), name='accounts_reset_password'),

    # Device Management
    path('devices/', DevicesListAPIView.as_view(), name='accounts_devices_list'),
    path('devices/register/', DevicesRegisterAPIView.as_view(), name='accounts_devices_register'),
    path('devices/current/', DevicesCurrentAPIView.as_view(), name='accounts_devices_current'),
    path('devices/heartbeat/', DevicesHeartbeatAPIView.as_view(), name='accounts_devices_heartbeat'),
    path('devices/revoke/', DevicesRevokeAPIView.as_view(), name='accounts_devices_revoke'),
    path('devices/transfer/', DevicesTransferAPIView.as_view(), name='accounts_devices_transfer'),
    path('devices/challenge/', DevicesChallengeAPIView.as_view(), name='accounts_devices_challenge'),
    path('devices/verify-challenge/', DevicesVerifyChallengeAPIView.as_view(), name='accounts_devices_verify_challenge'),

    # Subscription Status
    path('subscription/status/', SubscriptionStatusAPIView.as_view(), name='accounts_subscription_status'),
]
