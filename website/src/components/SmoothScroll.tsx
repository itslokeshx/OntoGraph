import { useEffect } from "react";
import Lenis from "lenis";
import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";

gsap.registerPlugin(ScrollTrigger);

/**
 * Symmetric, stutter-free smooth scrolling in BOTH directions (top->bottom and bottom->top).
 * Uses Lenis directly on rAF (no competing GSAP lagSmoothing stalls) and lets scroll pass
 * cleanly over non-vertically-scrollable `<pre>` / `<code>` blocks.
 */
export default function SmoothScroll() {
  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (mq.matches) return;

    const lenis = new Lenis({
      autoRaf: false,
      lerp: 0.14,
      wheelMultiplier: 1.0,
      touchMultiplier: 1.0,
      smoothWheel: true,
      syncTouch: false,
      // Only let nested containers capture wheel if they ACTUALLY scroll vertically.
      prevent: (node) => {
        if (!(node instanceof HTMLElement)) return false;
        const scroller = node.closest("pre, [data-scroll-lock]");
        if (!scroller) return false;
        return scroller.scrollHeight > scroller.clientHeight + 2;
      },
    });

    lenis.on("scroll", () => {
      ScrollTrigger.update();
    });

    let raf = 0;
    const rafLoop = (time: number) => {
      lenis.raf(time);
      raf = window.requestAnimationFrame(rafLoop);
    };
    raf = window.requestAnimationFrame(rafLoop);

    const onClick = (e: MouseEvent) => {
      const target = (e.target as HTMLElement | null)?.closest('a[href^="#"], a[href^="/#"]');
      if (!target) return;
      const href = target.getAttribute("href");
      if (!href) return;
      if (href.startsWith("/#") && window.location.pathname !== "/") return;
      const id = href.replace(/^\/?#/, "");
      if (!id) return;
      const el = document.getElementById(id);
      if (!el) return;
      e.preventDefault();
      lenis.scrollTo(el, { offset: -72, duration: 0.72 });
      history.replaceState(null, "", `#${id}`);
    };
    document.addEventListener("click", onClick);

    // Subtle magnetic pull on `.og-magnetic` buttons (zero React re-renders).
    const magnetics = Array.from(document.querySelectorAll<HTMLElement>(".og-magnetic"));
    const cleanups: Array<() => void> = [];
    for (const btn of magnetics) {
      const onMove = (e: PointerEvent) => {
        if (e.pointerType === "touch") return;
        const r = btn.getBoundingClientRect();
        const dx = ((e.clientX - r.left) / r.width - 0.5) * 6;
        const dy = ((e.clientY - r.top) / r.height - 0.5) * 4;
        btn.style.transform = `translate3d(${dx.toFixed(1)}px, ${dy.toFixed(1)}px, 0)`;
      };
      const onLeave = () => {
        btn.style.transform = "";
      };
      btn.addEventListener("pointermove", onMove);
      btn.addEventListener("pointerleave", onLeave);
      cleanups.push(() => {
        btn.removeEventListener("pointermove", onMove);
        btn.removeEventListener("pointerleave", onLeave);
      });
    }

    return () => {
      window.cancelAnimationFrame(raf);
      document.removeEventListener("click", onClick);
      for (const fn of cleanups) fn();
      lenis.destroy();
    };
  }, []);

  return null;
}
