import { useEffect, useRef } from "react";
import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";

gsap.registerPlugin(ScrollTrigger);

/**
 * Lightweight scroll choreography using GPU transform-only motion (no opacity/layout thrash
 * when scrolling back up from bottom to top).
 */
export default function ScrollChoreography() {
  const ranRef = useRef(false);

  useEffect(() => {
    if (ranRef.current) return;
    ranRef.current = true;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (mq.matches) return;

    const ctx = gsap.context(() => {
      const targets = gsap.utils.toArray<HTMLElement>("[data-reveal]");
      for (const el of targets) {
        gsap.fromTo(
          el,
          { y: 18 },
          {
            y: 0,
            duration: 0.55,
            ease: "power2.out",
            clearProps: "transform",
            scrollTrigger: {
              trigger: el,
              start: "top 92%",
              once: true,
            },
          }
        );
      }

      const heroItems = gsap.utils.toArray<HTMLElement>("[data-hero-stagger]");
      if (heroItems.length) {
        gsap.fromTo(
          heroItems,
          { y: 10 },
          {
            y: 0,
            duration: 0.42,
            stagger: 0.045,
            ease: "power2.out",
            clearProps: "transform",
          }
        );
      }
    });

    return () => ctx.revert();
  }, []);

  return null;
}
