import { useEffect, useState } from "react";
import { ArrowUpRight, Menu, Moon, Sun, X } from "lucide-react";

const NAV_LINKS: Array<{ href: string; label: string }> = [
  { href: "/#about", label: "About" },
  { href: "/#setup", label: "Setup" },
  { href: "/#architecture", label: "Architecture" },
  { href: "/#benchmarks", label: "Benchmarks" },
  { href: "/docs", label: "Docs" },
];

export default function Navbar() {
  const [scrolled, setScrolled] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">("dark");
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    const cur = document.documentElement.getAttribute("data-theme");
    setTheme(cur === "light" ? "light" : "dark");
    const onScroll = () => setScrolled(window.scrollY > 10);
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
      // ignore storage errors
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
        backdropFilter: scrolled ? "blur(14px)" : "none",
        WebkitBackdropFilter: scrolled ? "blur(14px)" : "none",
        borderBottom: scrolled ? "1px solid var(--border)" : "1px solid transparent",
        transition: "background-color 180ms cubic-bezier(0.22,1,0.36,1), border-color 180ms cubic-bezier(0.22,1,0.36,1)",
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
            fontSize: "1.22rem",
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
          <span className="font-mono" style={{ fontSize: "0.68rem", color: "var(--text-muted)", marginLeft: "0.1rem" }}>
            1.0
          </span>
        </a>

        <nav aria-label="Primary" className="hidden md:flex" style={{ alignItems: "center", gap: "1.4rem" }}>
          <div style={{ display: "inline-flex", alignItems: "center", gap: "1.25rem" }}>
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

          <div style={{ display: "inline-flex", alignItems: "center", gap: "0.55rem" }}>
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
            <button
              type="button"
              onClick={toggleTheme}
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              style={{
                width: "34px",
                height: "34px",
                borderRadius: "999px",
                border: "1px solid var(--border)",
                background: "transparent",
                color: "var(--text)",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                cursor: "pointer",
              }}
            >
              {theme === "dark" ? <Sun size={14} aria-hidden="true" /> : <Moon size={14} aria-hidden="true" />}
            </button>
            <a href="/#setup" className="og-btn og-btn-primary" style={{ minHeight: "34px", paddingInline: "0.95rem", fontSize: "0.82rem" }}>
              Install
            </a>
          </div>
        </nav>

        <div className="flex md:hidden" style={{ alignItems: "center", gap: "0.45rem" }}>
          <button
            type="button"
            onClick={toggleTheme}
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            style={{
              width: "40px",
              height: "40px",
              borderRadius: "999px",
              border: "1px solid var(--border)",
              background: "transparent",
              color: "var(--text)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            {theme === "dark" ? <Sun size={17} aria-hidden="true" /> : <Moon size={17} aria-hidden="true" />}
          </button>
          <button
            type="button"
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
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            {menuOpen ? <X size={17} aria-hidden="true" /> : <Menu size={17} aria-hidden="true" />}
          </button>
        </div>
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
