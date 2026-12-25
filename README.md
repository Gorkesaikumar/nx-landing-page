# Nextora POS — Premium Sales Landing Page & E-Commerce Platform

A production-ready sales landing page and automated e-commerce checkout platform for **Nextora POS**, engineered to convert paid traffic from Meta Ads into confirmed, paid annual package orders with direct courier dispatch of physical POS billing machines.

---

## 1. Visual Direction & Unslop Craft
- **Brand Palette:** Deep Purple (`#5525C7`), Violet (`#7546E8`), Premium Off-white (`#FAF9FF`), Deep Navy (`#17152F`), Green (`#16A34A`), Soft Lavender (`#EDE9FE`).
- **Unslop Standard:** Restrained chrome, no radioactive AI gradients or pulsing glows, zero emojis as UI icons (pure Lucide SVGs), 4px rhythm grid, high contrast accessible typography (`Plus Jakarta Sans` & `JetBrains Mono`).
- **The One Bright Element:** Realistic, interactive countertop POS register simulator & 58mm thermal billing printer with real restaurant orders (Butter Chicken, Paneer Tikka, KOT tokens, Table 4, GST calculation).

---

## 2. Complete E-Commerce Purchase Flow
1. **Visitor Entry:** Customer clicks Meta Ad with `fbclid` and UTM parameters (`utm_source`, `utm_campaign`, etc.).
2. **Interactive Exploration:** Customer browses features, toggles hardware/software technical specs, and tests the live billing simulator.
3. **Buy Now Click:** Seamless multi-step checkout modal opens without leaving the page.
4. **Customer & Delivery Validation:** Collects full name, 10-digit Indian mobile number, email, and detailed delivery address with 6-digit Indian PIN code validation.
5. **Authoritative Backend Pricing:** Server computes base amount (₹3,388.98) + 18% GST (₹610.02) = ₹3,999.00 with ₹0 delivery fee. Frontend client cannot tamper with price.
6. **Cashfree Payment Gateway:** Official Cashfree PG SDK creates payment session. Supports UPI (Google Pay, PhonePe, Paytm, BHIM), Cards, and NetBanking.
7. **Server-Side Verification & Webhooks:** Server verifies payment status against Cashfree API `/pg/orders/{order_id}` and validates HMAC-SHA256 webhook signatures.
8. **Meta Conversions API (CAPI) & Pixel:** Fires deduplicated `Purchase` event directly to Meta Graph API upon verified payment.
9. **Order Confirmation & Tracking:** Customer receives instant order confirmation with unique Order ID (`NX-YYYYMMDD-XXXX`), delivery summary, and printable receipt.
10. **Admin Fulfillment & Dispatch:** Warehouse admin accesses `/admin-portal/`, updates courier partner (Delhivery, Blue Dart, DTDC, India Post) and AWB tracking ID, moving the order from `PAID` to `SHIPPED`.
11. **Customer Self-Serve Tracking:** Customer tracks live delivery status at `/track-order/` anytime.

---

## 3. Architecture & Project Structure

```
d:\nx-landing-page/
├── apps/
│   ├── products/         # Product, ProductPackage, PackageInclusions, Specs, Pricing API
│   ├── orders/           # Customer, Order, OrderStatusHistory, Checkout & Tracking Views
│   ├── payments/         # Payment, WebhookEvent, CashfreeService (API v3 & Simulator)
│   ├── shipping/         # Shipment, Courier tracking, AWB generation
│   └── analytics/        # Meta Pixel client helper & Meta CAPI server-side dispatcher
├── nextora_pos/          # Django 5.2 project settings, URLs, WSGI, WhiteNoise
├── static/
│   ├── css/design-system.css # Clean Nextora design tokens, reset, typography & layout
│   ├── js/checkout.js        # Checkout modal, validation, Cashfree integration, Meta Pixel
│   ├── js/demo-simulator.js  # Interactive POS billing & KOT print simulator
│   ├── images/               # Logo marks, brand assets
│   ├── robots.txt            # Search engine crawler directives
│   └── sitemap.xml           # XML sitemap for SEO
├── templates/
│   ├── base.html             # Base layout, SEO tags, Schema.org JSON-LD, fonts
│   ├── landing.html          # All 11 landing page sections
│   ├── checkout_modal.html   # 3-step checkout drawer & Cashfree simulator modal
│   ├── order_confirmation.html # Order receipt & confirmation page
│   ├── order_tracking.html   # Customer self-serve live order tracker
│   ├── admin/                # Admin order management portal & print invoice
│   └── policies/             # Privacy, Terms, Shipping, Refund policies
└── manage.py
```

---

## 4. Quick Start & Local Execution

### Prerequisites
- Python 3.10+ (Running on Python 3.14)
- Pip

### 1. Database Migrations & Initial Seed
```bash
python manage.py makemigrations
python manage.py migrate
python manage.py seed_package
```

### 2. Run Automated Test Suite
```bash
python manage.py test apps.orders
```

### 3. Start Development Server
```bash
python manage.py runserver 8000
```
Visit:
- **Landing Page:** [http://127.0.0.1:8000/](http://127.0.0.1:8000/)
- **Order Tracking:** [http://127.0.0.1:8000/track-order/](http://127.0.0.1:8000/track-order/)
- **Admin Fulfillment Portal:** [http://127.0.0.1:8000/admin-portal/](http://127.0.0.1:8000/admin-portal/)
- **Pricing API:** [http://127.0.0.1:8000/api/v1/pricing/](http://127.0.0.1:8000/api/v1/pricing/)

---

## 5. Cashfree Payment Gateway Configuration

When ready to switch from sandbox/simulation to live Cashfree payments:
1. Log in to [Cashfree Merchant Dashboard](https://merchant.cashfree.com/).
2. Navigate to **Payment Gateway** -> **API Keys**.
3. Copy your `App ID` and `Secret Key`.
4. Add to `.env` or server environment variables:
   ```env
   CASHFREE_APP_ID=your_cashfree_app_id
   CASHFREE_SECRET_KEY=your_cashfree_secret_key
   CASHFREE_ENV=production
   ```
5. Set Webhook URL in Cashfree Dashboard:
   `https://yourdomain.com/api/v1/payments/webhook/`

---

## 6. Meta Ads Pixel & Conversions API (CAPI) Configuration

1. In **Meta Events Manager**, copy your `Pixel ID`.
2. Under **Settings** -> **Conversions API**, click **Generate Access Token**.
3. Add to environment variables:
   ```env
   META_PIXEL_ID=your_pixel_id
   META_ACCESS_TOKEN=your_capi_access_token
   ```
The platform automatically sends deduplicated `PageView`, `InitiateCheckout`, `AddPaymentInfo`, and `Purchase` events.

---

## 7. Official Customer Support Contact
- **Company:** Nextora Creations
- **Product:** Nextora POS
- **Phone:** +91 76749 81970
- **WhatsApp:** +91 76749 81970
- **Email:** support@nextoracreations.co.in
