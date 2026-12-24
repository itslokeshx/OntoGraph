import { useEffect, useState } from "react";
import { ArrowUpRight, Menu, X } from "lucide-react";

const NAV_LINKS: Array<{ href: string; label: string }> = [
  { href: "/#overview", label: "Overview" },
  { href: "/#setup", label: "Setup" },
  { href: "/#demo", label: "How it works" },
  { href: "/#benchmarks", label: "Benchmarks" },
  { href: "/docs", label: "Docs" },
];

export default function Navbar() {
  const [scrolled, setScrolled] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 12);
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
        backdropFilter: scrolled ? "blur(18px)" : "none",
        WebkitBackdropFilter: scrolled ? "blur(18px)" : "none",
        borderBottom: scrolled ? "1px solid var(--border)" : "1px solid transparent",
        transition: "background-color 200ms cubic-bezier(0.22,1,0.36,1), border-color 200ms cubic-bezier(0.22,1,0.36,1)",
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
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "0.6rem",
            textDecoration: "none",
            fontFamily: "var(--font-display)",
            fontSize: "1.24rem",
            fontWeight: 500,
            letterSpacing: "-0.02em",
            minHeight: "40px",
          }}
        >
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M18.2 7.2A8 8 0 1 0 19.5 14" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
            <line x1="8.2" y1="15.2" x2="12.2" y2="9.2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
            <line x1="12.2" y1="9.2" x2="16.4" y2="14.2" stroke="var(--accent)" strokeWidth="1.4" strokeLinecap="round" />
            <circle cx="8.2" cy="15.2" r="2" fill="currentColor" />
            <circle cx="12.2" cy="9.2" r="2" fill="currentColor" />
            <circle cx="16.4" cy="14.2" r="2.2" fill="var(--accent)" />
          </svg>
          <span>OntoGraph</span>
          <span className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-muted)" }}>
            1.0
          </span>
        </a>

        <nav aria-label="Primary" className="hidden md:flex" style={{ alignItems: "center", gap: "1.5rem" }}>
          <div style={{ display: "inline-flex", alignItems: "center", gap: "1.35rem" }}>
            {NAV_LINKS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                style={{
                  fontSize: "0.86rem",
                  color: "var(--text-muted)",
                  textDecoration: "none",
                  transition: "color 140ms cubic-bezier(0.22,1,0.36,1)",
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
          </div>

          <div style={{ width: "1px", height: "16px", background: "var(--border)" }} aria-hidden="true" />

          <div style={{ display: "inline-flex", alignItems: "center", gap: "0.85rem" }}>
            <a
              href="https://github.com/itslokeshx/OntoGraph"
              target="_blank"
              rel="noreferrer"
              style={{
                fontSize: "0.84rem",
                color: "var(--text-muted)",
                textDecoration: "none",
                display: "inline-flex",
                alignItems: "center",
                gap: "0.2rem",
              }}
            >
              <span>GitHub</span>
              <ArrowUpRight size={13} aria-hidden="true" />
            </a>
            <a href="/#setup" className="og-btn og-btn-primary" style={{ minHeight: "34px", paddingInline: "1.05rem", fontSize: "0.82rem" }}>
              Install
            </a>
          </div>
        </nav>

        <button
          type="button"
          className="flex md:hidden"
          onClick={() => setMenuOpen((v) => !v)}
          aria-label={menuOpen ? "Close navigation menu" : "Open navigation menu"}
          aria-expanded={menuOpen}
          style={{
            width: "40px",
            height: "40px",
            borderRadius: "999px",
            border: "1px solid var(--border)",
            background: "transparent",
            color: "var(--text)",
            alignItems: "center",
            justifyContent: "center",
            cursor: "pointer",
          }}
        >
          {menuOpen ? <X size={17} aria-hidden="true" /> : <Menu size={17} aria-hidden="true" />}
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
              className="og-btn og-btn-primary"
              style={{ marginTop: "0.75rem" }}
            >
              Install
            </a>
          </nav>
        </div>
      )}
    </header>
  );
}
