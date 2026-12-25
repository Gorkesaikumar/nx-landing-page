from django.conf import settings
from .models import ProductPackage

def product_pricing_context(request):
    """
    Provides centralized pricing and package details to all templates.
    Ensures that if pricing or inclusions change in backend, every page updates immediately.
    """
    featured_package = None
    try:
        featured_package = ProductPackage.objects.filter(is_active=True).prefetch_related(
            'inclusions', 'hardware_specs', 'software_specs'
        ).first()
    except Exception:
        pass

    brand = settings.NEXTORA_BRAND

    return {
        'featured_package': featured_package,
        'brand': brand,
        'CASHFREE_ENV': getattr(settings, 'CASHFREE_ENV', 'sandbox'),
        'CASHFREE_APP_ID': getattr(settings, 'CASHFREE_APP_ID', ''),
        'META_PIXEL_ID': getattr(settings, 'META_PIXEL_ID', ''),
    }
