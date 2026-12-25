/**
 * Nextora POS — Promotional Campaign & Synchronized Countdown Engine
 * - Single source of truth for campaign config & 10-minute reservation timer
 * - Persists expiry timestamp in localStorage across refreshes & route changes
 * - Shows modal once per campaign session on landing page after a short delay
 * - Ticker CTA reopens modal anytime; Claim CTA opens real ₹5,499 checkout flow
 * - Accessible modal: Escape, outside click, scroll lock, focus restoration
 */

(function () {
  'use strict';

  const CAMPAIGN_CONFIG = Object.freeze({
    campaignId: 'nextora_bumper_v1',
    regularPrice: 8000,
    offerPrice: 5499,
    savingsAmount: 2501,
    discountPercent: 31,
    durationMs: 10 * 60 * 1000, // 10-minute visitor reservation window
    firstVisitDelayMs: 1200,
    expiryStorageKey: 'nextora_offer_expiry_nextora_bumper_v1',
    seenStorageKey: 'nextora_offer_seen_nextora_bumper_v1',
  });

  let timerIntervalId = null;
  let autoOpenTimerId = null;
  let lastFocusedElement = null;
  let isModalOpen = false;

  function safeStorageGet(storage, key) {
    try {
      return storage.getItem(key);
    } catch (e) {
      return null;
    }
  }

  function safeStorageSet(storage, key, value) {
    try {
      storage.setItem(key, value);
    } catch (e) {
      // Ignore storage quota / privacy mode errors
    }
  }

  function getOrCreateExpiryTimestamp() {
    const raw = safeStorageGet(window.localStorage, CAMPAIGN_CONFIG.expiryStorageKey);
    if (raw) {
      const parsed = Number(raw);
      if (Number.isFinite(parsed) && parsed > 0) {
        return parsed;
      }
    }
    const expiry = Date.now() + CAMPAIGN_CONFIG.durationMs;
    safeStorageSet(window.localStorage, CAMPAIGN_CONFIG.expiryStorageKey, String(expiry));
    return expiry;
  }

  function formatMMSS(remainingMs) {
    const clampedSec = Math.max(0, Math.floor(remainingMs / 1000));
    const mins = Math.floor(clampedSec / 60);
    const secs = clampedSec % 60;
    return `${String(mins).padStart(2, '0')} : ${String(secs).padStart(2, '0')}`;
  }

  function renderCountdown(expiryTs) {
    const remainingMs = expiryTs - Date.now();
    const isExpired = remainingMs <= 0;
    const formatted = formatMMSS(remainingMs);

    document.querySelectorAll('[data-offer-timer]').forEach((el) => {
      el.textContent = formatted;
    });

    document.querySelectorAll('[data-offer-timer-wrap]').forEach((el) => {
      el.hidden = isExpired;
    });

    document.querySelectorAll('[data-offer-expired-msg]').forEach((el) => {
      el.hidden = !isExpired;
    });

    const ticker = document.getElementById('promo-ticker');
    if (ticker) {
      ticker.classList.toggle('is-expired', isExpired);
    }

    const modal = document.getElementById('bumper-offer-modal');
    if (modal) {
      modal.classList.toggle('is-expired', isExpired);
    }

    if (isExpired && timerIntervalId !== null) {
      clearInterval(timerIntervalId);
      timerIntervalId = null;
    }

    return { remainingMs: Math.max(0, remainingMs), isExpired, formatted };
  }

  function startCountdownEngine() {
    const expiryTs = getOrCreateExpiryTimestamp();
    renderCountdown(expiryTs);

    if (timerIntervalId !== null) {
      clearInterval(timerIntervalId);
      timerIntervalId = null;
    }

    if (expiryTs > Date.now()) {
      timerIntervalId = window.setInterval(() => {
        renderCountdown(expiryTs);
      }, 1000);
    }
  }

  function syncStickyHeights() {
    const ticker = document.getElementById('promo-ticker');
    const height = ticker ? Math.ceil(ticker.getBoundingClientRect().height) : 0;
    document.documentElement.style.setProperty('--promo-bar-height', `${height}px`);
  }

  function openOfferModal() {
    const modal = document.getElementById('bumper-offer-modal');
    if (!modal || isModalOpen) return;

    // Ensure checkout modal is not stacked underneath
    lastFocusedElement = document.activeElement;
    isModalOpen = true;
    modal.classList.add('active');
    modal.setAttribute('aria-hidden', 'false');
    document.body.style.overflow = 'hidden';

    // Focus the close button for accessible keyboard entry
    const closeBtn = modal.querySelector('.offer-modal-close');
    if (closeBtn) {
      window.setTimeout(() => closeBtn.focus(), 40);
    }

    safeStorageSet(window.sessionStorage, CAMPAIGN_CONFIG.seenStorageKey, '1');
  }

  function closeOfferModal() {
    const modal = document.getElementById('bumper-offer-modal');
    if (!modal || !isModalOpen) return;

    isModalOpen = false;
    modal.classList.remove('active');
    modal.setAttribute('aria-hidden', 'true');
    document.body.style.overflow = '';

    if (lastFocusedElement && typeof lastFocusedElement.focus === 'function') {
      lastFocusedElement.focus();
    }
  }

  function handleClaimOffer() {
    closeOfferModal();
    if (window.NextoraCheckout && typeof window.NextoraCheckout.open === 'function') {
      window.NextoraCheckout.open();
      return;
    }
    const buyBtn = document.querySelector('.btn-buy-now');
    if (buyBtn) buyBtn.click();
  }

  function bindEvents() {
    const modal = document.getElementById('bumper-offer-modal');

    document.querySelectorAll('[data-open-offer-modal]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        openOfferModal();
      });
    });

    document.querySelectorAll('[data-close-offer-modal]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        closeOfferModal();
      });
    });

    document.querySelectorAll('[data-claim-offer-cta]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        handleClaimOffer();
      });
    });

    if (modal) {
      modal.addEventListener('click', (e) => {
        if (e.target === modal) {
          closeOfferModal();
        }
      });
    }

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && isModalOpen) {
        closeOfferModal();
      }
    });

    window.addEventListener('resize', syncStickyHeights);

    window.addEventListener('pagehide', () => {
      if (timerIntervalId !== null) {
        clearInterval(timerIntervalId);
        timerIntervalId = null;
      }
      if (autoOpenTimerId !== null) {
        clearTimeout(autoOpenTimerId);
        autoOpenTimerId = null;
      }
    });
  }

  function maybeAutoOpenOnFirstVisit() {
    const isLandingPage = window.location.pathname === '/' || window.location.pathname === '';
    if (!isLandingPage) return;

    const alreadySeen = safeStorageGet(window.sessionStorage, CAMPAIGN_CONFIG.seenStorageKey);
    if (alreadySeen) return;

    const expiryTs = getOrCreateExpiryTimestamp();
    if (expiryTs <= Date.now()) return;

    autoOpenTimerId = window.setTimeout(() => {
      // Do not interrupt if the visitor already opened checkout
      const checkoutModal = document.getElementById('checkout-modal');
      if (checkoutModal && checkoutModal.classList.contains('active')) return;
      openOfferModal();
    }, CAMPAIGN_CONFIG.firstVisitDelayMs);
  }

  document.addEventListener('DOMContentLoaded', () => {
    syncStickyHeights();
    startCountdownEngine();
    bindEvents();
    maybeAutoOpenOnFirstVisit();
  });

  window.NextoraOfferCampaign = {
    config: CAMPAIGN_CONFIG,
    open: openOfferModal,
    close: closeOfferModal,
    claim: handleClaimOffer,
    getState: () => {
      const expiryTs = getOrCreateExpiryTimestamp();
      const remainingMs = Math.max(0, expiryTs - Date.now());
      return {
        expiryTimestamp: expiryTs,
        remainingMs,
        isExpired: remainingMs <= 0,
        formatted: formatMMSS(remainingMs),
      };
    },
  };
})();
