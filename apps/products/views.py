from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from .models import ProductPackage
from .serializers import ProductPackageSerializer

class PricingAPIView(APIView):
    """
    Public API returning authoritative pricing, taxes, and inclusions.
    Frontend uses this to ensure it never computes or tampers with payment amounts.
    """
    def get(self, request):
        package = ProductPackage.objects.filter(
            is_active=True,
            product__is_active=True,
        ).prefetch_related(
            'inclusions', 'hardware_specs', 'software_specs'
        ).first()

        if not package:
            return Response({"error": "No active package found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = ProductPackageSerializer(package)
        return Response(serializer.data)
