import { useEffect, useState } from "react";
import { Menu, X } from "lucide-react";

const NAV_LINKS: Array<{ href: string; label: string }> = [
  { href: "/#graph", label: "File graph" },
  { href: "/#how-it-works", label: "How it works" },
  { href: "/#benchmarks", label: "Benchmarks" },
  { href: "/#setup", label: "Setup" },
  { href: "/docs", label: "Docs" },
];

export default function Navbar() {
  const [scrolled, setScrolled] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 16);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  return (
    <header
      style={{
        position: "sticky",
        top: 0,
        zIndex: 40,
        height: "var(--header-h)",
        backgroundColor: scrolled ? "var(--header-bg)" : "transparent",
        backdropFilter: scrolled ? "blur(20px)" : "none",
        WebkitBackdropFilter: scrolled ? "blur(20px)" : "none",
        borderBottom: scrolled ? "1px solid var(--border)" : "1px solid transparent",
        transition: "background-color 180ms var(--ease-out), border-color 180ms var(--ease-out)",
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
            fontSize: "1.02rem",
            letterSpacing: "-0.025em",
            minHeight: "40px",
          }}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M18.2 7.2A8 8 0 1 0 19.5 14" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            <line x1="8.2" y1="15.2" x2="12.2" y2="9.2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
            <line x1="12.2" y1="9.2" x2="16.4" y2="14.2" stroke="var(--flame)" strokeWidth="1.6" strokeLinecap="round" />
            <circle cx="8.2" cy="15.2" r="2" fill="currentColor" />
            <circle cx="12.2" cy="9.2" r="2" fill="currentColor" />
            <circle cx="16.4" cy="14.2" r="2.2" fill="var(--flame)" />
          </svg>
          <span>OntoGraph</span>
        </a>

        <nav aria-label="Primary" className="hidden md:flex" style={{ alignItems: "center", gap: "1.75rem" }}>
          {NAV_LINKS.map((item) => (
            <a
              key={item.href}
              href={item.href}
              style={{
                fontSize: "0.875rem",
                color: "var(--text-muted)",
                textDecoration: "none",
                transition: "color 140ms var(--ease-out)",
              }}
              onMouseEnter={(e) => {
                e.currentTarget.style.color = "var(--text)";
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.color = "var(--text-muted)";
              }}
            >
              {item.label}
            </a>
          ))}
        </nav>

        <div className="hidden md:flex" style={{ alignItems: "center", gap: "0.65rem" }}>
          <a
            href="https://github.com/itslokeshx/OntoGraph"
            target="_blank"
            rel="noreferrer"
            className="og-btn og-btn-secondary"
            style={{ minHeight: "36px", paddingInline: "1rem", fontSize: "0.82rem" }}
          >
            GitHub
          </a>
          <a
            href="/#setup"
            className="og-btn og-btn-secondary"
            style={{
              minHeight: "36px",
              paddingInline: "1.05rem",
              fontSize: "0.82rem",
              borderColor: "var(--border-control)",
              color: "var(--text)",
            }}
          >
            Install v1.0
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
            backgroundColor: "var(--bg-elev)",
            borderBottom: "1px solid var(--border)",
            padding: "0.75rem 1.25rem 1.25rem",
          }}
        >
          <nav aria-label="Mobile" style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}>
            {NAV_LINKS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                onClick={() => setMenuOpen(false)}
                style={{
                  minHeight: "44px",
                  display: "flex",
                  alignItems: "center",
                  color: "var(--text)",
                  textDecoration: "none",
                  borderBottom: "1px solid var(--border)",
                }}
              >
                {item.label}
              </a>
            ))}
            <a
              href="/#setup"
              onClick={() => setMenuOpen(false)}
              className="og-btn og-btn-secondary"
              style={{ marginTop: "0.75rem" }}
            >
              Install v1.0
            </a>
          </nav>
        </div>
      )}
    </header>
  );
}
