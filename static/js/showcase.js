/* ==========================================================================
   NEXTORA POS — AUTOMATIC PRODUCT SHOWCASE VIDEO (GSAP TIMELINE)
   Sequence: Mobile Dashboard -> Billing -> Expense & Profit -> Sales Reports -> KOT -> Repeat
   (Inventory tab remains clickable with its illustrative preview, skipped in autoplay)
   ========================================================================== */

document.addEventListener('DOMContentLoaded', () => {
  const modules = window.NEXTORA_SHOWCASE_MODULES || [];
  const section = document.getElementById('showcase');
  if (!section || !modules.length) return;

  const tabs = Array.from(section.querySelectorAll('.showcase-tab-btn'));
  const panel = document.getElementById('showcase-stage-panel');
  const badgeEl = document.getElementById('sc-badge');
  const headingEl = document.getElementById('sc-heading');
  const descEl = document.getElementById('sc-desc');
  const featuresEl = document.getElementById('sc-features');
  const mediaLayers = Array.from(section.querySelectorAll('.sc-media-layer'));

  const playbackPill = document.getElementById('sc-playback-pill');
  const playbackLabel = document.getElementById('sc-playback-label');

  const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const hasGSAP = typeof window.gsap !== 'undefined';

  // Autoplay sequence: only verified original screenshots (excludes illustrative inventory)
  const autoplayModules = modules.filter((m) => m.inAutoplay);
  const HOLD_SEC = 3;
  const FADE_SEC = 0.48;

  let activeModuleId = modules[0].id;
  let resumeTimer = null;
  let isVisible = false;
  let masterTl = null;
  let manualTl = null;

  function setPlaybackStatus(state) {
    if (!playbackPill || !playbackLabel) return;
    playbackPill.classList.toggle('is-paused', state !== 'playing');
    playbackLabel.textContent = state === 'playing' ? 'Playing' : 'Paused';
  }

  function renderFeatures(items) {
    featuresEl.innerHTML = items
      .map(
        (text) => `
      <li class="showcase-feature-item">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><polyline points="20 6 9 17 4 12"/></svg>
        <span>${text}</span>
      </li>`
      )
      .join('');
  }

  function syncTabAndText(mod, animateText = true) {
    activeModuleId = mod.id;

    tabs.forEach((tab) => {
      const isActive = tab.dataset.showcase === mod.id;
      tab.classList.toggle('active', isActive);
      tab.setAttribute('aria-selected', isActive ? 'true' : 'false');
      tab.setAttribute('tabindex', isActive ? '0' : '-1');
      if (isActive && panel) {
        panel.setAttribute('aria-labelledby', tab.id);
      }
    });

    if (!hasGSAP || prefersReducedMotion || !animateText) {
      badgeEl.textContent = mod.badge;
      headingEl.textContent = mod.heading;
      descEl.textContent = mod.description;
      renderFeatures(mod.features);
      return;
    }

    const textGroup = [badgeEl, headingEl, descEl, featuresEl];
    gsap.killTweensOf(textGroup);
    gsap.to(textGroup, {
      opacity: 0,
      y: -6,
      duration: 0.18,
      ease: 'power2.in',
      onComplete: () => {
        badgeEl.textContent = mod.badge;
        headingEl.textContent = mod.heading;
        descEl.textContent = mod.description;
        renderFeatures(mod.features);

        gsap.fromTo(
          [badgeEl, headingEl, descEl],
          { opacity: 0, y: 8 },
          { opacity: 1, y: 0, stagger: 0.04, duration: 0.3, ease: 'power2.out', clearProps: 'transform' }
        );
        gsap.fromTo(
          featuresEl,
          { opacity: 0, y: 8 },
          { opacity: 1, y: 0, duration: 0.3, ease: 'power2.out', clearProps: 'transform' }
        );
      },
    });
  }

  function getLayer(id) {
    return mediaLayers.find((el) => el.dataset.scMedia === id);
  }

  // Static fallback for reduced motion or missing GSAP
  if (prefersReducedMotion || !hasGSAP) {
    setPlaybackStatus('paused');
    tabs.forEach((tab) => {
      tab.addEventListener('click', () => {
        const mod = modules.find((m) => m.id === tab.dataset.showcase);
        if (!mod) return;
        syncTabAndText(mod, false);
        mediaLayers.forEach((l) => l.classList.toggle('active', l.dataset.scMedia === mod.id));
      });
    });
    return;
  }

  // Prepare overlapping media layers for seamless zero-blank crossfades
  function resetLayersTo(id) {
    mediaLayers.forEach((layer) => {
      const match = layer.dataset.scMedia === id;
      layer.classList.toggle('active', match);
      gsap.set(layer, {
        visibility: 'visible',
        opacity: match ? 1 : 0,
        zIndex: match ? 2 : 1,
      });
    });
  }

  function buildAutoplayTimeline() {
    if (masterTl) {
      masterTl.kill();
    }
    resetLayersTo(autoplayModules[0].id);
    syncTabAndText(autoplayModules[0], false);

    masterTl = gsap.timeline({
      repeat: -1,
      paused: true,
    });

    autoplayModules.forEach((currMod, idx) => {
      const nextMod = autoplayModules[(idx + 1) % autoplayModules.length];
      const currLayer = getLayer(currMod.id);
      const nextLayer = getLayer(nextMod.id);

      // Hold current scene for 3s
      masterTl.to({}, { duration: HOLD_SEC });

      // Crossfade to next scene
      masterTl.add(() => {
        syncTabAndText(nextMod, true);
      });
      masterTl.set(nextLayer, { zIndex: 3, opacity: 0 });
      masterTl.set(currLayer, { zIndex: 2 });
      masterTl.to(nextLayer, { opacity: 1, duration: FADE_SEC, ease: 'power2.inOut' });
      masterTl.to(currLayer, { opacity: 0, duration: FADE_SEC, ease: 'power2.inOut' }, '<');
      masterTl.set(currLayer, { zIndex: 1 });
      masterTl.set(nextLayer, { zIndex: 2 });
    });
  }

  function showManualModule(targetId) {
    const mod = modules.find((m) => m.id === targetId);
    if (!mod) return;

    if (masterTl) masterTl.pause();
    if (resumeTimer) clearTimeout(resumeTimer);
    setPlaybackStatus('paused');

    if (targetId !== activeModuleId) {
      const prevLayer = getLayer(activeModuleId);
      const nextLayer = getLayer(targetId);

      syncTabAndText(mod, true);

      if (manualTl) manualTl.kill();
      manualTl = gsap.timeline();
      if (nextLayer) {
        manualTl.set(nextLayer, { zIndex: 3, opacity: 0, visibility: 'visible' });
        manualTl.to(nextLayer, { opacity: 1, duration: 0.35, ease: 'power2.inOut' });
      }
      if (prevLayer && prevLayer !== nextLayer) {
        manualTl.to(prevLayer, { opacity: 0, duration: 0.35, ease: 'power2.inOut' }, '<');
        manualTl.set(prevLayer, { zIndex: 1 });
      }
      if (nextLayer) {
        manualTl.set(nextLayer, { zIndex: 2 });
      }
    }

    // Resume automatic playback after 5 seconds of inactivity
    resumeTimer = setTimeout(() => {
      resumeTimer = null;
      if (!isVisible) return;
      buildAutoplayTimeline();
      masterTl.play();
      setPlaybackStatus('playing');
    }, 5000);
  }

  // Initialize continuous timeline
  buildAutoplayTimeline();

  // Optional manual tab interaction + keyboard navigation
  tabs.forEach((tab, idx) => {
    tab.addEventListener('click', () => showManualModule(tab.dataset.showcase));
    tab.addEventListener('keydown', (e) => {
      let targetIdx = null;
      if (e.key === 'ArrowRight') targetIdx = (idx + 1) % tabs.length;
      else if (e.key === 'ArrowLeft') targetIdx = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === 'Home') targetIdx = 0;
      else if (e.key === 'End') targetIdx = tabs.length - 1;

      if (targetIdx !== null) {
        e.preventDefault();
        tabs[targetIdx].focus();
        showManualModule(tabs[targetIdx].dataset.showcase);
      }
    });
  });

  // Viewport visibility lifecycle: auto-start when visible, pause when offscreen
  let observer = null;
  if ('IntersectionObserver' in window) {
    observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          isVisible = entry.isIntersecting;
          if (isVisible) {
            if (!resumeTimer && masterTl) {
              masterTl.play();
              setPlaybackStatus('playing');
            }
          } else {
            if (masterTl) masterTl.pause();
            setPlaybackStatus('paused');
          }
        });
      },
      { threshold: 0.2 }
    );
    observer.observe(section);
  } else {
    isVisible = true;
    masterTl.play();
    setPlaybackStatus('playing');
  }

  // Clean up timelines & observers
  window.addEventListener(
    'pagehide',
    () => {
      if (resumeTimer) clearTimeout(resumeTimer);
      if (observer) observer.disconnect();
      if (masterTl) masterTl.kill();
      if (manualTl) manualTl.kill();
    },
    { once: true }
  );
});
