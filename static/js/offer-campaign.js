/**
 * Nextora POS — Last Chance Offer Recovery System & Central Campaign State Machine
 *
 * Single source of truth for:
 *   OFFER_ACTIVE -> OFFER_EXPIRED -> LAST_CHANCE_POPUP
 *   -> OFFER_RECLAIMED -> FINAL_OFFER_ACTIVE -> FINAL_OFFER_EXPIRED
 *   (or PURCHASE_COMPLETED from any state)
 *
 * Guarantees:
 * - Single countdown interval across ticker + modal (absolute expiry timestamps)
 * - Persistent localStorage state synced across tabs via `storage` events
 * - One-time 10-minute final-chance extension (cannot be regenerated repeatedly)
 * - Never displays negative countdown values
 * - Accessible modal: Escape, backdrop click, scroll lock, focus restoration
 * - Pure factory `createCampaignController` exported under CommonJS for deterministic tests
 */
(function (root) {
  'use strict';

  var STATES = Object.freeze({
    OFFER_ACTIVE: 'OFFER_ACTIVE',
    OFFER_EXPIRED: 'OFFER_EXPIRED',
    LAST_CHANCE_POPUP: 'LAST_CHANCE_POPUP',
    OFFER_RECLAIMED: 'OFFER_RECLAIMED',
    FINAL_OFFER_ACTIVE: 'FINAL_OFFER_ACTIVE',
    FINAL_OFFER_EXPIRED: 'FINAL_OFFER_EXPIRED',
    PURCHASE_COMPLETED: 'PURCHASE_COMPLETED',
  });

  var CAMPAIGN_CONFIG = Object.freeze({
    campaign_id: 'nextora_bumper_v2',
    regularPrice: 8000,
    offerPrice: 5499,
    savingsAmount: 2501,
    discountPercent: 31,
    initialDurationMs: 10 * 60 * 1000,
    finalDurationMs: 10 * 60 * 1000,
    firstVisitDelayMs: 1200,
    storageKey: 'nextora_campaign_state_nextora_bumper_v2',
    sessionSeenKey: 'nextora_offer_seen_nextora_bumper_v2',
  });

  function formatMMSS(remainingMs) {
    var clampedSec = Math.max(0, Math.floor(remainingMs / 1000));
    var mins = Math.floor(clampedSec / 60);
    var secs = clampedSec % 60;
    return String(mins).padStart(2, '0') + ' : ' + String(secs).padStart(2, '0');
  }

  function createMemoryStorage() {
    var map = Object.create(null);
    return {
      getItem: function (k) { return Object.prototype.hasOwnProperty.call(map, k) ? map[k] : null; },
      setItem: function (k, v) { map[k] = String(v); },
    };
  }

  /**
   * Pure deterministic campaign state controller (no DOM dependency).
   */
  function createCampaignController(opts) {
    opts = opts || {};
    var config = opts.config || CAMPAIGN_CONFIG;
    var storage = opts.storage || createMemoryStorage();
    var nowFn = opts.now || function () { return Date.now(); };

    function readRaw() {
      try {
        var raw = storage.getItem(config.storageKey);
        if (!raw) return null;
        var parsed = JSON.parse(raw);
        if (!parsed || parsed.campaign_id !== config.campaign_id) return null;
        return parsed;
      } catch (e) {
        return null;
      }
    }

    function writeRaw(state) {
      try {
        storage.setItem(config.storageKey, JSON.stringify(state));
      } catch (e) {
        // Ignore quota / privacy mode errors
      }
      return state;
    }

    function makeInitialState(now) {
      return {
        campaign_id: config.campaign_id,
        campaign_state: STATES.OFFER_ACTIVE,
        initial_expiry_timestamp: now + config.initialDurationMs,
        final_extension_used: false,
        final_expiry_timestamp: null,
        last_chance_auto_shown: false,
        popup_dismissed_state: false,
        purchase_completed_state: false,
        last_seen_now: now,
      };
    }

    function normalizeState(state, now) {
      if (!state) return makeInitialState(now);

      // Mild clock-rollback protection: never let elapsed time move backward
      var effectiveNow = now;
      if (typeof state.last_seen_now === 'number' && effectiveNow < state.last_seen_now) {
        effectiveNow = state.last_seen_now;
      }
      state.last_seen_now = effectiveNow;

      if (state.purchase_completed_state || state.campaign_state === STATES.PURCHASE_COMPLETED) {
        state.purchase_completed_state = true;
        state.campaign_state = STATES.PURCHASE_COMPLETED;
        return state;
      }

      if (state.final_extension_used) {
        if (
          typeof state.final_expiry_timestamp === 'number' &&
          effectiveNow < state.final_expiry_timestamp
        ) {
          state.campaign_state = STATES.FINAL_OFFER_ACTIVE;
        } else {
          state.campaign_state = STATES.FINAL_OFFER_EXPIRED;
        }
        return state;
      }

      // Original 10-minute window not yet extended
      if (effectiveNow < state.initial_expiry_timestamp) {
        state.campaign_state = STATES.OFFER_ACTIVE;
      } else if (state.campaign_state === STATES.LAST_CHANCE_POPUP) {
        state.campaign_state = STATES.LAST_CHANCE_POPUP;
      } else {
        state.campaign_state = STATES.OFFER_EXPIRED;
      }
      return state;
    }

    function getSnapshot() {
      var now = nowFn();
      var state = normalizeState(readRaw(), now);
      writeRaw(state);

      var activeExpiry = null;
      var remainingMs = 0;
      if (state.campaign_state === STATES.OFFER_ACTIVE) {
        activeExpiry = state.initial_expiry_timestamp;
        remainingMs = Math.max(0, activeExpiry - state.last_seen_now);
      } else if (state.campaign_state === STATES.FINAL_OFFER_ACTIVE && state.final_expiry_timestamp) {
        activeExpiry = state.final_expiry_timestamp;
        remainingMs = Math.max(0, activeExpiry - state.last_seen_now);
      }

      return {
        state: state,
        campaign_state: state.campaign_state,
        activeExpiry: activeExpiry,
        remainingMs: remainingMs,
        formatted: formatMMSS(remainingMs),
        canReclaim:
          !state.purchase_completed_state &&
          !state.final_extension_used &&
          (state.campaign_state === STATES.OFFER_EXPIRED ||
            state.campaign_state === STATES.LAST_CHANCE_POPUP),
      };
    }

    function tick() {
      var prev = readRaw();
      var prevState = prev ? prev.campaign_state : null;
      var snap = getSnapshot();
      var shouldAutoOpenLastChance = false;

      if (
        snap.campaign_state === STATES.OFFER_EXPIRED &&
        !snap.state.final_extension_used &&
        !snap.state.last_chance_auto_shown &&
        !snap.state.purchase_completed_state
      ) {
        snap.state.campaign_state = STATES.LAST_CHANCE_POPUP;
        snap.state.last_chance_auto_shown = true;
        writeRaw(snap.state);
        snap.campaign_state = STATES.LAST_CHANCE_POPUP;
        shouldAutoOpenLastChance = true;
      }

      return {
        snapshot: snap,
        previousState: prevState,
        shouldAutoOpenLastChance: shouldAutoOpenLastChance,
      };
    }

    function reclaimOffer() {
      var now = nowFn();
      var state = normalizeState(readRaw(), now);

      if (state.purchase_completed_state) {
        return { reclaimed: false, reason: 'PURCHASE_COMPLETED', snapshot: getSnapshot() };
      }
      // Strictly one-time extension per campaign per visitor
      if (state.final_extension_used) {
        return { reclaimed: false, reason: 'EXTENSION_ALREADY_USED', snapshot: getSnapshot() };
      }
      if (
        state.campaign_state !== STATES.OFFER_EXPIRED &&
        state.campaign_state !== STATES.LAST_CHANCE_POPUP
      ) {
        return { reclaimed: false, reason: 'OFFER_STILL_ACTIVE', snapshot: getSnapshot() };
      }

      var effectiveNow = Math.max(now, state.last_seen_now || now);
      // Explicit intermediate transition logged in state history
      state.campaign_state = STATES.OFFER_RECLAIMED;
      state.final_extension_used = true;
      state.final_expiry_timestamp = effectiveNow + config.finalDurationMs;
      state.popup_dismissed_state = true;
      state.last_seen_now = effectiveNow;
      writeRaw(state);

      state.campaign_state = STATES.FINAL_OFFER_ACTIVE;
      writeRaw(state);

      return { reclaimed: true, reason: 'FINAL_OFFER_ACTIVATED', snapshot: getSnapshot() };
    }

    function markDismissed() {
      var now = nowFn();
      var state = normalizeState(readRaw(), now);
      state.popup_dismissed_state = true;
      if (state.campaign_state === STATES.LAST_CHANCE_POPUP && !state.final_extension_used) {
        state.campaign_state = STATES.OFFER_EXPIRED;
      }
      writeRaw(state);
      return getSnapshot();
    }

    function markPurchased() {
      var now = nowFn();
      var state = normalizeState(readRaw(), now);
      state.purchase_completed_state = true;
      state.campaign_state = STATES.PURCHASE_COMPLETED;
      writeRaw(state);
      return getSnapshot();
    }

    return {
      STATES: STATES,
      config: config,
      getSnapshot: getSnapshot,
      tick: tick,
      reclaimOffer: reclaimOffer,
      markDismissed: markDismissed,
      markPurchased: markPurchased,
    };
  }

  // Export controller cleanly for Node/unit tests
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      STATES: STATES,
      CAMPAIGN_CONFIG: CAMPAIGN_CONFIG,
      formatMMSS: formatMMSS,
      createMemoryStorage: createMemoryStorage,
      createCampaignController: createCampaignController,
    };
  }

  // Browser DOM integration
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return;
  }

  var controller = createCampaignController({
    config: CAMPAIGN_CONFIG,
    storage: (function () {
      try {
        var testKey = '__nextora_ls_test__';
        window.localStorage.setItem(testKey, '1');
        window.localStorage.removeItem(testKey);
        return window.localStorage;
      } catch (e) {
        return createMemoryStorage();
      }
    })(),
    now: function () { return Date.now(); },
  });

  var timerIntervalId = null;
  var autoOpenTimerId = null;
  var lastFocusedElement = null;
  var isModalOpen = false;

  function safeSessionGet(key) {
    try { return window.sessionStorage.getItem(key); } catch (e) { return null; }
  }
  function safeSessionSet(key, val) {
    try { window.sessionStorage.setItem(key, val); } catch (e) { /* ignore */ }
  }

  function setMarqueeCopy(items) {
    document.querySelectorAll('[data-marquee-group]').forEach(function (group) {
      group.innerHTML = '';
      items.forEach(function (item) {
        var span = document.createElement('span');
        span.className = 'promo-marquee-item' + (item.mono ? ' mono' : '');
        var dot = document.createElement('span');
        dot.className = 'promo-marquee-dot';
        dot.setAttribute('aria-hidden', 'true');
        span.appendChild(dot);

        var textWrap = document.createElement('span');
        if (item.strike) {
          var s = document.createElement('s');
          s.className = 'promo-strike';
          s.textContent = item.strike;
          textWrap.appendChild(s);
          textWrap.appendChild(document.createTextNode(' ' + item.text));
        } else {
          textWrap.textContent = item.text;
        }
        span.appendChild(textWrap);
        group.appendChild(span);
      });
    });
  }

  var MARQUEE_SETS = {
    active: [
      { text: 'Bumper offer — Nextora POS' },
      { strike: '₹8,000', text: 'now ₹5,499', mono: true },
      { text: 'Save ₹2,501 (31% off)' },
      { text: '58mm thermal printer included' },
      { text: '2 thermal paper rolls included' },
      { text: '1-year software & support' },
    ],
    expired: [
      { text: 'Last chance — your ₹5,499 offer has expired' },
      { text: 'Reclaim one final 10-minute window' },
      { strike: '₹8,000', text: '₹5,499 package', mono: true },
      { text: '58mm thermal printer + 2 paper rolls included' },
    ],
    finalActive: [
      { text: 'Final offer window — Nextora POS' },
      { strike: '₹8,000', text: '₹5,499', mono: true },
      { text: 'Save ₹2,501 (31% off)' },
      { text: '58mm thermal printer included' },
      { text: '2 thermal paper rolls included' },
      { text: '1-year software & support' },
    ],
    finalEnded: [
      { text: 'Your final offer window has ended' },
      { text: 'Nextora POS — complete Android restaurant package' },
      { text: '58mm thermal printer + 2 paper rolls included' },
    ],
  };

  var lastMarqueeKey = '';

  function syncStickyHeights() {
    var ticker = document.getElementById('promo-ticker');
    var height = ticker && !ticker.hidden ? Math.ceil(ticker.getBoundingClientRect().height) : 0;
    document.documentElement.style.setProperty('--promo-bar-height', height + 'px');
  }

  function applyUI(snap) {
    var ticker = document.getElementById('promo-ticker');
    var modal = document.getElementById('bumper-offer-modal');
    var st = snap.campaign_state;

    // 1. Purchase completed — hide campaign chrome completely
    if (st === STATES.PURCHASE_COMPLETED) {
      if (ticker) ticker.hidden = true;
      closeOfferModal(true);
      stopInterval();
      syncStickyHeights();
      return;
    }

    if (ticker) {
      ticker.hidden = false;
      ticker.classList.toggle('is-active', st === STATES.OFFER_ACTIVE);
      ticker.classList.toggle('is-last-chance', st === STATES.OFFER_EXPIRED || st === STATES.LAST_CHANCE_POPUP);
      ticker.classList.toggle('is-final-active', st === STATES.FINAL_OFFER_ACTIVE);
      ticker.classList.toggle('is-final-expired', st === STATES.FINAL_OFFER_EXPIRED);
    }

    var isRunning = st === STATES.OFFER_ACTIVE || st === STATES.FINAL_OFFER_ACTIVE;
    var isFirstExpired = st === STATES.OFFER_EXPIRED || st === STATES.LAST_CHANCE_POPUP;
    var isFinalExpired = st === STATES.FINAL_OFFER_EXPIRED;

    // Update marquee copy only when state group changes (prevents layout jitter)
    var marqueeKey = isFinalExpired ? 'finalEnded' : isFirstExpired ? 'expired' : st === STATES.FINAL_OFFER_ACTIVE ? 'finalActive' : 'active';
    if (marqueeKey !== lastMarqueeKey) {
      lastMarqueeKey = marqueeKey;
      setMarqueeCopy(MARQUEE_SETS[marqueeKey]);
    }

    // Update synchronized countdown timers (ticker + modal share identical value)
    document.querySelectorAll('[data-offer-timer]').forEach(function (el) {
      el.textContent = snap.formatted;
    });

    document.querySelectorAll('[data-offer-timer-wrap]').forEach(function (el) {
      el.hidden = isFinalExpired;
    });

    document.querySelectorAll('[data-offer-status-label]').forEach(function (el) {
      if (st === STATES.FINAL_OFFER_ACTIVE) {
        el.textContent = el.closest('.offer-modal-card') ? 'Your final offer expires in' : 'Final offer ends in';
      } else if (isFirstExpired) {
        el.textContent = el.closest('.offer-modal-card') ? 'Initial window ended' : 'Last chance';
      } else {
        el.textContent = el.closest('.offer-modal-card') ? 'Offer reservation expires in' : 'Offer ends in';
      }
    });

    document.querySelectorAll('[data-offer-expired-msg]').forEach(function (el) {
      el.hidden = !isFinalExpired;
      if (isFinalExpired) {
        el.textContent = el.closest('.offer-modal-card')
          ? 'Your final offer window has ended'
          : 'Final offer ended';
      }
    });

    // Update ticker CTA text & visibility
    var tickerCta = document.querySelector('[data-open-offer-modal]');
    var tickerCtaLabel = document.querySelector('[data-ticker-cta-label]');
    if (tickerCta) {
      tickerCta.hidden = isFinalExpired;
    }
    if (tickerCtaLabel) {
      tickerCtaLabel.textContent = isFirstExpired ? 'Reclaim your offer' : 'Claim now';
    }

    // Update modal content for active vs last-chance vs final-active vs final-expired
    if (modal) {
      modal.classList.toggle('is-last-chance', isFirstExpired);
      modal.classList.toggle('is-final-active', st === STATES.FINAL_OFFER_ACTIVE);
      modal.classList.toggle('is-final-expired', isFinalExpired);

      var badgeEl = modal.querySelector('[data-offer-badge]');
      var titleEl = modal.querySelector('[data-offer-title]');
      var subEl = modal.querySelector('[data-offer-sub]');
      var descEl = modal.querySelector('[data-offer-desc]');
      var claimBtn = modal.querySelector('[data-claim-offer-cta]');
      var reclaimBtn = modal.querySelector('[data-reclaim-offer-cta]');
      var secondaryLink = modal.querySelector('[data-offer-secondary-link]');

      if (isFirstExpired) {
        if (badgeEl) badgeEl.textContent = 'Last chance recovery';
        if (titleEl) titleEl.textContent = 'Wait, your offer is almost gone';
        if (subEl) subEl.textContent = 'One last chance to get Nextora POS at ₹5,499.';
        if (descEl) descEl.textContent = 'Reclaim one final 10-minute reservation window to simplify billing, kitchen orders, inventory, and thermal printing.';
        if (claimBtn) claimBtn.hidden = true;
        if (reclaimBtn) reclaimBtn.hidden = false;
        if (secondaryLink) secondaryLink.textContent = 'Maybe later';
      } else if (st === STATES.FINAL_OFFER_ACTIVE) {
        if (badgeEl) badgeEl.textContent = 'Final offer window';
        if (titleEl) titleEl.textContent = 'Your last chance offer is active';
        if (subEl) subEl.textContent = 'Complete your order before the final 10-minute window ends.';
        if (descEl) descEl.textContent = 'Everything needed for your counter: Nextora POS app, 58mm thermal printer, 2 paper rolls, and 1-year support.';
        if (claimBtn) claimBtn.hidden = false;
        if (reclaimBtn) reclaimBtn.hidden = true;
        if (secondaryLink) secondaryLink.textContent = 'Explore the product first';
      } else if (isFinalExpired) {
        if (badgeEl) badgeEl.textContent = 'Window ended';
        if (titleEl) titleEl.textContent = 'Your final offer window has ended';
        if (subEl) subEl.textContent = 'The one-time extension has expired.';
        if (descEl) descEl.textContent = 'You can still view package details or contact support on WhatsApp for current pricing.';
        if (claimBtn) claimBtn.hidden = true;
        if (reclaimBtn) reclaimBtn.hidden = true;
        if (secondaryLink) secondaryLink.textContent = 'Close window';
      } else {
        if (badgeEl) badgeEl.textContent = 'Bumper offer';
        if (titleEl) titleEl.textContent = 'Your restaurant deserves smarter billing';
        if (subEl) subEl.textContent = 'Run billing, kitchen orders, inventory, and profit reports in one Android POS package.';
        if (descEl) descEl.textContent = 'Shipped with a 58mm thermal printer, two paper rolls, and one year of software and support.';
        if (claimBtn) claimBtn.hidden = false;
        if (reclaimBtn) reclaimBtn.hidden = true;
        if (secondaryLink) secondaryLink.textContent = 'Explore the product first';
      }
    }

    if (!isRunning) {
      stopInterval();
    }
    syncStickyHeights();
  }

  function stopInterval() {
    if (timerIntervalId !== null) {
      window.clearInterval(timerIntervalId);
      timerIntervalId = null;
    }
  }

  function ensureIntervalRunning() {
    var snap = controller.getSnapshot();
    var isRunning =
      snap.campaign_state === STATES.OFFER_ACTIVE ||
      snap.campaign_state === STATES.FINAL_OFFER_ACTIVE;

    if (!isRunning) {
      stopInterval();
      return;
    }
    if (timerIntervalId === null) {
      timerIntervalId = window.setInterval(runTick, 1000);
    }
  }

  function runTick() {
    var res = controller.tick();
    applyUI(res.snapshot);

    if (res.shouldAutoOpenLastChance) {
      var isLanding = window.location.pathname === '/' || window.location.pathname === '';
      var checkoutOpen = document.getElementById('checkout-modal')?.classList.contains('active');
      if (isLanding && !checkoutOpen) {
        openOfferModal();
      }
    }

    ensureIntervalRunning();
  }

  function openOfferModal() {
    var modal = document.getElementById('bumper-offer-modal');
    if (!modal || isModalOpen) return;

    var snap = controller.getSnapshot();
    if (snap.campaign_state === STATES.PURCHASE_COMPLETED) return;

    applyUI(snap);
    lastFocusedElement = document.activeElement;
    isModalOpen = true;
    modal.classList.add('active');
    modal.setAttribute('aria-hidden', 'false');
    document.body.style.overflow = 'hidden';

    var closeBtn = modal.querySelector('.offer-modal-close');
    if (closeBtn) {
      window.setTimeout(function () { closeBtn.focus(); }, 40);
    }
    safeSessionSet(CAMPAIGN_CONFIG.sessionSeenKey, '1');
  }

  function closeOfferModal(skipStateMark) {
    var modal = document.getElementById('bumper-offer-modal');
    if (!modal || !isModalOpen) return;

    isModalOpen = false;
    modal.classList.remove('active');
    modal.setAttribute('aria-hidden', 'true');
    document.body.style.overflow = '';

    if (!skipStateMark) {
      controller.markDismissed();
    }

    if (lastFocusedElement && typeof lastFocusedElement.focus === 'function') {
      lastFocusedElement.focus();
    }
  }

  function handleReclaimOffer() {
    var result = controller.reclaimOffer();
    applyUI(result.snapshot);
    ensureIntervalRunning();
    closeOfferModal(true);
  }

  function handleClaimOffer() {
    closeOfferModal(true);
    if (window.NextoraCheckout && typeof window.NextoraCheckout.open === 'function') {
      window.NextoraCheckout.open();
      return;
    }
    var buyBtn = document.querySelector('.btn-buy-now');
    if (buyBtn) buyBtn.click();
  }

  function bindEvents() {
    var modal = document.getElementById('bumper-offer-modal');

    document.querySelectorAll('[data-open-offer-modal]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        openOfferModal();
      });
    });

    document.querySelectorAll('[data-close-offer-modal]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        closeOfferModal(false);
      });
    });

    document.querySelectorAll('[data-reclaim-offer-cta]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        handleReclaimOffer();
      });
    });

    document.querySelectorAll('[data-claim-offer-cta]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        handleClaimOffer();
      });
    });

    if (modal) {
      modal.addEventListener('click', function (e) {
        if (e.target === modal) {
          closeOfferModal(false);
        }
      });
    }

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && isModalOpen) {
        closeOfferModal(false);
      }
    });

    // Cross-tab synchronization
    window.addEventListener('storage', function (e) {
      if (e.key === CAMPAIGN_CONFIG.storageKey) {
        var snap = controller.getSnapshot();
        applyUI(snap);
        ensureIntervalRunning();
      }
    });

    // Tab suspension / return recovery
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) {
        runTick();
      }
    });

    window.addEventListener('resize', syncStickyHeights);

    window.addEventListener('pagehide', function () {
      stopInterval();
      if (autoOpenTimerId !== null) {
        window.clearTimeout(autoOpenTimerId);
        autoOpenTimerId = null;
      }
    });
  }

  function maybeAutoOpenOnFirstVisit() {
    var isLandingPage = window.location.pathname === '/' || window.location.pathname === '';
    if (!isLandingPage) return;

    var snap = controller.getSnapshot();
    if (snap.campaign_state === STATES.PURCHASE_COMPLETED) return;
    if (snap.campaign_state === STATES.FINAL_OFFER_EXPIRED) return;

    if (snap.campaign_state === STATES.LAST_CHANCE_POPUP) {
      openOfferModal();
      return;
    }

    if (snap.campaign_state === STATES.OFFER_ACTIVE) {
      if (safeSessionGet(CAMPAIGN_CONFIG.sessionSeenKey)) return;
      autoOpenTimerId = window.setTimeout(function () {
        var checkoutModal = document.getElementById('checkout-modal');
        if (checkoutModal && checkoutModal.classList.contains('active')) return;
        openOfferModal();
      }, CAMPAIGN_CONFIG.firstVisitDelayMs);
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    runTick();
    bindEvents();
    maybeAutoOpenOnFirstVisit();
  });

  window.NextoraOfferCampaign = {
    STATES: STATES,
    config: CAMPAIGN_CONFIG,
    open: openOfferModal,
    close: function () { closeOfferModal(false); },
    reclaim: handleReclaimOffer,
    claim: handleClaimOffer,
    markPurchased: function () {
      var snap = controller.markPurchased();
      applyUI(snap);
      return snap;
    },
    getState: function () {
      return controller.getSnapshot();
    },
  };
})(typeof window !== 'undefined' ? window : globalThis);
