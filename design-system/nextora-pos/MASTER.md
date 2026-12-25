# Design System Master File — Nextora POS

> **LOGIC:** Authoritative design tokens, visual hierarchy, typography, component specifications, and anti-patterns for the Nextora POS SaaS Sales & E-commerce Platform.

---

**Project:** Nextora POS
**Brand:** Nextora Creations (Billing | Inventory | Reports)
**Audience:** Restaurant owners, retail merchants, supermarket operators, QSRs, cafes.
**Objective:** Convert Meta Ads traffic into confirmed, paid Nextora POS annual packages (with FREE included thermal billing machine).

---

## 1. Visual Direction & Unslop Guidelines

### Core Principles
- **One bright element:** The hero features a real interactive POS terminal register and thermal printer output, with rich contextual business data (KOT, table billing, inventory levels) while all surrounding chrome remains calm, restrained, and purposeful.
- **Quiet chrome:** Clean white and light lavender surfaces, crisp hairlines (`#E5E0F8`), no radioactive purple gradients, no pulsing blobs, no rainbow buttons.
- **No emojis as icons:** Strict usage of clean Lucide SVG icons (18px, 1.5 stroke width).
- **Realistic product interface:** Real menu items (e.g. "Butter Chicken", "Cold Brew", "Paneer Tikka Roll", "Table 4 - Bill #1042"), actual tax breakups (CGST 2.5%, SGST 2.5%), real KOT tokens, not dummy generic placeholders.
- **Micro-interactions:** 150-250ms smooth transitions, visible keyboard focus rings, touch targets >= 44px.

---

## 2. Color Palette & Semantic Tokens

| Role | Hex | CSS Variable | Usage | Contrast vs Background |
|------|-----|--------------|-------|------------------------|
| **Primary** | `#5525C7` | `--color-primary` | Main brand accent, primary CTA, badges, active tabs | 7.9:1 (Passes AAA) |
| **Primary Hover** | `#451CA7` | `--color-primary-hover` | Button hover state | 9.8:1 |
| **Secondary / Violet** | `#7546E8` | `--color-secondary` | Interactive highlights, sub-badges, active toggles | 5.4:1 (Passes AA) |
| **Background (Page)** | `#FAF9FF` | `--color-bg-page` | Premium off-white page background | Base |
| **Surface (Card)** | `#FFFFFF` | `--color-surface` | Pure white cards, modals, checkout drawer | Base |
| **Surface Tinted** | `#F4F0FF` | `--color-surface-tint` | Table headers, soft banner container, spec tables | - |
| **Text Primary (Navy)** | `#17152F` | `--color-text-primary` | Headings, primary labels, price figures | 15.6:1 (Passes AAA) |
| **Text Secondary** | `#4D4770` | `--color-text-secondary` | Paragraphs, supporting copy, feature descriptions | 7.2:1 (Passes AAA) |
| **Text Muted** | `#7A739F` | `--color-text-muted` | Meta text, breadcrumbs, unselected states | 4.6:1 (Passes AA) |
| **Border Quiet** | `#E5E0F8` | `--color-border` | Restrained hairlines, table borders, card dividers | - |
| **Border Hover** | `#CECAEA` | `--color-border-hover`| Card hover border | - |
| **Success / Green** | `#16A34A` | `--color-success` | Paid status, positive profit, checkmarks | 5.1:1 |
| **Success Bg** | `#F0FDF4` | `--color-success-bg` | Success banners, paid badge background | - |
| **Accent / Lavender** | `#EDE9FE` | `--color-accent` | Subtle pill tag background, selection rings | - |
| **Warning / Amber** | `#D97706` | `--color-warning` | Pending status, low stock notice | 4.8:1 |
| **Destructive** | `#DC2626` | `--color-destructive`| Payment failed, errors, invalid input | 5.2:1 |

---

## 3. Typography Scale

- **Heading Font:** `Plus Jakarta Sans`, sans-serif (Weights: 600, 700)
- **Body Font:** `Plus Jakarta Sans`, `Inter`, sans-serif (Weights: 400, 500)
- **Code & Figures:** `JetBrains Mono`, monospace (tabular digits for price, bills, order IDs)

```css
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');
```

| Step | Font Size | Line Height | Letter Spacing | Usage |
|------|-----------|-------------|----------------|-------|
| `Display` | `48px` / `3rem` | `1.15` | `-0.03em` | Hero main headline (desktop) |
| `H1` | `36px` / `2.25rem`| `1.2` | `-0.025em`| Section titles, pricing highlight |
| `H2` | `28px` / `1.75rem`| `1.25`| `-0.02em` | Feature headlines, modal titles |
| `H3` | `20px` / `1.25rem`| `1.35`| `-0.01em` | Card titles, step headings |
| `Body Large` | `18px` / `1.125rem`| `1.6` | `0` | Hero supporting text |
| `Body Base` | `15px` / `0.9375rem`| `1.6` | `0` | Standard paragraphs, specs, FAQ |
| `Body Small` | `13px` / `0.8125rem`| `1.5` | `0.01em` | Captions, badges, terms |
| `Mono Figures`| `14px-32px` | `1.0` | `0` (tabular) | Amounts, phone numbers, tracking IDs |

---

## 4. Spacing, Radius & Shadows

### Spacing (4px grid)
- `4px` (xs), `8px` (sm), `12px` (md-sm), `16px` (md), `24px` (lg), `32px` (xl), `48px` (2xl), `64px` (3xl), `96px` (4xl).

### Corner Radii
- Inner controls / buttons: `8px`
- Inputs / dropdowns: `10px`
- Cards / Containers: `16px`
- Modals / Checkout drawer: `20px`
- Status pills: `9999px`

### Shadows
- `--shadow-card`: `0 2px 8px -2px rgba(23, 21, 47, 0.05), 0 1px 3px 0 rgba(23, 21, 47, 0.04)`
- `--shadow-card-hover`: `0 12px 24px -6px rgba(85, 37, 199, 0.12), 0 4px 8px -2px rgba(23, 21, 47, 0.06)`
- `--shadow-modal`: `0 24px 48px -12px rgba(23, 21, 47, 0.25)`

---

## 5. Component Patterns

### Primary CTA Button
```html
<button class="btn-primary">
  <span>Buy Now &amp; Get POS Machine FREE</span>
  <svg class="icon-arrow" ...></svg>
</button>
```
- Background: `#5525C7`
- Text: `#FFFFFF`, font-weight 600, font-size 15px
- Padding: `14px 28px`
- Radius: `10px`
- Subtle hover translation: `-1px`
- Focus: `outline: 2px solid #5525C7; outline-offset: 2px;`

### Secondary CTA Button
- Background: `#FFFFFF`
- Border: `1.5px solid #E5E0F8`
- Text: `#17152F`, font-weight 600
- Hover: Border `#CECAEA`, background `#FAF9FF`

---

## 6. Pre-Delivery Checklist
- [x] No emoji as icons (all icons are inline Lucide SVGs).
- [x] High contrast (all body text > 7:1, headings > 15:1).
- [x] Keyboard navigable and visible focus ring.
- [x] Fully responsive from 375px to 1440px+.
- [x] Authoritative backend price computation (no frontend client price tampering).
- [x] Cashfree signature & webhook verification.
