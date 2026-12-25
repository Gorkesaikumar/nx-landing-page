/**
 * Nextora POS — Interactive Restaurant POS Billing Simulator & 58mm Receipt Preview
 * Local frontend demo with search, order-type switching, dynamic tax math,
 * simulated KOT dispatch, 58mm thermal print, jsPDF export, and GSAP motion.
 */

(function () {
  'use strict';

  const menuItems = [
    { id: 1, name: 'Paneer Butter Masala', category: 'mains', categoryLabel: 'Main Course', price: 280, art: 'paneer' },
    { id: 2, name: 'Dal Makhani (Special)', category: 'mains', categoryLabel: 'Main Course', price: 220, art: 'dal' },
    { id: 6, name: 'Hyderabadi Dum Biryani', category: 'mains', categoryLabel: 'Main Course', price: 320, art: 'biryani' },
    { id: 3, name: 'Butter Tandoori Roti', category: 'breads', categoryLabel: 'Breads', price: 35, art: 'roti' },
    { id: 4, name: 'Garlic Naan', category: 'breads', categoryLabel: 'Breads', price: 60, art: 'naan' },
    { id: 5, name: 'Cold Brew Coffee', category: 'beverages', categoryLabel: 'Beverages', price: 140, art: 'coffee' },
    { id: 7, name: 'Fresh Lime Soda', category: 'beverages', categoryLabel: 'Beverages', price: 90, art: 'soda' },
    { id: 8, name: 'Gulab Jamun (2 Pcs)', category: 'desserts', categoryLabel: 'Desserts', price: 110, art: 'gulab' },
  ];

  const DEFAULT_CART = [
    { id: 1, name: 'Paneer Butter Masala', price: 280, qty: 1 },
    { id: 3, name: 'Butter Tandoori Roti', price: 35, qty: 3 },
  ];

  let cart = DEFAULT_CART.map((item) => ({ ...item }));
  let currentCategory = 'all';
  let searchQuery = '';
  let orderType = 'Dine-In';
  let activeTable = 'Table 4';
  let kotToastTimer = null;

  const prefersReducedMotion = () =>
    window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function formatINR(amount) {
    return '₹' + Number(amount).toLocaleString('en-IN', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function getDishArtSVG(art) {
    const arts = {
      paneer: `<svg viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g-p" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#FFF1E6"/><stop offset="100%" stop-color="#FFE0C2"/></linearGradient></defs><rect width="240" height="120" fill="url(#g-p)"/><ellipse cx="120" cy="70" rx="56" ry="30" fill="#B45309"/><ellipse cx="120" cy="66" rx="52" ry="26" fill="#EA580C"/><ellipse cx="120" cy="64" rx="44" ry="20" fill="#F97316"/><rect x="96" y="54" width="14" height="11" rx="2" fill="#FFF7ED"/><rect x="122" y="50" width="15" height="12" rx="2" fill="#FFF7ED"/><rect x="112" y="64" width="13" height="10" rx="2" fill="#FFF7ED"/><path d="M98 62 Q120 74 142 60" stroke="#FED7AA" stroke-width="2.5" fill="none" stroke-linecap="round"/><circle cx="132" cy="60" r="3" fill="#16A34A"/></svg>`,
      dal: `<svg viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g-d" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#FEF3C7"/><stop offset="100%" stop-color="#FDE68A"/></linearGradient></defs><rect width="240" height="120" fill="url(#g-d)"/><ellipse cx="120" cy="70" rx="54" ry="28" fill="#451A03"/><ellipse cx="120" cy="66" rx="48" ry="23" fill="#78350F"/><ellipse cx="120" cy="65" rx="42" ry="18" fill="#92400E"/><path d="M100 62 C110 56, 130 72, 140 62" stroke="#FEF3C7" stroke-width="3" fill="none" stroke-linecap="round"/><rect x="114" y="58" width="12" height="8" rx="2" fill="#FACC15"/></svg>`,
      biryani: `<svg viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g-b" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#FEF9C3"/><stop offset="100%" stop-color="#FDE047"/></linearGradient></defs><rect width="240" height="120" fill="url(#g-b)"/><ellipse cx="120" cy="72" rx="56" ry="28" fill="#9A3412"/><ellipse cx="120" cy="64" rx="48" ry="21" fill="#FFFBEB"/><path d="M84 62 Q105 52 124 62 T156 60" stroke="#F59E0B" stroke-width="3" fill="none"/><circle cx="105" cy="58" r="4" fill="#EA580C"/><circle cx="132" cy="62" r="4" fill="#16A34A"/><circle cx="118" cy="54" r="3" fill="#CA8A04"/></svg>`,
      roti: `<svg viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g-r" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#FDF4E7"/><stop offset="100%" stop-color="#F5DFC1"/></linearGradient></defs><rect width="240" height="120" fill="url(#g-r)"/><ellipse cx="124" cy="72" rx="48" ry="22" fill="#D97706"/><ellipse cx="120" cy="66" rx="48" ry="22" fill="#F59E0B"/><ellipse cx="116" cy="60" rx="46" ry="21" fill="#FDE68A"/><circle cx="102" cy="58" r="3.5" fill="#92400E" opacity="0.6"/><circle cx="128" cy="56" r="4" fill="#92400E" opacity="0.5"/><circle cx="116" cy="66" r="3" fill="#92400E" opacity="0.5"/></svg>`,
      naan: `<svg viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g-n" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#FEFCE8"/><stop offset="100%" stop-color="#FEF08A"/></linearGradient></defs><rect width="240" height="120" fill="url(#g-n)"/><path d="M74 74 C70 46, 118 34, 158 50 C172 56, 166 84, 134 86 C100 88, 76 84, 74 74 Z" fill="#FDE68A" stroke="#D97706" stroke-width="2"/><circle cx="104" cy="60" r="3" fill="#15803D"/><circle cx="132" cy="66" r="2.5" fill="#15803D"/><circle cx="118" cy="72" r="2.5" fill="#92400E" opacity="0.5"/><circle cx="142" cy="58" r="2.5" fill="#15803D"/></svg>`,
      coffee: `<svg viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g-c" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#F3E8FF"/><stop offset="100%" stop-color="#E9D5FF"/></linearGradient></defs><rect width="240" height="120" fill="url(#g-c)"/><path d="M95 34 L145 34 L138 92 L102 92 Z" fill="#3B1D0E" stroke="#FFFFFF" stroke-width="3"/><path d="M98 48 L142 48 L138 90 L102 90 Z" fill="#5C2D16"/><rect x="108" y="42" width="12" height="12" rx="2" fill="#FFFFFF" opacity="0.7" transform="rotate(12 114 48)"/><rect x="122" y="46" width="10" height="10" rx="2" fill="#FFFFFF" opacity="0.6" transform="rotate(-10 127 51)"/><line x1="128" y1="22" x2="122" y2="54" stroke="#7546E8" stroke-width="4" stroke-linecap="round"/></svg>`,
      soda: `<svg viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g-s" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#ECFDF5"/><stop offset="100%" stop-color="#D1FAE5"/></linearGradient></defs><rect width="240" height="120" fill="url(#g-s)"/><path d="M96 34 L144 34 L138 94 L102 94 Z" fill="#A7F3D0" stroke="#FFFFFF" stroke-width="3"/><circle cx="114" cy="56" r="9" fill="#84CC16"/><circle cx="128" cy="68" r="4" fill="#FFFFFF" opacity="0.8"/><circle cx="116" cy="76" r="3" fill="#FFFFFF" opacity="0.8"/><ellipse cx="130" cy="48" rx="7" ry="4" fill="#16A34A" transform="rotate(-20 130 48)"/></svg>`,
      gulab: `<svg viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g-g" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#FFF1F2"/><stop offset="100%" stop-color="#FFE4E6"/></linearGradient></defs><rect width="240" height="120" fill="url(#g-g)"/><ellipse cx="120" cy="76" rx="52" ry="22" fill="#F59E0B"/><ellipse cx="120" cy="72" rx="46" ry="18" fill="#FDE68A"/><circle cx="105" cy="66" r="14" fill="#78350F"/><circle cx="135" cy="68" r="14" fill="#92400E"/><circle cx="101" cy="61" r="3" fill="#FBBF24" opacity="0.45"/><circle cx="131" cy="63" r="3" fill="#FBBF24" opacity="0.45"/></svg>`,
    };
    return arts[art] || arts.paneer;
  }

  function calculateTotals() {
    const subtotal = cart.reduce((sum, item) => sum + item.price * item.qty, 0);
    const cgst = Math.round(subtotal * 0.025 * 100) / 100;
    const sgst = Math.round(subtotal * 0.025 * 100) / 100;
    const grandTotal = Math.round((subtotal + cgst + sgst) * 100) / 100;
    return { subtotal, cgst, sgst, grandTotal };
  }

  function updateOrderMetaUI() {
    const tablePill = document.getElementById('demo-meta-table-pill');
    const tableStrong = document.getElementById('demo-meta-table');
    const orderTypeStrong = document.getElementById('demo-meta-ordertype');
    const tableSelectWrap = document.getElementById('demo-table-select-wrap');
    const billSubmeta = document.getElementById('demo-bill-submeta');

    if (orderTypeStrong) orderTypeStrong.textContent = orderType;
    if (tableStrong) tableStrong.textContent = activeTable;

    if (orderType === 'Dine-In') {
      if (tablePill) tablePill.style.display = '';
      if (tableSelectWrap) tableSelectWrap.style.display = '';
      if (billSubmeta) billSubmeta.textContent = `${activeTable} · Dine-In`;
    } else {
      if (tablePill) tablePill.style.display = 'none';
      if (tableSelectWrap) tableSelectWrap.style.display = 'none';
      if (billSubmeta) billSubmeta.textContent = 'Takeaway Counter';
    }
  }

  function renderMenuGrid(animateCards = false) {
    const gridContainer = document.getElementById('demo-menu-items-grid');
    const emptyEl = document.getElementById('demo-menu-empty');
    if (!gridContainer) return;

    const query = searchQuery.trim().toLowerCase();
    const filtered = menuItems.filter((item) => {
      const catMatch = currentCategory === 'all' || item.category === currentCategory;
      const searchMatch = !query || item.name.toLowerCase().includes(query);
      return catMatch && searchMatch;
    });

    if (filtered.length === 0) {
      gridContainer.innerHTML = '';
      gridContainer.style.display = 'none';
      if (emptyEl) emptyEl.style.display = 'flex';
      return;
    }

    gridContainer.style.display = '';
    if (emptyEl) emptyEl.style.display = 'none';

    gridContainer.innerHTML = filtered
      .map((item) => {
        const inCart = cart.find((c) => c.id === item.id);
        return `
          <article class="pos-product-card ${inCart ? 'in-cart' : ''}" data-item-id="${item.id}">
            <div class="pos-card-media">
              ${getDishArtSVG(item.art)}
              <span class="pos-card-cat-badge">${item.categoryLabel}</span>
              ${inCart ? `<span class="pos-card-qty-badge">×${inCart.qty}</span>` : ''}
            </div>
            <div class="pos-card-body">
              <div class="pos-card-title">${item.name}</div>
              <div class="pos-card-bottom">
                <span class="pos-card-price">₹${item.price}</span>
                <button type="button" class="pos-card-add-btn" data-add-id="${item.id}">+ Add</button>
              </div>
            </div>
          </article>
        `;
      })
      .join('');

    gridContainer.querySelectorAll('.pos-card-add-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        addItemToCart(parseInt(btn.dataset.addId, 10));
      });
    });

    gridContainer.querySelectorAll('.pos-product-card').forEach((card) => {
      card.addEventListener('click', () => {
        addItemToCart(parseInt(card.dataset.itemId, 10));
      });
    });

    if (animateCards && window.gsap && !prefersReducedMotion()) {
      gsap.from(gridContainer.querySelectorAll('.pos-product-card'), {
        y: 12,
        opacity: 0,
        stagger: 0.04,
        duration: 0.28,
        ease: 'power2.out',
        clearProps: 'transform',
      });
    }
  }

  function addItemToCart(itemId) {
    const product = menuItems.find((i) => i.id === itemId);
    if (!product) return;

    const existing = cart.find((c) => c.id === itemId);
    if (existing) {
      existing.qty += 1;
    } else {
      cart.push({ id: product.id, name: product.name, price: product.price, qty: 1 });
    }
    renderMenuGrid(false);
    renderCart(true);
  }

  function updateItemQty(itemId, delta) {
    const item = cart.find((c) => c.id === itemId);
    if (!item) return;

    item.qty += delta;
    if (item.qty <= 0) {
      cart = cart.filter((c) => c.id !== itemId);
    }
    renderMenuGrid(false);
    renderCart(true);
  }

  function removeItemFromCart(itemId) {
    cart = cart.filter((c) => c.id !== itemId);
    renderMenuGrid(false);
    renderCart(true);
  }

  function renderCart(pulseTotal = false) {
    const cartItemsEl = document.getElementById('demo-cart-items-list');
    const subtotalEl = document.getElementById('demo-cart-subtotal');
    const cgstEl = document.getElementById('demo-cart-cgst');
    const sgstEl = document.getElementById('demo-cart-sgst');
    const grandTotalEl = document.getElementById('demo-cart-grandtotal');
    const cartCountEl = document.getElementById('demo-cart-count');

    if (!cartItemsEl) return;

    const totalItems = cart.reduce((c, i) => c + i.qty, 0);
    if (cartCountEl) {
      cartCountEl.textContent = `${totalItems} ${totalItems === 1 ? 'Item' : 'Items'}`;
    }

    if (cart.length === 0) {
      cartItemsEl.innerHTML = `<li class="cart-empty-state">No items added. Click menu cards to begin billing.</li>`;
      if (subtotalEl) subtotalEl.textContent = '₹0.00';
      if (cgstEl) cgstEl.textContent = '₹0.00';
      if (sgstEl) sgstEl.textContent = '₹0.00';
      if (grandTotalEl) grandTotalEl.textContent = '₹0.00';
      return;
    }

    const { subtotal, cgst, sgst, grandTotal } = calculateTotals();

    cartItemsEl.innerHTML = cart
      .map(
        (item) => `
      <li class="demo-cart-row">
        <div class="cart-row-info">
          <span class="cart-item-name">${item.name}</span>
          <span class="cart-item-rate">₹${item.price} × ${item.qty}</span>
        </div>
        <div class="cart-row-controls">
          <button type="button" class="cart-qty-btn minus" data-id="${item.id}" aria-label="Decrease ${item.name} quantity">&minus;</button>
          <span class="cart-qty-num">${item.qty}</span>
          <button type="button" class="cart-qty-btn plus" data-id="${item.id}" aria-label="Increase ${item.name} quantity">+</button>
          <span class="cart-row-amount">${formatINR(item.price * item.qty)}</span>
          <button type="button" class="cart-remove-btn" data-id="${item.id}" aria-label="Remove ${item.name}">&times;</button>
        </div>
      </li>
    `
      )
      .join('');

    if (subtotalEl) subtotalEl.textContent = formatINR(subtotal);
    if (cgstEl) cgstEl.textContent = formatINR(cgst);
    if (sgstEl) sgstEl.textContent = formatINR(sgst);
    if (grandTotalEl) grandTotalEl.textContent = formatINR(grandTotal);

    cartItemsEl.querySelectorAll('.cart-qty-btn.plus').forEach((btn) => {
      btn.addEventListener('click', () => updateItemQty(parseInt(btn.dataset.id, 10), 1));
    });
    cartItemsEl.querySelectorAll('.cart-qty-btn.minus').forEach((btn) => {
      btn.addEventListener('click', () => updateItemQty(parseInt(btn.dataset.id, 10), -1));
    });
    cartItemsEl.querySelectorAll('.cart-remove-btn').forEach((btn) => {
      btn.addEventListener('click', () => removeItemFromCart(parseInt(btn.dataset.id, 10)));
    });

    if (pulseTotal && grandTotalEl && window.gsap && !prefersReducedMotion()) {
      gsap.fromTo(
        grandTotalEl,
        { scale: 1.07 },
        { scale: 1, duration: 0.25, ease: 'power2.out', clearProps: 'transform' }
      );
    }
  }

  function showKotToast() {
    const toast = document.getElementById('demo-kot-toast');
    if (!toast) return;

    const kotRef = 'KOT-' + Math.floor(1000 + Math.random() * 9000);
    const dest = orderType === 'Dine-In' ? activeTable : 'Takeaway';

    toast.innerHTML = `
      <span><strong>${kotRef}</strong> sent to kitchen (${dest}) &middot; Demo Simulation</span>
      <button type="button" aria-label="Dismiss notification" style="background:none;border:none;color:#166534;font-weight:800;cursor:pointer;">&times;</button>
    `;
    toast.style.display = 'flex';

    if (window.gsap && !prefersReducedMotion()) {
      gsap.fromTo(toast, { opacity: 0, y: -6 }, { opacity: 1, y: 0, duration: 0.25, ease: 'power2.out' });
    }

    toast.querySelector('button').addEventListener('click', () => {
      toast.style.display = 'none';
    });

    if (kotToastTimer) clearTimeout(kotToastTimer);
    kotToastTimer = setTimeout(() => {
      toast.style.display = 'none';
    }, 4500);
  }

  function buildReceiptHTML() {
    const { subtotal, cgst, sgst, grandTotal } = calculateTotals();
    const now = new Date();
    const timeStr = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

    return `
      <div class="pos-thermal-head">
        <h4>NEXTORA CAFE &amp; BISTRO</h4>
        <div>Hyderabad, Telangana</div>
        <div>Phone: +91 9876543210</div>
        <div>GSTIN: DEMO GSTIN (Illustrative)</div>
      </div>
      <hr class="pos-thermal-hr" />
      <div class="pos-thermal-meta">
        <div><strong>Bill No:</strong> NX-1042</div>
        <div style="text-align: right;"><strong>Order:</strong> ${orderType}</div>
        <div><strong>Date:</strong> 01 Dec 2026</div>
        <div style="text-align: right;"><strong>Time:</strong> ${timeStr}</div>
        ${orderType === 'Dine-In' ? `<div style="grid-column: 1 / -1;"><strong>Table:</strong> ${activeTable}</div>` : ''}
      </div>
      <hr class="pos-thermal-hr" />
      <table class="pos-thermal-table">
        <thead>
          <tr>
            <th style="text-align: left;">Item</th>
            <th style="text-align: center;">Qty</th>
            <th style="text-align: right;">Amount</th>
          </tr>
        </thead>
        <tbody>
          ${cart
            .map(
              (item) => `
            <tr>
              <td>${item.name}</td>
              <td style="text-align: center;">${item.qty}</td>
              <td style="text-align: right;">${formatINR(item.price * item.qty)}</td>
            </tr>
          `
            )
            .join('')}
        </tbody>
      </table>
      <hr class="pos-thermal-hr" />
      <div class="pos-thermal-totals">
        <div><span>Subtotal:</span><span>${formatINR(subtotal)}</span></div>
        <div><span>CGST (2.5%):</span><span>${formatINR(cgst)}</span></div>
        <div><span>SGST (2.5%):</span><span>${formatINR(sgst)}</span></div>
        <div class="pos-thermal-grand"><span>GRAND TOTAL:</span><span>${formatINR(grandTotal)}</span></div>
      </div>
      <hr class="pos-thermal-hr" />
      <div class="pos-thermal-foot">
        <div>Thank you for visiting!</div>
        <div>Powered by Nextora POS</div>
        <div>58mm Thermal Print Compatible</div>
      </div>
    `;
  }

  function openBillPreviewModal() {
    const modal = document.getElementById('demo-bill-preview-modal');
    const paper = document.getElementById('demo-thermal-paper');
    if (!modal || !paper) return;

    paper.innerHTML = buildReceiptHTML();
    modal.style.display = 'flex';
    document.body.style.overflow = 'hidden';

    if (window.gsap && !prefersReducedMotion()) {
      const card = modal.querySelector('.pos-receipt-modal-card');
      const actions = modal.querySelectorAll('.pos-receipt-modal-actions .btn');
      const tl = gsap.timeline();
      tl.fromTo(modal, { opacity: 0 }, { opacity: 1, duration: 0.22, ease: 'power2.out' })
        .fromTo(card, { scale: 0.96, opacity: 0 }, { scale: 1, opacity: 1, duration: 0.26, ease: 'power3.out', clearProps: 'transform' }, '-=0.14')
        .fromTo(paper, { y: 14, opacity: 0 }, { y: 0, opacity: 1, duration: 0.28, ease: 'power2.out', clearProps: 'transform' }, '-=0.14')
        .fromTo(actions, { y: 8, opacity: 0 }, { y: 0, opacity: 1, stagger: 0.05, duration: 0.22, ease: 'power2.out', clearProps: 'transform' }, '-=0.14');
    }
  }

  function closeBillPreviewModal() {
    const modal = document.getElementById('demo-bill-preview-modal');
    if (!modal || modal.style.display === 'none') return;

    if (window.gsap && !prefersReducedMotion()) {
      const card = modal.querySelector('.pos-receipt-modal-card');
      gsap
        .timeline({
          onComplete: () => {
            modal.style.display = 'none';
            document.body.style.overflow = '';
          },
        })
        .to(card, { scale: 0.97, opacity: 0, duration: 0.16, ease: 'power2.in' })
        .to(modal, { opacity: 0, duration: 0.16, ease: 'power2.in' }, '<');
    } else {
      modal.style.display = 'none';
      document.body.style.overflow = '';
    }
  }

  function downloadReceiptPDF() {
    if (!window.jspdf || !window.jspdf.jsPDF) {
      window.print();
      return;
    }

    const { jsPDF } = window.jspdf;
    const { subtotal, cgst, sgst, grandTotal } = calculateTotals();
    const now = new Date();
    const timeStr = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

    // Narrow 80mm receipt PDF height sized to content
    const estHeight = Math.max(145, 96 + cart.length * 7);
    const doc = new jsPDF({ unit: 'mm', format: [80, estHeight] });

    let y = 10;
    doc.setFont('courier', 'bold');
    doc.setFontSize(11);
    doc.text('NEXTORA CAFE & BISTRO', 40, y, { align: 'center' });
    y += 5;

    doc.setFont('courier', 'normal');
    doc.setFontSize(8);
    doc.text('Hyderabad, Telangana', 40, y, { align: 'center' });
    y += 4;
    doc.text('Phone: +91 9876543210', 40, y, { align: 'center' });
    y += 4;
    doc.text('GSTIN: DEMO GSTIN (Illustrative)', 40, y, { align: 'center' });
    y += 4;
    doc.text('------------------------------------------', 40, y, { align: 'center' });
    y += 5;

    doc.text(`Bill No: NX-1042`, 6, y);
    doc.text(`Order: ${orderType}`, 74, y, { align: 'right' });
    y += 4;
    doc.text(`Date: 01 Dec 2026`, 6, y);
    doc.text(`Time: ${timeStr}`, 74, y, { align: 'right' });
    y += 4;
    if (orderType === 'Dine-In') {
      doc.text(`Table: ${activeTable}`, 6, y);
      y += 4;
    }
    doc.text('------------------------------------------', 40, y, { align: 'center' });
    y += 5;

    doc.setFont('courier', 'bold');
    doc.text('Item', 6, y);
    doc.text('Qty', 50, y, { align: 'center' });
    doc.text('Amount', 74, y, { align: 'right' });
    y += 4;
    doc.setFont('courier', 'normal');

    cart.forEach((item) => {
      const name = item.name.length > 22 ? item.name.slice(0, 21) + '.' : item.name;
      doc.text(name, 6, y);
      doc.text(String(item.qty), 50, y, { align: 'center' });
      doc.text(`Rs.${(item.price * item.qty).toFixed(2)}`, 74, y, { align: 'right' });
      y += 5;
    });

    doc.text('------------------------------------------', 40, y, { align: 'center' });
    y += 5;

    doc.text('Subtotal:', 6, y);
    doc.text(`Rs.${subtotal.toFixed(2)}`, 74, y, { align: 'right' });
    y += 4;
    doc.text('CGST (2.5%):', 6, y);
    doc.text(`Rs.${cgst.toFixed(2)}`, 74, y, { align: 'right' });
    y += 4;
    doc.text('SGST (2.5%):', 6, y);
    doc.text(`Rs.${sgst.toFixed(2)}`, 74, y, { align: 'right' });
    y += 5;

    doc.setFont('courier', 'bold');
    doc.setFontSize(10);
    doc.text('GRAND TOTAL:', 6, y);
    doc.text(`Rs.${grandTotal.toFixed(2)}`, 74, y, { align: 'right' });
    y += 5;

    doc.setFont('courier', 'normal');
    doc.setFontSize(8);
    doc.text('------------------------------------------', 40, y, { align: 'center' });
    y += 5;
    doc.text('Thank you for visiting!', 40, y, { align: 'center' });
    y += 4;
    doc.text('Powered by Nextora POS', 40, y, { align: 'center' });
    y += 4;
    doc.text('58mm Thermal Print Compatible', 40, y, { align: 'center' });

    doc.save('Nextora-Bill-NX-1042.pdf');
  }

  function resetDemo() {
    cart = DEFAULT_CART.map((item) => ({ ...item }));
    currentCategory = 'all';
    searchQuery = '';
    orderType = 'Dine-In';
    activeTable = 'Table 4';

    const searchInput = document.getElementById('demo-menu-search');
    const clearBtn = document.getElementById('demo-search-clear');
    if (searchInput) searchInput.value = '';
    if (clearBtn) clearBtn.style.display = 'none';

    const tableSelect = document.getElementById('demo-table-select');
    if (tableSelect) tableSelect.value = 'Table 4';

    document.querySelectorAll('.pos-ordertype-btn').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.orderType === 'Dine-In');
    });

    document.querySelectorAll('.demo-cat-btn').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.category === 'all');
    });

    const toast = document.getElementById('demo-kot-toast');
    if (toast) toast.style.display = 'none';

    updateOrderMetaUI();
    renderMenuGrid(true);
    renderCart(true);
  }

  function bindEvents() {
    // Category tabs
    document.querySelectorAll('.demo-cat-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.demo-cat-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        currentCategory = btn.dataset.category;
        renderMenuGrid(true);
      });
    });

    // Order type toggle (Dine-In / Takeaway)
    document.querySelectorAll('.pos-ordertype-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.pos-ordertype-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        orderType = btn.dataset.orderType;
        updateOrderMetaUI();
      });
    });

    // Table select
    const tableSelect = document.getElementById('demo-table-select');
    if (tableSelect) {
      tableSelect.addEventListener('change', () => {
        activeTable = tableSelect.value;
        updateOrderMetaUI();
      });
    }

    // Search input + clear button
    const searchInput = document.getElementById('demo-menu-search');
    const clearBtn = document.getElementById('demo-search-clear');
    const emptyResetBtn = document.getElementById('demo-empty-reset-search');

    if (searchInput) {
      searchInput.addEventListener('input', () => {
        searchQuery = searchInput.value;
        if (clearBtn) clearBtn.style.display = searchQuery ? 'block' : 'none';
        renderMenuGrid(false);
      });
    }

    const clearSearch = () => {
      searchQuery = '';
      if (searchInput) searchInput.value = '';
      if (clearBtn) clearBtn.style.display = 'none';
      renderMenuGrid(true);
    };

    if (clearBtn) clearBtn.addEventListener('click', clearSearch);
    if (emptyResetBtn) emptyResetBtn.addEventListener('click', clearSearch);

    // Send KOT
    const kotBtn = document.getElementById('demo-btn-kot');
    if (kotBtn) {
      kotBtn.addEventListener('click', () => {
        if (cart.length === 0) return;
        showKotToast();
      });
    }

    // Print Bill -> Open Bill Preview Modal
    const printBtn = document.getElementById('demo-btn-print');
    if (printBtn) {
      printBtn.addEventListener('click', () => {
        if (cart.length === 0) return;
        openBillPreviewModal();
      });
    }

    // Reset Demo
    const resetBtn = document.getElementById('demo-btn-reset');
    if (resetBtn) resetBtn.addEventListener('click', resetDemo);

    // Bill Preview Modal Controls
    const modal = document.getElementById('demo-bill-preview-modal');
    const closeX = document.getElementById('demo-modal-close-x');
    const closeBtn = document.getElementById('demo-modal-close-btn');
    const modalPrintBtn = document.getElementById('demo-modal-print-btn');
    const modalPdfBtn = document.getElementById('demo-modal-pdf-btn');

    if (closeX) closeX.addEventListener('click', closeBillPreviewModal);
    if (closeBtn) closeBtn.addEventListener('click', closeBillPreviewModal);
    if (modal) {
      modal.addEventListener('click', (e) => {
        if (e.target === modal) closeBillPreviewModal();
      });
    }
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeBillPreviewModal();
    });

    if (modalPrintBtn) {
      modalPrintBtn.addEventListener('click', () => window.print());
    }
    if (modalPdfBtn) {
      modalPdfBtn.addEventListener('click', downloadReceiptPDF);
    }
  }

  function initSimulator() {
    updateOrderMetaUI();
    renderMenuGrid(false);
    renderCart(false);
    bindEvents();
  }

  document.addEventListener('DOMContentLoaded', initSimulator);
})();
