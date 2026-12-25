/* ==========================================================================
   NEXTORA POS — CALM MOTION SYSTEM
   One easing curve, restrained entrances, zero idle loops or parallax.
   Respects prefers-reduced-motion.
   ========================================================================== */

document.addEventListener('DOMContentLoaded', () => {
  if (typeof window.gsap === 'undefined') {
    return;
  }

  if (typeof window.ScrollTrigger !== 'undefined') {
    gsap.registerPlugin(ScrollTrigger);
  }

  const mm = gsap.matchMedia();

  mm.add('(prefers-reduced-motion: no-preference)', () => {
    const ctx = gsap.context(() => {
      // Single calm entrance on load for the hero
      const heroTl = gsap.timeline({
        defaults: { ease: 'power2.out', duration: 0.45 },
        delay: 0.04,
      });

      heroTl
        .from('.hero-eyebrow, .hero-title-line, .hero-subtitle', {
          y: 10,
          opacity: 0,
          stagger: 0.05,
          clearProps: 'opacity,transform',
        })
        .from(
          '.hero-highlights-grid, .hero-pricing-summary, .hero-cta-group',
          {
            y: 8,
            opacity: 0,
            stagger: 0.05,
            duration: 0.38,
            clearProps: 'opacity,transform',
          },
          '-=0.25'
        )
        .from(
          '.hero-visual-stage',
          {
            y: 12,
            opacity: 0,
            duration: 0.5,
            clearProps: 'opacity,transform',
          },
          0.08
        );

      if (typeof window.ScrollTrigger === 'undefined') return;

      // Subtle section reveals (no bounce, no flying cards)
      const revealGroups = [
        '.section-header',
        '.facts-strip',
        '.use-cases-grid',
        '.features-grid',
        '.process-steps-grid',
        '.showcase-stage-card',
        '.billing-showcase-card',
        '.benefits-grid',
        '.bundle-products-grid',
        '.bundle-support-card',
        '.pricing-card-wrapper',
        '.faq-accordion-container',
        '.final-cta-inner',
      ];

      revealGroups.forEach((selector) => {
        gsap.utils.toArray(selector).forEach((el) => {
          gsap.from(el, {
            y: 10,
            opacity: 0,
            duration: 0.42,
            ease: 'power2.out',
            clearProps: 'opacity,transform',
            scrollTrigger: {
              trigger: el,
              start: 'top 96%',
              once: true,
            },
          });
        });
      });
    });

    window.addEventListener('pagehide', () => ctx.revert(), { once: true });

    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(() => {
        if (typeof window.ScrollTrigger !== 'undefined') {
          ScrollTrigger.refresh();
        }
      });
    }
  });
});
