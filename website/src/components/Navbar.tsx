import { useCallback, useEffect, useRef, useState } from "react";
import { Menu, Star, X } from "lucide-react";

const NAV_LINKS: Array<{ href: string; label: string; secondary?: boolean }> = [
  { href: "/", label: "Home" },
  { href: "/benchmarks", label: "Benchmarks" },
  { href: "/setup", label: "Setup" },
  { href: "/docs", label: "Docs" },
  { href: "/how-it-works", label: "How It Works", secondary: true },
];

export default function Navbar() {
  const [scrolled, setScrolled] = useState(false);
  const [heroCtaVisible, setHeroCtaVisible] = useState(true);
  const [hasHeroCta, setHasHeroCta] = useState(true);
  const [menuOpen, setMenuOpen] = useState(false);
  const [xrayOn, setXrayOn] = useState(false);
  const [pathname, setPathname] = useState("/");
  const [markPulse, setMarkPulse] = useState(false);

  const menuBtnRef = useRef<HTMLButtonElement | null>(null);
  const pulseTimerRef = useRef<number | null>(null);
  const logoClicksRef = useRef<{ count: number; ts: number }>({ count: 0, ts: 0 });
  const keyChordRef = useRef<{ lastKey: string; ts: number }>({ lastKey: "", ts: 0 });

  const toggleXray = useCallback(() => {
    setXrayOn((prev) => {
      const next = !prev;
      if (next) {
        document.documentElement.setAttribute("data-og-xray", "1");
      } else {
        document.documentElement.removeAttribute("data-og-xray");
      }
      return next;
    });
  }, []);

  useEffect(() => {
    let io: IntersectionObserver | null = null;

    const observeHeroCta = () => {
      if (io) {
        io.disconnect();
        io = null;
      }
      const cta = document.getElementById("hero-primary-cta");
      if (!cta) {
        setHasHeroCta(false);
        setHeroCtaVisible(false);
        return;
      }
      setHasHeroCta(true);
      const rect = cta.getBoundingClientRect();
      setHeroCtaVisible(rect.bottom > 64 && rect.top < window.innerHeight);

      io = new IntersectionObserver(
        (entries) => {
          const visible = entries.some((entry) => entry.isIntersecting);
          setHeroCtaVisible(visible);
        },
        { threshold: 0.1, rootMargin: "-64px 0px 0px 0px" }
      );
      io.observe(cta);
    };

    const onScroll = () => setScrolled(window.scrollY > 28);
    const syncPath = () => {
      setPathname(window.location.pathname || "/");
      setMenuOpen(false);
      onScroll();
      observeHeroCta();
    };
    syncPath();
    window.addEventListener("scroll", onScroll, { passive: true });
    document.addEventListener("astro:page-load", syncPath);
    return () => {
      if (io) io.disconnect();
      window.removeEventListener("scroll", onScroll);
      document.removeEventListener("astro:page-load", syncPath);
    };
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (menuOpen) {
          setMenuOpen(false);
          menuBtnRef.current?.focus();
          return;
        }
        if (xrayOn) {
          setXrayOn(false);
          document.documentElement.removeAttribute("data-og-xray");
        }
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      const now = Date.now();
      const k = e.key.toLowerCase();
      if (k === "x" && keyChordRef.current.lastKey === "g" && now - keyChordRef.current.ts < 800) {
        toggleXray();
        keyChordRef.current = { lastKey: "", ts: 0 };
        return;
      }
      keyChordRef.current = { lastKey: k, ts: now };
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuOpen, xrayOn, toggleXray]);

  useEffect(() => {
    return () => {
      if (pulseTimerRef.current !== null) window.clearTimeout(pulseTimerRef.current);
    };
  }, []);

  const triggerMarkPulse = () => {
    if (typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    if (pulseTimerRef.current !== null) window.clearTimeout(pulseTimerRef.current);
    setMarkPulse(false);
    window.requestAnimationFrame(() => {
      setMarkPulse(true);
      pulseTimerRef.current = window.setTimeout(() => setMarkPulse(false), 780);
    });
  };

  const handleLogoClick = (e: React.MouseEvent<HTMLAnchorElement>) => {
    const now = Date.now();
    if (now - logoClicksRef.current.ts < 650) {
      logoClicksRef.current.count += 1;
    } else {
      logoClicksRef.current.count = 1;
    }
    logoClicksRef.current.ts = now;
    if (logoClicksRef.current.count >= 3) {
      e.preventDefault();
      logoClicksRef.current.count = 0;
      triggerMarkPulse();
      toggleXray();
    }
  };

  const isActive = (href: string) => {
    if (href === "/") return pathname === "/";
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  const showHeaderCta = !hasHeroCta || !heroCtaVisible;

  return (
    <>
      <header
        style={{
          position: "fixed",
          top: 0,
          left: 0,
          right: 0,
          zIndex: 50,
          height: "var(--header-h)",
          backgroundColor: scrolled || menuOpen ? "rgba(4, 6, 14, 0.78)" : "transparent",
          backdropFilter: scrolled || menuOpen ? "blur(12px)" : "none",
          WebkitBackdropFilter: scrolled || menuOpen ? "blur(12px)" : "none",
          borderBottom: scrolled || menuOpen ? "1px solid var(--border)" : "1px solid transparent",
          transition:
            "background-color var(--dur-standard) var(--ease-standard), border-color var(--dur-standard) var(--ease-standard)",
        }}
      >
        <div className="og-container og-nav-bar">
          <a
            href="/"
            aria-label="OntoGraph home"
            onClick={handleLogoClick}
            onMouseEnter={triggerMarkPulse}
            onFocus={triggerMarkPulse}
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: "0.55rem",
              textDecoration: "none",
              fontWeight: 600,
              fontSize: "0.98rem",
              letterSpacing: "-0.025em",
              minHeight: "40px",
              justifySelf: "start",
            }}
          >
            <svg
              width="24"
              height="24"
              viewBox="0 0 28 28"
              fill="none"
              aria-hidden="true"
              className={markPulse ? "og-mark-active" : undefined}
            >
              <path d="M21.4 9.2A9.2 9.2 0 1 0 22.8 16.3" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
              <path
                className="og-mark-edge"
                d="M9.6 17.6L13.8 10.2L18.8 16.4"
                stroke="var(--signal-text)"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <path
                className="og-mark-chord"
                d="M9.6 17.6L18.8 16.4"
                stroke="var(--structure)"
                strokeOpacity="0.55"
                strokeWidth="1.1"
                strokeLinecap="round"
                strokeDasharray="1.6 2.1"
              />
              <circle cx="9.6" cy="17.6" r="2" fill="currentColor" />
              <circle cx="13.8" cy="10.2" r="2" fill="currentColor" />
              <circle
                className="og-mark-halo"
                cx="18.8"
                cy="16.4"
                r="3.6"
                fill="var(--signal)"
                fillOpacity="0.26"
              />
              <circle cx="18.8" cy="16.4" r="2.2" fill="var(--signal)" />
              <circle cx="18.8" cy="16.4" r="0.85" fill="#ffffff" />
            </svg>
            <span>OntoGraph</span>
          </a>

          <nav
            aria-label="Primary"
            className="hidden md:flex"
            style={{ alignItems: "center", gap: "1.65rem", justifySelf: "center" }}
          >
            {NAV_LINKS.map((item) => {
              const active = isActive(item.href);
              const restColor = active
                ? "var(--text)"
                : item.secondary
                  ? "var(--text-muted)"
                  : "var(--text-secondary)";
              return (
                <a
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  style={{
                    position: "relative",
                    display: "inline-flex",
                    alignItems: "center",
                    minHeight: "36px",
                    fontSize: item.secondary ? "0.84rem" : "0.875rem",
                    color: restColor,
                    fontWeight: active ? 500 : 400,
                    textDecoration: "none",
                    textShadow: "0 1px 12px rgba(4, 6, 13, 0.88)",
                    paddingLeft: item.secondary ? "0.95rem" : "0",
                    borderLeft: item.secondary ? "1px solid var(--border)" : "none",
                    transition: "color var(--dur-feedback) var(--ease-standard)",
                    whiteSpace: "nowrap",
                  }}
                  onMouseEnter={(e) => {
                    e.currentTarget.style.color = "var(--text)";
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.style.color = restColor;
                  }}
                >
                  <span>{item.label}</span>
                  {active && (
                    <span
                      aria-hidden="true"
                      style={{
                        position: "absolute",
                        left: item.secondary ? "0.95rem" : "0",
                        right: 0,
                        bottom: "2px",
                        height: "1.5px",
                        backgroundColor: "var(--signal)",
                      }}
                    />
                  )}
                </a>
              );
            })}
          </nav>

          <div
            className="hidden md:flex"
            style={{ alignItems: "center", gap: "0.5rem", justifySelf: "end" }}
          >
            <a
              href="https://github.com/itslokeshx/OntoGraph"
              target="_blank"
              rel="noreferrer"
              className="og-btn og-btn-github og-btn-sm"
              style={{ gap: "0.42rem", whiteSpace: "nowrap" }}
            >
              <Star size={14} aria-hidden="true" style={{ color: "#dce8ff", fill: "rgba(220, 232, 255, 0.22)" }} />
              <span>Star on GitHub</span>
            </a>
            <div
              className={showHeaderCta ? "og-nav-cta-slot is-visible" : "og-nav-cta-slot"}
              aria-hidden={!showHeaderCta}
            >
              <a
                href="/setup"
                tabIndex={showHeaderCta ? 0 : -1}
                className="og-btn og-btn-primary og-btn-sm"
                style={{ whiteSpace: "nowrap" }}
              >
                Get started
              </a>
            </div>
          </div>

          <button
            ref={menuBtnRef}
            type="button"
            className="flex md:hidden"
            onClick={() => setMenuOpen((v) => !v)}
            aria-label={menuOpen ? "Close menu" : "Open menu"}
            aria-expanded={menuOpen}
            style={{
              width: "40px",
              height: "40px",
              borderRadius: "var(--radius-pill)",
              border: "1px solid var(--border)",
              background: "transparent",
              color: "var(--text)",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
              justifySelf: "end",
            }}
          >
            {menuOpen ? <X size={18} aria-hidden="true" /> : <Menu size={18} aria-hidden="true" />}
          </button>
        </div>

        {menuOpen && (
          <div
            className="md:hidden"
            style={{
              backgroundColor: "rgba(4, 6, 14, 0.94)",
              backdropFilter: "blur(16px)",
              WebkitBackdropFilter: "blur(16px)",
              borderBottom: "1px solid var(--border)",
              padding: "0.75rem 1.1rem 1.25rem",
            }}
          >
            <nav
              aria-label="Mobile"
              style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}
            >
              {NAV_LINKS.map((item) => {
                const active = isActive(item.href);
                return (
                  <a
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    onClick={() => setMenuOpen(false)}
                    style={{
                      minHeight: "44px",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      color: active ? "var(--text)" : item.secondary ? "var(--text-muted)" : "var(--text-secondary)",
                      fontWeight: active ? 500 : 400,
                      textDecoration: "none",
                      borderBottom: "1px solid var(--border)",
                    }}
                  >
                    <span>{item.label}</span>
                    {active && (
                      <span
                        aria-hidden="true"
                        style={{
                          width: "6px",
                          height: "6px",
                          borderRadius: "999px",
                          backgroundColor: "var(--signal)",
                        }}
                      />
                    )}
                  </a>
                );
              })}
              <a
                href="https://github.com/itslokeshx/OntoGraph"
                target="_blank"
                rel="noreferrer"
                onClick={() => setMenuOpen(false)}
                style={{
                  minHeight: "44px",
                  display: "flex",
                  alignItems: "center",
                  gap: "0.45rem",
                  color: "var(--text-secondary)",
                  textDecoration: "none",
                  borderBottom: "1px solid var(--border)",
                }}
              >
                <Star size={14} aria-hidden="true" style={{ color: "#dce8ff", fill: "rgba(220, 232, 255, 0.22)" }} />
                <span>Star on GitHub</span>
              </a>
              <a
                href="/setup"
                onClick={() => setMenuOpen(false)}
                className="og-btn og-btn-primary"
                style={{ marginTop: "0.75rem" }}
              >
                Get started
              </a>
            </nav>
          </div>
        )}
      </header>

      {xrayOn && (
        <div
          role="status"
          aria-live="polite"
          className="font-mono"
          style={{
            position: "fixed",
            right: "1rem",
            bottom: "1rem",
            zIndex: 70,
            display: "inline-flex",
            alignItems: "center",
            gap: "0.6rem",
            padding: "0.48rem 0.8rem",
            borderRadius: "8px",
            backgroundColor: "rgba(6, 12, 26, 0.94)",
            border: "1px solid rgba(100, 184, 255, 0.44)",
            color: "var(--signal-text)",
            fontSize: "0.72rem",
          }}
        >
          <span>GRAPH X-RAY · 0 external calls · Pure-NumPy CPU</span>
          <button
            type="button"
            onClick={toggleXray}
            style={{
              background: "transparent",
              border: "none",
              color: "var(--text)",
              fontFamily: "var(--font-mono)",
              fontSize: "0.7rem",
              cursor: "pointer",
              padding: "0 0.2rem",
              textDecoration: "underline",
            }}
          >
            Exit
          </button>
        </div>
      )}

      <style>{`
        .og-nav-bar {
          height: 100%;
          display: grid;
          grid-template-columns: 1fr auto 1fr;
          align-items: center;
          gap: 1rem;
        }
        .og-nav-cta-slot {
          display: inline-flex;
          overflow: hidden;
          max-width: 0;
          opacity: 0;
          transform: translateX(6px);
          pointer-events: none;
          transition:
            max-width 200ms cubic-bezier(0.22, 1, 0.36, 1),
            opacity 160ms cubic-bezier(0.22, 1, 0.36, 1),
            transform 200ms cubic-bezier(0.22, 1, 0.36, 1);
        }
        .og-nav-cta-slot.is-visible {
          max-width: 132px;
          opacity: 1;
          transform: translateX(0);
          pointer-events: auto;
        }
        @media (max-width: 767px) {
          .og-nav-bar {
            grid-template-columns: 1fr auto;
          }
        }
        @keyframes ogMarkTrace {
          0% {
            stroke-dashoffset: 22;
            stroke: #ffffff;
          }
          65% {
            stroke-dashoffset: 0;
            stroke: #64b8ff;
          }
          100% {
            stroke-dashoffset: 0;
            stroke: var(--signal-text);
          }
        }
        @keyframes ogMarkHalo {
          0% {
            fill-opacity: 0.26;
          }
          50% {
            fill-opacity: 0.62;
          }
          100% {
            fill-opacity: 0.26;
          }
        }
        .og-mark-active .og-mark-edge {
          stroke-dasharray: 22;
          animation: ogMarkTrace 720ms cubic-bezier(0.22, 1, 0.36, 1) forwards;
        }
        .og-mark-active .og-mark-halo {
          animation: ogMarkHalo 720ms cubic-bezier(0.22, 1, 0.36, 1) forwards;
        }
      `}</style>
    </>
  );
}
