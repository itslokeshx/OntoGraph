import { useState } from "react";
import metrics from "../data/metrics.json";

type Profile = "minimal" | "balanced" | "deep";

const PROFILE_META: Record<Profile, { label: string; cap: number }> = {
  minimal: { label: "Minimal — 800 est. tokens", cap: 800 },
  balanced: { label: "Balanced — 1,600 est. tokens", cap: 1600 },
  deep: { label: "Deep — 3,200 est. tokens", cap: 3200 },
};

const CASE_OPTIONS = [
  { id: "ontograph_400f:dependency_trace", label: "Dependency trace (400-file repo)" },
  { id: "ontograph_400f:codebase_context", label: "Architecture overview (400-file repo)" },
  { id: "bug_locate_50000_lines", label: "50,000-line error log (13-file web app)" },
];

export default function TokenComparison() {
  const [profile, setProfile] = useState<Profile>("balanced");
  const [caseId, setCaseId] = useState(CASE_OPTIONS[0].id);

  const examples = metrics.packing_examples as Record<
    string,
    {
      original_bytes: number;
      original_est_tokens: number;
      profiles: Record<
        Profile,
        {
          packed_bytes: number;
          packed_est_tokens: number;
          byte_reduction_pct: number;
          truncated: boolean;
          dropped: Record<string, number>;
          latency: { p95_ms: number };
        }
      >;
    }
  >;

  const row = examples[caseId];
  const profData = row.profiles[profile];
  const ratio = Math.min(100, Math.max(2, (profData.packed_bytes / row.original_bytes) * 100));
  const dropEntries = Object.entries(profData.dropped || {});

  return (
    <div className="og-panel" style={{ padding: "1.25rem", display: "grid", gap: "1.25rem" }}>
      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.75rem", justifyContent: "space-between", alignItems: "center" }}>
        <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }} role="tablist" aria-label="Budget profile">
          {(["minimal", "balanced", "deep"] as Profile[]).map((p) => {
            const active = profile === p;
            return (
              <button
                key={p}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setProfile(p)}
                style={{
                  minHeight: "36px",
                  paddingInline: "0.8rem",
                  borderRadius: "var(--radius-md)",
                  fontSize: "0.82rem",
                  border: `1px solid ${active ? "var(--btn-primary-bg)" : "var(--border)"}`,
                  background: active ? "var(--btn-primary-bg)" : "var(--surface)",
                  color: active ? "var(--btn-primary-fg)" : "var(--text)",
                  cursor: "pointer",
                }}
              >
                {PROFILE_META[p].label}
              </button>
            );
          })}
        </div>

        <label style={{ display: "inline-flex", alignItems: "center", gap: "0.5rem", fontSize: "0.82rem", color: "var(--text-muted)" }}>
          <span>Measured case</span>
          <select
            value={caseId}
            onChange={(e) => setCaseId(e.target.value)}
            style={{
              minHeight: "36px",
              paddingInline: "0.6rem",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--border-control)",
              background: "var(--surface)",
              color: "var(--text)",
              fontSize: "0.82rem",
            }}
          >
            {CASE_OPTIONS.map((c) => (
              <option key={c.id} value={c.id}>{c.label}</option>
            ))}
          </select>
        </label>
      </div>

      <div style={{ display: "grid", gap: "1rem", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))" }}>
        <div style={{ background: "var(--bg)", border: "1px solid var(--border)", borderRadius: "var(--radius-md)", padding: "1rem", display: "grid", gap: "0.6rem" }}>
          <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>Raw structured / diagnostic output</div>
          <div className="font-mono" style={{ fontSize: "1.6rem", fontWeight: 500 }}>
            {row.original_bytes.toLocaleString()} B
          </div>
          <div className="font-mono" style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
            ~{row.original_est_tokens.toLocaleString()} est. tokens
          </div>
          <div style={{ height: "8px", borderRadius: "4px", background: "var(--border)", overflow: "hidden" }}>
            <div style={{ width: "100%", height: "100%", background: "var(--text-muted)" }} />
          </div>
        </div>

        <div style={{ background: "var(--bg)", border: "1px solid var(--accent)", borderRadius: "var(--radius-md)", padding: "1rem", display: "grid", gap: "0.6rem" }}>
          <div style={{ fontSize: "0.82rem", color: "var(--accent-text)", fontWeight: 500 }}>
            OntoGraph packed response (ontograph-pack-v1)
          </div>
          <div className="font-mono" style={{ fontSize: "1.6rem", fontWeight: 500 }}>
            {profData.packed_bytes.toLocaleString()} B
            <span style={{ fontSize: "0.9rem", color: "var(--ok-text)", marginLeft: "0.6rem" }}>
              −{profData.byte_reduction_pct.toFixed(1)}%
            </span>
          </div>
          <div className="font-mono" style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
            ~{profData.packed_est_tokens.toLocaleString()} / {PROFILE_META[profile].cap.toLocaleString()} est. tokens · {profData.latency.p95_ms.toFixed(2)} ms p95
          </div>
          <div style={{ height: "8px", borderRadius: "4px", background: "var(--border)", overflow: "hidden" }}>
            <div style={{ width: `${ratio}%`, height: "100%", background: "var(--accent)", transition: "width 240ms cubic-bezier(0.2,0,0,1)" }} />
          </div>
        </div>
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", fontSize: "0.82rem", color: "var(--text-muted)", borderTop: "1px solid var(--border)", paddingTop: "0.85rem" }}>
        <span>
          {profData.truncated
            ? `Explicitly truncated (${dropEntries.map(([k, v]) => `${k}: ${v}`).join(", ") || "upstream limit"}) — expansion handle available in MCP.`
            : "All critical evidence retained without truncation."}
        </span>
        <span>
          Estimate: <code>est_utf8_div3</code> (approximate, <code>x=false</code>). Live agent A/B savings are reported on the Benchmarks page.
        </span>
      </div>
    </div>
  );
}
