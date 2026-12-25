/* ==========================================================================
   NEXTORA POS — AUTOMATIC MOBILE BILLING WORKFLOW DEMO
   Smooth crossfades only, paused when offscreen or reduced-motion.
   ========================================================================== */

document.addEventListener('DOMContentLoaded', () => {
  const section = document.getElementById('demo');
  const screen = document.getElementById('bw-phone-screen');
  if (!section || !screen) return;

  const slides = Array.from(screen.querySelectorAll('.bw-screen-slide'));
  if (slides.length < 2) return;

  const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (prefersReducedMotion || typeof window.gsap === 'undefined') {
    slides.forEach((s, i) => {
      s.classList.toggle('active', i === 0);
    });
    return;
  }

  const HOLD_DURATIONS = [1.8, 1.6, 1.8, 1.8, 1.6, 2.4];
  const FADE_DURATION = 0.35;

  slides.forEach((slide, idx) => {
    slide.style.visibility = 'visible';
    slide.style.opacity = idx === 0 ? '1' : '0';
    slide.style.zIndex = idx === 0 ? '2' : '1';
  });

  const demoTl = gsap.timeline({
    repeat: -1,
    paused: true,
  });

  slides.forEach((currentSlide, i) => {
    const nextIndex = (i + 1) % slides.length;
    const nextSlide = slides[nextIndex];
    const hold = HOLD_DURATIONS[i] || 1.8;

    demoTl.to({}, { duration: hold });
    demoTl.set(nextSlide, { zIndex: 3, opacity: 0 });
    demoTl.set(currentSlide, { zIndex: 2 });
    demoTl
      .to(nextSlide, { opacity: 1, duration: FADE_DURATION, ease: 'power2.inOut' }, '>')
      .to(currentSlide, { opacity: 0, duration: FADE_DURATION, ease: 'power2.inOut' }, '<')
      .set(currentSlide, { zIndex: 1 })
      .set(nextSlide, { zIndex: 2 });
  });

  let observer = null;
  if ('IntersectionObserver' in window) {
    observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            demoTl.play();
          } else {
            demoTl.pause();
          }
        });
      },
      { threshold: 0.2 }
    );
    observer.observe(section);
  } else {
    demoTl.play();
  }

  window.addEventListener(
    'pagehide',
    () => {
      if (observer) observer.disconnect();
      demoTl.kill();
    },
    { once: true }
  );
});
