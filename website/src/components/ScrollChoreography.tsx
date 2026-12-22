import { useEffect, useRef } from "react";
import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";

gsap.registerPlugin(ScrollTrigger);

/** Attaches calm editorial scroll-linked reveals to `[data-reveal]` sections. */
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
          { opacity: 0, y: 20 },
          {
            opacity: 1,
            y: 0,
            duration: 0.65,
            ease: "power3.out",
            clearProps: "transform",
            scrollTrigger: {
              trigger: el,
              start: "top 88%",
              once: true,
            },
          }
        );
      }

      const heroItems = gsap.utils.toArray<HTMLElement>("[data-hero-stagger]");
      if (heroItems.length) {
        // Keep hero content opaque at first paint for instant LCP and zero flash.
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
