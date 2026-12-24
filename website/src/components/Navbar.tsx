import { useEffect, useState } from "react";
import { Menu, Star, X } from "lucide-react";

const NAV_LINKS: Array<{ href: string; label: string; secondary?: boolean }> = [
  { href: "/", label: "Home" },
  { href: "/setup", label: "Setup" },
  { href: "/docs", label: "Docs" },
  { href: "/how-it-works", label: "How It Works", secondary: true },
];

export default function Navbar() {
  const [scrolled, setScrolled] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [pathname, setPathname] = useState("/");

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 16);
    const syncPath = () => {
      setPathname(window.location.pathname || "/");
      setMenuOpen(false);
      onScroll();
    };
    syncPath();
    window.addEventListener("scroll", onScroll, { passive: true });
    document.addEventListener("astro:page-load", syncPath);
    return () => {
      window.removeEventListener("scroll", onScroll);
      document.removeEventListener("astro:page-load", syncPath);
    };
  }, []);

  const isActive = (href: string) => {
    if (href === "/") return pathname === "/";
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  return (
    <header
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        right: 0,
        zIndex: 50,
        height: "var(--header-h)",
        backgroundColor: scrolled || menuOpen ? "var(--header-glass)" : "transparent",
        backdropFilter: scrolled || menuOpen ? "blur(24px)" : "none",
        WebkitBackdropFilter: scrolled || menuOpen ? "blur(24px)" : "none",
        borderBottom: scrolled || menuOpen ? "1px solid var(--border)" : "1px solid transparent",
        transition:
          "background-color var(--dur-panel) var(--ease-standard), border-color var(--dur-panel) var(--ease-standard)",
      }}
    >
      <div
        className="og-container"
        style={{
          height: "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "1rem",
        }}
      >
        <a
          href="/"
          aria-label="OntoGraph home"
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "0.55rem",
            textDecoration: "none",
            fontWeight: 600,
            fontSize: "1rem",
            letterSpacing: "-0.025em",
            minHeight: "40px",
          }}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M18.2 7.2A8 8 0 1 0 19.5 14" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            <line x1="8.2" y1="15.2" x2="12.2" y2="9.2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
            <line x1="12.2" y1="9.2" x2="16.4" y2="14.2" stroke="var(--signal)" strokeWidth="1.6" strokeLinecap="round" />
            <circle cx="8.2" cy="15.2" r="2" fill="currentColor" />
            <circle cx="12.2" cy="9.2" r="2" fill="currentColor" />
            <circle cx="16.4" cy="14.2" r="2.2" fill="var(--signal)" />
          </svg>
          <span>OntoGraph</span>
        </a>

        <nav
          aria-label="Primary"
          className="hidden md:flex"
          style={{ alignItems: "center", gap: "1.85rem" }}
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
                  fontSize: item.secondary ? "0.84rem" : "0.885rem",
                  color: restColor,
                  fontWeight: active ? 500 : 400,
                  textDecoration: "none",
                  textShadow: "0 1px 12px rgba(4, 6, 13, 0.88)",
                  paddingLeft: item.secondary ? "0.9rem" : "0",
                  borderLeft: item.secondary ? "1px solid var(--border)" : "none",
                  transition: "color var(--dur-feedback) var(--ease-standard)",
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.color = "var(--text)";
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.color = restColor;
                }}
              >
                {item.label}
              </a>
            );
          })}
        </nav>

        <div className="hidden md:flex" style={{ alignItems: "center", gap: "0.6rem" }}>
          <a
            href="https://github.com/itslokeshx/OntoGraph"
            target="_blank"
            rel="noreferrer"
            className="og-btn og-btn-github og-btn-sm"
            style={{ gap: "0.42rem" }}
          >
            <Star size={14} aria-hidden="true" style={{ color: "#dce8ff", fill: "rgba(220, 232, 255, 0.22)" }} />
            <span>Star on GitHub</span>
          </a>
          <a href="/setup" className="og-btn og-btn-primary og-btn-sm">
            Get started
          </a>
        </div>

        <button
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
          }}
        >
          {menuOpen ? <X size={18} aria-hidden="true" /> : <Menu size={18} aria-hidden="true" />}
        </button>
      </div>

      {menuOpen && (
        <div
          className="md:hidden"
          style={{
            backgroundColor: "var(--header-glass)",
            backdropFilter: "blur(24px)",
            WebkitBackdropFilter: "blur(24px)",
            borderBottom: "1px solid var(--border)",
            padding: "0.75rem 1.1rem 1.25rem",
          }}
        >
          <nav
            aria-label="Mobile"
            style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}
          >
            {NAV_LINKS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                onClick={() => setMenuOpen(false)}
                style={{
                  minHeight: "44px",
                  display: "flex",
                  alignItems: "center",
                  color: item.secondary ? "var(--text-muted)" : "var(--text)",
                  textDecoration: "none",
                  borderBottom: "1px solid var(--border)",
                }}
              >
                {item.label}
              </a>
            ))}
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
  );
}
