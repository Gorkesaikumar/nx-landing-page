from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.products.models import Product, ProductPackage


@override_settings(DEBUG=True, CASHFREE_ENV='sandbox', CASHFREE_APP_ID='', CASHFREE_SECRET_KEY='')
class AdminPackagesDashboardTests(TestCase):
    def setUp(self):
        self.client = Client()
        User = get_user_model()
        self.staff_user = User.objects.create_superuser('adminuser', 'admin@nextora.in', 'StrongTestPass!123')
        self.product = Product.objects.create(
            name='Nextora POS',
            slug='nextora-pos',
            is_active=True,
        )
        self.package = ProductPackage.objects.create(
            product=self.product,
            name='Complete Nextora POS Package',
            slug='annual-package',
            original_price=Decimal('8000.00'),
            promotional_price=Decimal('5499.00'),
            included_machine_title='58mm Thermal Printer',
            is_active=True,
        )

    def _valid_order_payload(self):
        return {
            'full_name': 'Ramesh Gupta',
            'mobile_number': '9876543210',
            'email': 'ramesh@guptacafe.in',
            'house_flat_no': 'Shop 14',
            'street_area': 'MG Road',
            'city': 'Bengaluru',
            'district': 'Bengaluru Urban',
            'state': 'Karnataka',
            'pincode': '560001',
        }

    def test_packages_dashboard_requires_staff_login(self):
        resp = self.client.get('/admin-portal/packages/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/admin-portal/login/', resp['Location'])

    def test_toggle_package_inactive_and_active(self):
        self.client.force_login(self.staff_user)

        page = self.client.get('/admin-portal/packages/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Complete Nextora POS Package')
        self.assertContains(page, 'Active')
        self.assertContains(page, 'Inactive')

        # Set package inactive
        resp = self.client.post('/admin-portal/packages/', {
            'action': 'set_package_state',
            'package_id': self.package.id,
            'is_active': 'false',
        })
        self.assertEqual(resp.status_code, 302)
        self.package.refresh_from_db()
        self.assertFalse(self.package.is_active)

        # Pricing API and checkout must reject purchase
        self.assertEqual(self.client.get(reverse('api_pricing')).status_code, 404)
        order_resp = self.client.post(
            reverse('api_order_create'),
            self._valid_order_payload(),
            content_type='application/json',
        )
        self.assertEqual(order_resp.status_code, 400)
        self.assertIn('No active Nextora POS package', order_resp.json()['error'])

        # Order dashboard alerts admin that checkout is inactive
        dash = self.client.get('/admin-portal/')
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, 'Checkout is inactive:')

        # Set package back to active
        resp = self.client.post('/admin-portal/packages/', {
            'action': 'set_package_state',
            'package_id': self.package.id,
            'is_active': 'true',
        })
        self.assertEqual(resp.status_code, 302)
        self.package.refresh_from_db()
        self.assertTrue(self.package.is_active)

        # Pricing API and checkout work again
        self.assertEqual(self.client.get(reverse('api_pricing')).status_code, 200)
        order_ok = self.client.post(
            reverse('api_order_create'),
            self._valid_order_payload(),
            content_type='application/json',
        )
        self.assertEqual(order_ok.status_code, 201)

    def test_toggle_product_inactive_blocks_pricing_and_checkout(self):
        self.client.force_login(self.staff_user)

        self.client.post('/admin-portal/packages/', {
            'action': 'set_product_state',
            'product_id': self.product.id,
            'is_active': 'false',
        })
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_active)

        self.assertEqual(self.client.get(reverse('api_pricing')).status_code, 404)
        order_resp = self.client.post(
            reverse('api_order_create'),
            self._valid_order_payload(),
            content_type='application/json',
        )
        self.assertEqual(order_resp.status_code, 400)

        # Filter tabs work cleanly
        filtered = self.client.get('/admin-portal/packages/?status=ACTIVE')
        self.assertEqual(filtered.status_code, 200)
        self.assertContains(filtered, 'Checkout is currently unavailable')

        # One-click activate restores both product and package
        self.client.post('/admin-portal/packages/', {'action': 'activate_all'})
        self.product.refresh_from_db()
        self.package.refresh_from_db()
        self.assertTrue(self.product.is_active)
        self.assertTrue(self.package.is_active)
        self.assertEqual(self.client.get(reverse('api_pricing')).status_code, 200)

    def test_activate_all_creates_default_package_when_empty(self):
        ProductPackage.objects.all().delete()
        Product.objects.all().delete()
        self.client.force_login(self.staff_user)

        resp = self.client.post('/admin-portal/packages/', {'action': 'activate_all'})
        self.assertEqual(resp.status_code, 302)

        pkg = ProductPackage.objects.select_related('product').first()
        self.assertIsNotNone(pkg)
        self.assertTrue(pkg.is_active)
        self.assertTrue(pkg.product.is_active)
        self.assertEqual(pkg.promotional_price, Decimal('5499.00'))
        self.assertEqual(pkg.original_price, Decimal('8000.00'))
