import { useMemo, useState } from "react";
import { Search } from "lucide-react";

const DOC_INDEX = [
  { href: "/docs", title: "Documentation Overview", summary: "Entry point for OntoGraph tools, CLI flags, languages, and troubleshooting." },
  { href: "/setup", title: "Setup & IDE Rules", summary: "One-command install, Antigravity, Claude Code, Cursor, VS Code, Windsurf, OpenCode." },
  { href: "/how-it-works", title: "How It Works", summary: "3D pipeline flow from SQLite Index and Pure-NumPy GNN to zero-spill Markdown, plus Phase 3 results." },
  { href: "/docs/quickstart", title: "Quickstart", summary: "Install once, run ontograph setup, verify handshake, run first prompt." },
  { href: "/docs/editors", title: "Editor Compatibility", summary: "Verification status for all 13 MCP editors and agents." },
  { href: "/docs/editors/vscode", title: "VS Code Setup", summary: ".vscode/mcp.json, servers key, vscode:mcp/install deep link." },
  { href: "/docs/editors/cursor", title: "Cursor Setup", summary: ".cursor/mcp.json and cursor:// deeplink configuration." },
  { href: "/docs/editors/antigravity", title: "Google Antigravity Setup", summary: "agy mcp add and ~/.gemini/config/mcp_config.json." },
  { href: "/docs/editors/opencode", title: "OpenCode Setup", summary: "opencode.json v2 mcp.servers schema and async startup note." },
  { href: "/docs/tools", title: "MCP Tools Reference", summary: "Compact 3-tool and full 7-tool profiles, wire formats, and budgets." },
  { href: "/docs/models", title: "Ranking Modes & Models", summary: "light (zero ML), fast (LightGBM), graph (compact Rel-GATv2)." },
  { href: "/docs/security", title: "Security & Privacy", summary: "Workspace confinement, redaction limits, loopback defaults." },
  { href: "/docs/troubleshooting", title: "Troubleshooting", summary: "PATH issues, NOT_INDEXED, degraded states, WSL setup." },
];

export default function DocsSearch() {
  const [q, setQ] = useState("");
  const hits = useMemo(() => {
    const term = q.trim().toLowerCase();
    if (!term) return [];
    return DOC_INDEX.filter(
      (d) => d.title.toLowerCase().includes(term) || d.summary.toLowerCase().includes(term)
    );
  }, [q]);

  return (
    <div style={{ position: "relative", minWidth: 0 }}>
      <label htmlFor="og-docs-search" className="sr-only">Search documentation</label>
      <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
        <Search size={14} aria-hidden="true" style={{ position: "absolute", left: "0.65rem", color: "var(--text-muted)" }} />
        <input
          id="og-docs-search"
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search docs…"
          className="og-input"
          style={{ width: "100%", paddingLeft: "2rem", minHeight: "36px" }}
        />
      </div>
      {q.trim() && (
        <div
          className="og-glass"
          style={{
            marginTop: "0.4rem",
            padding: "0.4rem",
            display: "grid",
            gap: "0.2rem",
            maxHeight: "260px",
            overflowY: "auto",
            borderRadius: "var(--radius-md)",
          }}
        >
          {hits.length === 0 ? (
            <p style={{ margin: "0.4rem 0.5rem", fontSize: "0.82rem", color: "var(--text-muted)" }}>No matching pages.</p>
          ) : (
            hits.map((h) => (
              <a
                key={h.href}
                href={h.href}
                style={{
                  display: "grid",
                  gap: "0.1rem",
                  padding: "0.45rem 0.55rem",
                  borderRadius: "var(--radius-sm)",
                  textDecoration: "none",
                }}
              >
                <span style={{ fontSize: "0.84rem", fontWeight: 500 }}>{h.title}</span>
                <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>{h.summary}</span>
              </a>
            ))
          )}
        </div>
      )}
    </div>
  );
}
