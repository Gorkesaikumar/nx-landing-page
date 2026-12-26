from django.contrib import admin
from django.urls import include, path
from django.views.generic import TemplateView

from apps.orders.views import (
    LandingPageView,
    OrderConfirmationPageView,
    OrderTrackingPageView,
    OrderCreateAPIView,
    OrderVerifyPaymentAPIView,
    OrderTrackAPIView,
)
from apps.orders.admin_views import (
    AdminExportCSVView,
    AdminLoginView,
    AdminLogoutView,
    AdminOrderDashboardView,
    AdminOrderDetailAPIView,
    AdminPrintInvoiceView,
)
from apps.products.admin_views import AdminPackagesDashboardView
from apps.products.views import PricingAPIView
from apps.payments.views import CashfreeWebhookAPIView, SimulatePaymentAPIView
from apps.licensing.admin_views import AdminLicensingDashboardView
from apps.licensing.portal_views import CustomerLicencePortalView
from apps.accounts.portal_views import (
    AdminAccountsDashboardView,
    AdminSubscriptionDetailView,
    CustomerDevicesPortalView,
)
from apps.licensing.views import (
    LicensingActivateAPIView,
    LicensingCheckRenewalAPIView,
    LicensingHealthAPIView,
    LicensingRecoverAPIView,
    LicensingVerifyAPIView,
)
from django.views.generic.base import RedirectView

urlpatterns = [
    # SEO & Search Engine Crawlers
    path('robots.txt', RedirectView.as_view(url='/static/robots.txt', permanent=True)),
    path('sitemap.xml', RedirectView.as_view(url='/static/sitemap.xml', permanent=True)),

    # Core Landing & Customer Pages
    path('', LandingPageView.as_view(), name='landing_page'),
    path('order-confirmation/<str:order_id>/', OrderConfirmationPageView.as_view(), name='order_confirmation'),
    path('order-confirmation/', OrderConfirmationPageView.as_view(), name='order_confirmation_query'),
    path('track-order/', OrderTrackingPageView.as_view(), name='order_tracking'),
    path('my-licence/', CustomerLicencePortalView.as_view(), name='customer_licence_portal'),
    path('my-devices/', CustomerDevicesPortalView.as_view(), name='customer_devices_portal'),

    # Admin Management Portal (staff login protected)
    path('admin-portal/login/', AdminLoginView.as_view(), name='admin_login'),
    path('admin-portal/logout/', AdminLogoutView.as_view(), name='admin_logout'),
    path('admin-portal/export-csv/', AdminExportCSVView.as_view(), name='admin_export_csv'),
    path('admin-portal/orders/<str:order_id>/detail/', AdminOrderDetailAPIView.as_view(), name='admin_order_detail'),
    path('admin-portal/packages/', AdminPackagesDashboardView.as_view(), name='admin_packages_dashboard'),
    path('admin-portal/accounts/', AdminAccountsDashboardView.as_view(), name='admin_accounts_dashboard'),
    path('admin-portal/accounts/<str:subscription_uuid>/', AdminSubscriptionDetailView.as_view(), name='admin_subscription_detail'),
    path('admin-portal/licensing/', AdminLicensingDashboardView.as_view(), name='admin_licensing_dashboard'),
    path('admin-portal/', AdminOrderDashboardView.as_view(), name='admin_dashboard'),
    path('admin-portal/invoice/<str:order_id>/', AdminPrintInvoiceView.as_view(), name='admin_print_invoice'),
    path('django-admin/', admin.site.urls),

    # Legal & Compliance Policies
    path('privacy-policy/', TemplateView.as_view(template_name='policies/privacy_policy.html'), name='privacy_policy'),
    path('terms-and-conditions/', TemplateView.as_view(template_name='policies/terms_and_conditions.html'), name='terms_and_conditions'),
    path('shipping-policy/', TemplateView.as_view(template_name='policies/shipping_policy.html'), name='shipping_policy'),
    path('refund-policy/', TemplateView.as_view(template_name='policies/refund_policy.html'), name='refund_policy'),

    # REST API Endpoints
    path('api/v1/pricing/', PricingAPIView.as_view(), name='api_pricing'),
    path('api/v1/orders/create/', OrderCreateAPIView.as_view(), name='api_order_create'),
    path('api/v1/orders/<str:order_id>/verify/', OrderVerifyPaymentAPIView.as_view(), name='api_order_verify'),
    path('api/v1/orders/track/', OrderTrackAPIView.as_view(), name='api_order_track'),
    path('api/v1/payments/webhook/', CashfreeWebhookAPIView.as_view(), name='api_cashfree_webhook'),
    path('api/v1/payments/simulate/', SimulatePaymentAPIView.as_view(), name='api_simulate_payment'),
    path('api/v1/licensing/', include('apps.licensing.urls')),
    path('api/licensing/', include('apps.licensing.urls')),
    path('api/v1/', include('apps.accounts.urls')),

    # Backward-compatible endpoints matching installed NextoraMiniPOS clients
    path('api/v1/health/', LicensingHealthAPIView.as_view(), name='api_health'),
    path('api/v1/licenses/activate/', LicensingActivateAPIView.as_view(), name='api_licenses_activate'),
    path('api/v1/licenses/validate/', LicensingVerifyAPIView.as_view(), name='api_licenses_validate'),
    path('api/v1/licenses/recover/', LicensingRecoverAPIView.as_view(), name='api_licenses_recover'),
    path('api/v1/licenses/check-renewal/', LicensingCheckRenewalAPIView.as_view(), name='api_licenses_check_renewal'),
]
