import { useEffect, useState } from "react";
import { Menu, Moon, Star, Sun, X } from "lucide-react";

const NAV_LINKS: Array<{ href: string; label: string }> = [
  { href: "/#how-it-works", label: "How it works" },
  { href: "/#playground", label: "Playground" },
  { href: "/docs", label: "Documentation" },
  { href: "/benchmarks", label: "Benchmarks" },
];

export default function Navbar() {
  const [scrolled, setScrolled] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">("dark");
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    const cur = document.documentElement.getAttribute("data-theme");
    setTheme(cur === "light" ? "light" : "dark");
    const onScroll = () => setScrolled(window.scrollY > 8);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  function toggleTheme() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem("og-theme", next);
    } catch {
      // ignore storage failure
    }
  }

  return (
    <header
      style={{
        position: "sticky",
        top: 0,
        zIndex: 40,
        height: "var(--header-h)",
        backgroundColor: scrolled ? "var(--header-bg)" : "transparent",
        borderBottom: scrolled ? "1px solid var(--border)" : "1px solid transparent",
        transition: "background-color 160ms cubic-bezier(0.22,1,0.36,1), border-color 160ms cubic-bezier(0.22,1,0.36,1)",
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
            gap: "0.55rem",
            textDecoration: "none",
            fontFamily: "var(--font-display)",
            fontSize: "1.2rem",
            fontWeight: 500,
            letterSpacing: "-0.015em",
            minHeight: "40px",
          }}
        >
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M18.2 7.2A8 8 0 1 0 19.5 14" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
            <line x1="8.2" y1="15.2" x2="12.2" y2="9.2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
            <line x1="12.2" y1="9.2" x2="16.4" y2="14.2" stroke="var(--accent)" strokeWidth="1.4" strokeLinecap="round" />
            <line x1="8.2" y1="15.2" x2="16.4" y2="14.2" stroke="currentColor" strokeWidth="1.05" strokeDasharray="1.5 1.8" opacity="0.7" />
            <circle cx="8.2" cy="15.2" r="2" fill="currentColor" />
            <circle cx="12.2" cy="9.2" r="2" fill="currentColor" />
            <circle cx="16.4" cy="14.2" r="2.2" fill="var(--accent)" />
          </svg>
          <span>OntoGraph</span>
        </a>

        <nav aria-label="Primary" className="hidden lg:flex" style={{ alignItems: "center", gap: "0.75rem" }}>
          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: "0.2rem",
              padding: "0.22rem",
              borderRadius: "var(--radius-md)",
              background: "var(--nav-pill)",
              border: "1px solid var(--border)",
            }}
          >
            {NAV_LINKS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                style={{
                  fontSize: "0.86rem",
                  color: "var(--text-muted)",
                  textDecoration: "none",
                  minHeight: "32px",
                  paddingInline: "0.7rem",
                  borderRadius: "var(--radius-sm)",
                  display: "inline-flex",
                  alignItems: "center",
                  transition: "color 140ms cubic-bezier(0.22,1,0.36,1), background-color 140ms cubic-bezier(0.22,1,0.36,1)",
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.color = "var(--text)";
                  e.currentTarget.style.backgroundColor = "var(--surface)";
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.color = "var(--text-muted)";
                  e.currentTarget.style.backgroundColor = "transparent";
                }}
              >
                {item.label}
              </a>
            ))}
          </div>
          <a
            href="https://github.com/itslokeshx/OntoGraph"
            target="_blank"
            rel="noreferrer"
            className="og-btn og-btn-secondary"
            style={{
              minHeight: "36px",
              paddingInline: "0.75rem",
              fontSize: "0.82rem",
              background: "var(--nav-pill)",
              display: "inline-flex",
              alignItems: "center",
              gap: "0.35rem",
            }}
          >
            <Star size={14} aria-hidden="true" style={{ color: "var(--accent-clay)" }} />
            <span>Star on GitHub</span>
          </a>
          <button
            type="button"
            onClick={toggleTheme}
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            style={{
              width: "36px",
              height: "36px",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--border)",
              background: "var(--nav-pill)",
              color: "var(--text)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            {theme === "dark" ? <Sun size={15} aria-hidden="true" /> : <Moon size={15} aria-hidden="true" />}
          </button>
          <a href="/install" className="og-btn og-btn-primary og-magnetic" style={{ minHeight: "36px", paddingInline: "0.95rem" }}>
            Get started
          </a>
        </nav>

        <div className="flex lg:hidden" style={{ alignItems: "center", gap: "0.5rem" }}>
          <button
            type="button"
            onClick={toggleTheme}
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            style={{
              width: "44px",
              height: "44px",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--border)",
              background: "var(--surface)",
              color: "var(--text)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            {theme === "dark" ? <Sun size={18} aria-hidden="true" /> : <Moon size={18} aria-hidden="true" />}
          </button>
          <button
            type="button"
            onClick={() => setMenuOpen((v) => !v)}
            aria-label={menuOpen ? "Close navigation menu" : "Open navigation menu"}
            aria-expanded={menuOpen}
            style={{
              width: "44px",
              height: "44px",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--border)",
              background: "var(--surface)",
              color: "var(--text)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            {menuOpen ? <X size={18} aria-hidden="true" /> : <Menu size={18} aria-hidden="true" />}
          </button>
        </div>
      </div>

      {menuOpen && (
        <div
          className="lg:hidden"
          style={{
            backgroundColor: "var(--surface)",
            borderBottom: "1px solid var(--border)",
            padding: "0.75rem 1.25rem 1.25rem",
          }}
        >
          <nav aria-label="Mobile" style={{ display: "flex", flexDirection: "column", gap: "0.25rem" }}>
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
              href="https://github.com/itslokeshx/OntoGraph"
              target="_blank"
              rel="noreferrer"
              onClick={() => setMenuOpen(false)}
              className="og-btn og-btn-secondary"
              style={{ marginTop: "0.75rem" }}
            >
              <Star size={15} aria-hidden="true" style={{ color: "var(--accent-clay)" }} />
              <span>Star on GitHub</span>
            </a>
            <a
              href="/install"
              onClick={() => setMenuOpen(false)}
              className="og-btn og-btn-primary"
              style={{ marginTop: "0.5rem" }}
            >
              Get started
            </a>
          </nav>
        </div>
      )}
    </header>
  );
}
