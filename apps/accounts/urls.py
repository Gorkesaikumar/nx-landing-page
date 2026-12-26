from django.urls import path

from .analytics_views import (
    AnalyticsBillsListAPIView,
    AnalyticsExpensesAPIView,
    AnalyticsInventoryAPIView,
    AnalyticsOverviewAPIView,
    AnalyticsPaymentsAPIView,
    AnalyticsProfitLossAPIView,
    AnalyticsSalesDailyAPIView,
    AnalyticsSalesMonthlyAPIView,
    AnalyticsSalesWeeklyAPIView,
    DeviceRoleAssignAPIView,
    PosBillWriteAPIView,
    PosExpenseWriteAPIView,
    PosInventoryWriteAPIView,
    PosProductWriteAPIView,
    RestaurantConfigurationAPIView,
    RestaurantProfileAPIView,
    SyncEventsAPIView,
    SyncStatusAPIView,
)
from .views import (
    AuthChangePasswordAPIView,
    AuthForgotPasswordAPIView,
    AuthLoginAPIView,
    AuthLogoutAPIView,
    AuthMeAPIView,
    AuthRefreshAPIView,
    AuthResetPasswordAPIView,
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

    # Device Management & Role Assignment
    path('devices/', DevicesListAPIView.as_view(), name='accounts_devices_list'),
    path('devices/register/', DevicesRegisterAPIView.as_view(), name='accounts_devices_register'),
    path('devices/current/', DevicesCurrentAPIView.as_view(), name='accounts_devices_current'),
    path('devices/heartbeat/', DevicesHeartbeatAPIView.as_view(), name='accounts_devices_heartbeat'),
    path('devices/revoke/', DevicesRevokeAPIView.as_view(), name='accounts_devices_revoke'),
    path('devices/transfer/', DevicesTransferAPIView.as_view(), name='accounts_devices_transfer'),
    path('devices/role/', DeviceRoleAssignAPIView.as_view(), name='accounts_devices_role'),
    path('devices/challenge/', DevicesChallengeAPIView.as_view(), name='accounts_devices_challenge'),
    path('devices/verify-challenge/', DevicesVerifyChallengeAPIView.as_view(), name='accounts_devices_verify_challenge'),

    # Subscription Status
    path('subscription/status/', SubscriptionStatusAPIView.as_view(), name='accounts_subscription_status'),

    # Central Restaurant Profile & Configuration
    path('restaurant/profile/', RestaurantProfileAPIView.as_view(), name='restaurant_profile'),
    path('restaurant/configuration/', RestaurantConfigurationAPIView.as_view(), name='restaurant_configuration'),

    # Billing-Device Event Synchronization
    path('sync/events/', SyncEventsAPIView.as_view(), name='sync_events'),
    path('sync/status/', SyncStatusAPIView.as_view(), name='sync_status'),

    # Backend-Enforced Operational Write Endpoints (IsBillingDevice only)
    path('pos/bills/', PosBillWriteAPIView.as_view(), name='pos_bills_write'),
    path('pos/inventory/', PosInventoryWriteAPIView.as_view(), name='pos_inventory_write'),
    path('pos/expenses/', PosExpenseWriteAPIView.as_view(), name='pos_expenses_write'),
    path('pos/products/', PosProductWriteAPIView.as_view(), name='pos_products_write'),

    # Cloud Analytics Read API (BILLING_DEVICE & ANALYTICS_DEVICE)
    path('analytics/overview/', AnalyticsOverviewAPIView.as_view(), name='analytics_overview'),
    path('analytics/sales/daily/', AnalyticsSalesDailyAPIView.as_view(), name='analytics_sales_daily'),
    path('analytics/sales/weekly/', AnalyticsSalesWeeklyAPIView.as_view(), name='analytics_sales_weekly'),
    path('analytics/sales/monthly/', AnalyticsSalesMonthlyAPIView.as_view(), name='analytics_sales_monthly'),
    path('analytics/payments/', AnalyticsPaymentsAPIView.as_view(), name='analytics_payments'),
    path('analytics/expenses/', AnalyticsExpensesAPIView.as_view(), name='analytics_expenses'),
    path('analytics/profit-loss/', AnalyticsProfitLossAPIView.as_view(), name='analytics_profit_loss'),
    path('analytics/inventory/', AnalyticsInventoryAPIView.as_view(), name='analytics_inventory'),
    path('analytics/bills/', AnalyticsBillsListAPIView.as_view(), name='analytics_bills'),
]
