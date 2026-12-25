from django.core.management.base import BaseCommand
from apps.products.models import Product, ProductPackage, PackageInclusion, HardwareSpec, SoftwareSpec

class Command(BaseCommand):
    help = "Seeds initial Nextora POS product, package, inclusions, and hardware/software specifications."

    def handle(self, *args, **options):
        self.stdout.write("Seeding Nextora POS package data...")

        product, _ = Product.objects.get_or_create(
            slug="nextora-pos",
            defaults={
                "name": "Nextora POS",
                "tagline": "Billing | Inventory | Reports",
                "description": "Complete billing and business management solution for restaurants, cafes, and retail stores.",
                "is_active": True,
            }
        )

        package, created = ProductPackage.objects.get_or_create(
            product=product,
            slug="annual-package",
            defaults={
                "name": "Nextora POS Annual Package",
                "original_price": 5999.00,
                "promotional_price": 3999.00,
                "currency": "INR",
                "billing_cycle": "1 Year",
                "included_machine_title": "58mm High-Speed Thermal POS Billing Machine",
                "included_machine_worth": 3000.00,
                "is_machine_free": True,
                "delivery_fee": 0.00,
                "gst_percentage": 18.00,
                "is_featured": True,
                "is_active": True,
            }
        )

        # Clear and recreate inclusions
        package.inclusions.all().delete()
        inclusions = [
            ("Nextora POS 1-Year Commercial Software License", "Full access to billing, inventory, and analytics software", True, 1),
            ("58mm High-Speed POS Thermal Printer (Worth ₹3,000) FREE", "Brand new direct thermal printer delivered to your doorstep", True, 2),
            ("KOT & Kitchen Display Management", "Send real-time orders directly from table to kitchen counter", True, 3),
            ("Smart Inventory & Low-Stock Alerts", "Track raw materials and finished stock with automated warnings", False, 4),
            ("Expense & Profit Calculator", "Calculate gross and net business profit with clear daily margins", False, 5),
            ("Multi-Device Connectivity", "Connect Windows PC, tablets, and Android smartphones seamlessly", True, 6),
            ("Live Owner Performance Dashboard", "Real-time sales, tax summary, and staff productivity reports", False, 7),
            ("Complete Offline Billing Support", "Bill non-stop even during internet outages; auto-syncs when reconnected", True, 8),
            ("7-Day Priority Setup & Live Agent Onboarding", "Guided menu import, printer driver setup, and staff training", True, 9),
            ("Free Express Courier Delivery Pan-India", "Secure dispatch with live SMS and WhatsApp tracking", True, 10),
        ]
        for title, desc, highlight, order in inclusions:
            PackageInclusion.objects.create(package=package, title=title, description=desc, is_highlight=highlight, order=order)

        # Clear and recreate Hardware Specs
        package.hardware_specs.all().delete()
        hw_specs = [
            ("Device Type", "Desktop Countertop Thermal POS Receipt Printer", 1),
            ("Printing Method", "Direct Thermal (Zero Ink / Zero Ribbon required)", 2),
            ("Print Speed", "90 mm/second Ultra-Fast Printing", 3),
            ("Paper Width", "58mm (2-inch standard thermal paper roll)", 4),
            ("Connectivity", "High-Speed USB 2.0 + Bluetooth Wireless Direct", 5),
            ("Power Input", "AC 100V - 240V / Output DC 12V 2.6A (Adapter included)", 6),
            ("OS Compatibility", "Windows 10, Windows 11, Android 7.0+, Linux", 7),
            ("Package Contents", "1x 58mm Thermal Printer, Power Adapter, USB Cable, Sample Paper Roll, User Manual", 8),
            ("Warranty", "1-Year Official Hardware Warranty with Replacement Support", 9),
        ]
        for label, val, order in hw_specs:
            HardwareSpec.objects.create(package=package, label=label, value=val, order=order)

        # Clear and recreate Software Specs
        package.software_specs.all().delete()
        sw_specs = [
            ("Supported Devices", "Windows Desktop/Laptop, Android Tablets, Android Smartphones, Touch POS Terminals", 1),
            ("Offline Capability", "100% Offline Billing Mode with automatic background cloud sync", 2),
            ("Billing Speed", "Under 1.5 seconds per bill with barcode scan, touch screen & hotkey shortcuts", 3),
            ("KOT Channels", "Multi-station routing (Kitchen, Bar, Pantry, Packing station) with order tokens", 4),
            ("Tax Compliance", "Automated CGST (2.5%), SGST (2.5%), IGST, Custom Cess & Service Tax calculation", 5),
            ("Inventory Tracking", "Item-level and ingredient-level batch stock deduction with minimum stock alerts", 6),
            ("Reporting & Exports", "GSTR-1, GSTR-3B tax reports, daily sales summary, Excel & PDF export", 7),
            ("License Duration", "365 Days validity from activation date with free software updates included", 8),
        ]
        for label, val, order in sw_specs:
            SoftwareSpec.objects.create(package=package, label=label, value=val, order=order)

        self.stdout.write(self.style.SUCCESS("Nextora POS package data seeded successfully!"))
