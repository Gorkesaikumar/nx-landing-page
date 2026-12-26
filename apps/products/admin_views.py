from decimal import Decimal

from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from apps.orders.admin_views import _staff_required_redirect
from apps.products.models import Product, ProductPackage


class AdminPackagesDashboardView(View):
    template_name = 'admin/packages_dashboard.html'

    def get(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        status_filter = (request.GET.get('status') or 'ALL').upper()
        search_query = (request.GET.get('q') or '').strip()

        products_qs = Product.objects.annotate(
            package_count=Count('packages'),
            active_package_count=Count('packages', filter=Q(packages__is_active=True)),
        ).order_by('id')

        packages_qs = ProductPackage.objects.select_related('product').order_by('order', '-is_featured', 'id')

        if status_filter == 'ACTIVE':
            packages_qs = packages_qs.filter(is_active=True)
        elif status_filter == 'INACTIVE':
            packages_qs = packages_qs.filter(is_active=False)

        if search_query:
            packages_qs = packages_qs.filter(
                Q(name__icontains=search_query)
                | Q(slug__icontains=search_query)
                | Q(product__name__icontains=search_query)
            )

        total_products = Product.objects.count()
        active_products = Product.objects.filter(is_active=True).count()
        total_packages = ProductPackage.objects.count()
        active_packages = ProductPackage.objects.filter(is_active=True).count()
        purchasable_packages_qs = ProductPackage.objects.select_related('product').filter(
            is_active=True,
            product__is_active=True,
        )
        purchasable_count = purchasable_packages_qs.count()
        featured_live_package = purchasable_packages_qs.first()

        context = {
            'products': list(products_qs),
            'packages': list(packages_qs),
            'status_filter': status_filter,
            'search_query': search_query,
            'total_products': total_products,
            'active_products': active_products,
            'total_packages': total_packages,
            'active_packages': active_packages,
            'inactive_packages': total_packages - active_packages,
            'purchasable_count': purchasable_count,
            'checkout_available': purchasable_count > 0,
            'featured_live_package': featured_live_package,
            'admin_user_label': request.user.get_full_name() or request.user.username,
        }
        return render(request, self.template_name, context)

    def post(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        action = (request.POST.get('action') or '').strip()
        status_param = (request.POST.get('status_filter') or 'ALL').upper()

        if action == 'toggle_package':
            package = get_object_or_404(ProductPackage.objects.select_related('product'), pk=request.POST.get('package_id'))
            package.is_active = not package.is_active
            package.save(update_fields=['is_active'])
            state_label = 'Active' if package.is_active else 'Inactive'
            if package.is_active and not package.product.is_active:
                messages.warning(
                    request,
                    f"Set package \"{package.name}\" to Active, but parent product \"{package.product.name}\" is still Inactive so checkout remains paused.",
                )
            else:
                messages.success(request, f"Set package \"{package.name}\" to {state_label}.")

        elif action == 'toggle_product':
            product = get_object_or_404(Product, pk=request.POST.get('product_id'))
            product.is_active = not product.is_active
            product.save(update_fields=['is_active', 'updated_at'])
            state_label = 'Active' if product.is_active else 'Inactive'
            messages.success(request, f"Set product \"{product.name}\" to {state_label}.")

        elif action == 'set_package_state':
            package = get_object_or_404(ProductPackage.objects.select_related('product'), pk=request.POST.get('package_id'))
            target_active = request.POST.get('is_active') == 'true'
            package.is_active = target_active
            package.save(update_fields=['is_active'])
            state_label = 'Active' if target_active else 'Inactive'
            if target_active and not package.product.is_active:
                messages.warning(
                    request,
                    f"Set package \"{package.name}\" to Active, but parent product \"{package.product.name}\" is still Inactive so checkout remains paused.",
                )
            else:
                messages.success(request, f"Set package \"{package.name}\" to {state_label}.")

        elif action == 'set_product_state':
            product = get_object_or_404(Product, pk=request.POST.get('product_id'))
            target_active = request.POST.get('is_active') == 'true'
            product.is_active = target_active
            product.save(update_fields=['is_active', 'updated_at'])
            state_label = 'Active' if target_active else 'Inactive'
            messages.success(request, f"Set product \"{product.name}\" to {state_label}.")

        elif action == 'activate_all':
            product, _ = Product.objects.get_or_create(
                slug='nextora-pos',
                defaults={
                    'name': 'Nextora POS',
                    'tagline': 'Billing | Inventory | Reports',
                    'description': 'Complete billing and business management solution for restaurants, cafes, and retail stores.',
                    'is_active': True,
                },
            )
            if not product.is_active:
                product.is_active = True
                product.save(update_fields=['is_active', 'updated_at'])
            package = ProductPackage.objects.filter(product=product).first()
            if package:
                if not package.is_active:
                    package.is_active = True
                    package.save(update_fields=['is_active'])
                messages.success(request, f"Activated \"{product.name}\" and package \"{package.name}\". Checkout is now live.")
            else:
                package = ProductPackage.objects.create(
                    product=product,
                    name='Complete Nextora POS Package',
                    slug='annual-package',
                    original_price=Decimal('8000.00'),
                    promotional_price=Decimal('5499.00'),
                    currency='INR',
                    billing_cycle='1 Year',
                    included_machine_title='58mm Thermal Printer + 2 Thermal Paper Rolls',
                    included_machine_worth=Decimal('3000.00'),
                    is_machine_free=True,
                    delivery_fee=Decimal('0.00'),
                    gst_percentage=Decimal('18.00'),
                    is_featured=True,
                    is_active=True,
                )
                messages.success(request, f"Created and activated default package \"{package.name}\" (₹5,499). Checkout is now live.")

        return redirect(f"/admin-portal/packages/?status={status_param}")
