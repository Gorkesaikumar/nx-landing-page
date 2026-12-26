/**
 * Nextora POS — Checkout & Cashfree Web SDK v3 Integration
 * - Initializes Cashfree({ mode }) ONCE per environment mode
 * - Handles all 3 checkout Promise states (error, redirect, paymentDetails)
 * - Always re-verifies order payment status server-side
 */

(function () {
  'use strict';

  let activeOrderData = null;
  let cashfreeInstance = null;
  let initializedMode = null;
  let isSubmittingCheckout = false;
  let currentIdempotencyKey = null;

  function generateIdempotencyKey() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
      return `ord_${window.crypto.randomUUID()}`;
    }
    return `ord_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`;
  }

  const urlParams = new URLSearchParams(window.location.search);
  const attributionData = {
    utm_source: urlParams.get('utm_source') || '',
    utm_medium: urlParams.get('utm_medium') || '',
    utm_campaign: urlParams.get('utm_campaign') || '',
    utm_term: urlParams.get('utm_term') || '',
    utm_content: urlParams.get('utm_content') || '',
    fbclid: urlParams.get('fbclid') || '',
    fbp: getCookie('_fbp') || '',
    fbc: getCookie('_fbc') || '',
  };

  function getCookie(name) {
    const value = `; ${document.cookie}`;
    const parts = value.split(`; ${name}=`);
    if (parts.length === 2) return parts.pop().split(';').shift();
    return '';
  }

  function trackMetaEvent(eventName, params = {}, eventId = null) {
    if (typeof window.fbq === 'function') {
      if (eventId) {
        window.fbq('track', eventName, params, { eventID: eventId });
      } else {
        window.fbq('track', eventName, params);
      }
    }
  }

  function getCashfreeInstance(environment) {
    const mode = environment === 'production' ? 'production' : 'sandbox';
    if (cashfreeInstance && initializedMode === mode) {
      return cashfreeInstance;
    }
    if (typeof window.Cashfree === 'function') {
      cashfreeInstance = window.Cashfree({ mode });
      initializedMode = mode;
    }
    return cashfreeInstance;
  }

  function showCheckoutError(message) {
    const payError = document.getElementById('checkout-payment-error');
    if (payError) {
      payError.textContent = message;
      payError.style.display = 'block';
    }
  }

  function openCheckout() {
    const modal = document.getElementById('checkout-modal');
    if (!modal) return;
    currentIdempotencyKey = generateIdempotencyKey();
    modal.classList.add('active');
    document.body.style.overflow = 'hidden';
    setCheckoutStep(1);

    trackMetaEvent(
      'InitiateCheckout',
      {
        content_name: 'Complete Nextora POS Package',
        value: 5499,
        currency: 'INR',
      },
      `init_checkout_${Date.now()}`
    );
  }

  function closeCheckout() {
    const modal = document.getElementById('checkout-modal');
    if (!modal) return;
    modal.classList.remove('active');
    document.body.style.overflow = '';
  }

  function setCheckoutStep(stepNumber) {
    document.querySelectorAll('.checkout-step-indicator').forEach((el, idx) => {
      const stepIdx = idx + 1;
      el.classList.remove('active', 'completed');
      if (stepIdx === stepNumber) {
        el.classList.add('active');
      } else if (stepIdx < stepNumber) {
        el.classList.add('completed');
      }
    });

    document.querySelectorAll('.checkout-step-panel').forEach((panel) => {
      panel.style.display = 'none';
    });
    const activePanel = document.getElementById(`checkout-step-${stepNumber}`);
    if (activePanel) {
      activePanel.style.display = 'block';
    }
  }

  function validateStep2Form() {
    let isValid = true;
    const form = document.getElementById('checkout-customer-form');
    if (!form) return false;

    const fields = [
      { id: 'cust_name', errorId: 'err-cust-name', validate: (val) => val.trim().length >= 2 },
      { id: 'cust_mobile', errorId: 'err-cust-mobile', validate: (val) => /^[6-9]\d{9}$/.test(val.replace(/[\s\-+]/g, '')) },
      { id: 'cust_email', errorId: 'err-cust-email', validate: (val) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(val.trim()) },
      { id: 'addr_flat', errorId: 'err-addr-flat', validate: (val) => val.trim().length >= 1 },
      { id: 'addr_street', errorId: 'err-addr-street', validate: (val) => val.trim().length >= 3 },
      { id: 'addr_city', errorId: 'err-addr-city', validate: (val) => val.trim().length >= 2 },
      { id: 'addr_district', errorId: 'err-addr-district', validate: (val) => val.trim().length >= 2 },
      { id: 'addr_state', errorId: 'err-addr-state', validate: (val) => val.trim().length >= 2 },
      { id: 'addr_pincode', errorId: 'err-addr-pincode', validate: (val) => /^\d{6}$/.test(val.trim()) },
    ];

    fields.forEach((f) => {
      const input = document.getElementById(f.id);
      const err = document.getElementById(f.errorId);
      if (!input) return;
      if (!f.validate(input.value)) {
        isValid = false;
        input.classList.add('input-error');
        if (err) err.style.display = 'block';
      } else {
        input.classList.remove('input-error');
        if (err) err.style.display = 'none';
      }
    });

    return isValid;
  }

  function getFormData() {
    return {
      full_name: document.getElementById('cust_name').value.trim(),
      mobile_number: document.getElementById('cust_mobile').value.trim(),
      email: document.getElementById('cust_email').value.trim(),
      house_flat_no: document.getElementById('addr_flat').value.trim(),
      street_area: document.getElementById('addr_street').value.trim(),
      city: document.getElementById('addr_city').value.trim(),
      district: document.getElementById('addr_district').value.trim(),
      state: document.getElementById('addr_state').value.trim(),
      pincode: document.getElementById('addr_pincode').value.trim(),
      delivery_instructions: (document.getElementById('addr_instructions')?.value || '').trim(),
      ...attributionData,
      meta_event_id: `purchase_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    };
  }

  async function verifyOrderServerSide(orderId, metaEventId, totalAmount) {
    const resp = await fetch(`/api/v1/orders/${orderId}/verify/`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': getCookie('csrftoken') || '',
      },
    });
    const verify = await resp.json();
    if (verify.success && verify.status === 'PAID') {
      trackMetaEvent(
        'Purchase',
        {
          content_name: 'Complete Nextora POS Package',
          value: totalAmount,
          currency: 'INR',
          order_id: orderId,
        },
        metaEventId
      );
      window.location.href = `/order-confirmation/${orderId}/`;
      return true;
    }
    return false;
  }

  async function handleProceedToPayment() {
    if (isSubmittingCheckout) return;
    isSubmittingCheckout = true;

    const btnPay = document.getElementById('btn-confirm-payment');
    const paySpinner = document.getElementById('pay-spinner');
    const payError = document.getElementById('checkout-payment-error');

    if (payError) payError.style.display = 'none';
    if (btnPay) btnPay.disabled = true;
    if (paySpinner) paySpinner.style.display = 'inline-block';

    if (!currentIdempotencyKey) {
      currentIdempotencyKey = generateIdempotencyKey();
    }
    const payload = getFormData();

    try {
      const response = await fetch('/api/v1/orders/create/', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': getCookie('csrftoken') || '',
          'Idempotency-Key': currentIdempotencyKey,
        },
        body: JSON.stringify(payload),
      });

      let result = {};
      try {
        result = await response.json();
      } catch (parseErr) {
        throw new Error('Unexpected response from server. Please try again.');
      }

      if (!response.ok || !result.success) {
        throw new Error(result.error || 'Unable to initialize checkout. Please check your details.');
      }

      activeOrderData = result;

      trackMetaEvent('AddPaymentInfo', {
        content_name: 'Complete Nextora POS Package',
        value: result.total_amount,
        currency: result.currency || 'INR',
      });

      if (result.is_simulation) {
        showTestPaymentSimulator(result);
        return;
      }

      const cashfree = getCashfreeInstance(result.cf_environment);
      if (!cashfree || !result.payment_session_id) {
        throw new Error('Cashfree checkout SDK failed to load. Please refresh and try again.');
      }

      const checkoutResult = await cashfree.checkout({
        paymentSessionId: result.payment_session_id,
        redirectTarget: '_modal',
      });

      // Handle all 3 terminal states per Cashfree.js v3 docs
      if (checkoutResult && checkoutResult.error) {
        showCheckoutError('Payment was not completed. You can retry whenever you are ready.');
        return;
      }

      if (checkoutResult && checkoutResult.redirect) {
        // Navigating to hosted checkout / 3DS page; return_url handler will verify
        return;
      }

      if (checkoutResult && checkoutResult.paymentDetails) {
        try {
          const confirmed = await verifyOrderServerSide(
            result.order_id,
            result.meta_event_id,
            result.total_amount
          );
          if (!confirmed) {
            window.location.href = `/order-confirmation/${result.order_id}/`;
          }
        } catch (verifyErr) {
          console.error('Verification error:', verifyErr);
          window.location.href = `/order-confirmation/${result.order_id}/`;
        }
      }
    } catch (err) {
      console.error('Checkout error:', err);
      showCheckoutError(err.message || 'Payment initiation failed. Please try again.');
    } finally {
      isSubmittingCheckout = false;
      if (btnPay) btnPay.disabled = false;
      if (paySpinner) paySpinner.style.display = 'none';
    }
  }

  function showTestPaymentSimulator(orderData) {
    const simModal = document.getElementById('cashfree-simulator-modal');
    if (!simModal) {
      showCheckoutError('Simulation modal is unavailable.');
      return;
    }

    document.getElementById('sim-order-id').textContent = orderData.order_id;
    document.getElementById('sim-order-amount').textContent = `₹${orderData.total_amount}`;
    simModal.style.display = 'flex';

    document.getElementById('btn-sim-success').onclick = async function () {
      this.disabled = true;
      this.textContent = 'Verifying payment...';
      try {
        const simResp = await fetch('/api/v1/payments/simulate/', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCookie('csrftoken') || '',
          },
          body: JSON.stringify({ order_id: orderData.order_id, action: 'success' }),
        });
        const simResult = await simResp.json();
        if (simResult.success) {
          trackMetaEvent(
            'Purchase',
            {
              content_name: 'Complete Nextora POS Package',
              value: orderData.total_amount,
              currency: orderData.currency || 'INR',
              order_id: orderData.order_id,
            },
            orderData.meta_event_id
          );
          window.location.href = `/order-confirmation/${orderData.order_id}/`;
        } else {
          showCheckoutError(simResult.error || 'Simulation rejected.');
          simModal.style.display = 'none';
        }
      } catch (e) {
        showCheckoutError('Simulation error: ' + e.message);
        simModal.style.display = 'none';
      } finally {
        this.disabled = false;
        this.textContent = 'Approve Test Payment (Success)';
      }
    };

    document.getElementById('btn-sim-fail').onclick = async function () {
      await fetch('/api/v1/payments/simulate/', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': getCookie('csrftoken') || '',
        },
        body: JSON.stringify({ order_id: orderData.order_id, action: 'fail' }),
      });
      simModal.style.display = 'none';
      showCheckoutError('Payment was not completed. You can retry whenever you are ready.');
    };
  }

  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('.btn-buy-now, .trigger-checkout').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        openCheckout();
      });
    });

    document.querySelectorAll('.modal-close-trigger').forEach((btn) => {
      btn.addEventListener('click', closeCheckout);
    });

    const btnStep1Next = document.getElementById('btn-step1-next');
    if (btnStep1Next) btnStep1Next.addEventListener('click', () => setCheckoutStep(2));

    const btnStep2Back = document.getElementById('btn-step2-back');
    if (btnStep2Back) btnStep2Back.addEventListener('click', () => setCheckoutStep(1));

    const btnStep2Next = document.getElementById('btn-step2-next');
    if (btnStep2Next) {
      btnStep2Next.addEventListener('click', () => {
        if (validateStep2Form()) {
          currentIdempotencyKey = generateIdempotencyKey();
          const data = getFormData();
          const reviewCustomer = document.getElementById('review-customer-summary');
          const reviewAddress = document.getElementById('review-address-summary');
          if (reviewCustomer) {
            reviewCustomer.textContent = `${data.full_name} · +91 ${data.mobile_number} · ${data.email}`;
          }
          if (reviewAddress) {
            reviewAddress.textContent = `${data.house_flat_no}, ${data.street_area}, ${data.city}, ${data.district}, ${data.state} - ${data.pincode}`;
          }
          setCheckoutStep(3);
        }
      });
    }

    const btnStep3Back = document.getElementById('btn-step3-back');
    if (btnStep3Back) btnStep3Back.addEventListener('click', () => setCheckoutStep(2));

    const btnConfirmPay = document.getElementById('btn-confirm-payment');
    if (btnConfirmPay) btnConfirmPay.addEventListener('click', handleProceedToPayment);
  });

  window.NextoraCheckout = {
    open: openCheckout,
    close: closeCheckout,
    setStep: setCheckoutStep,
  };
})();
