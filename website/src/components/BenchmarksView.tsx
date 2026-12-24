import metrics from "../data/metrics.json";

type ScalabilityRow = {
  label: string;
  kind: string;
  files: number;
  task_context_p95_ms: number | null;
  find_symbol_p95_ms: number | null;
  budget_ok_pct: number;
};

export default function BenchmarksView({ compact = false }: { compact?: boolean }) {
  const { held_out, conformance, packing_meta, scalability, phase6_perf, phase7_mcp, agent_ab } = metrics;
  const scaleRows = scalability as ScalabilityRow[];
  const maxNdcg = 0.7;

  return (
    <div style={{ display: "grid", gap: "1.5rem" }}>
      <div style={{ display: "grid", gap: "1.25rem", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))" }}>
        <div className="og-panel" style={{ padding: "1.25rem", display: "grid", gap: "0.9rem" }}>
          <div>
            <h3 style={{ margin: 0, fontSize: "1.35rem" }}>Held-out bug localization</h3>
            <p style={{ margin: "0.25rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
              nDCG@10 across n = {held_out.denominator.toLocaleString()} eligible cases (2 failed cases scored 0.0; seed {held_out.seed})
            </p>
          </div>
          <div style={{ display: "grid", gap: "0.85rem" }}>
            {held_out.models.map((m) => {
              const pct = Math.round((m.ndcg10 / maxNdcg) * 100);
              const isGraph = m.id === "graph";
              const isFast = m.id === "fast";
              return (
                <div key={m.id} style={{ display: "grid", gap: "0.28rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.5rem", fontSize: "0.86rem" }}>
                    <span style={{ fontWeight: isFast || isGraph ? 500 : 400 }}>{m.name}</span>
                    <span className="font-mono" style={{ fontWeight: 500 }}>{m.ndcg10.toFixed(4)}</span>
                  </div>
                  <div style={{ height: "10px", borderRadius: "4px", background: "var(--surface-sunk)", border: "1px solid var(--border)", overflow: "hidden" }}>
                    <div
                      style={{
                        width: `${pct}%`,
                        height: "100%",
                        background: isGraph ? "var(--accent)" : isFast ? "var(--text)" : "var(--text-muted)",
                      }}
                    />
                  </div>
                  <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.35rem" }}>
                    <span>Hit@10 {m.hit10.toFixed(4)} · {m.deps}</span>
                    <span>
                      {m.p95_ms !== null ? `${m.p95_ms.toFixed(2)} ms p95` : "core only"}
                      {m.size_kb > 0 ? ` · ${m.size_kb} KB` : ""}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
          <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--text-muted)", borderTop: "1px solid var(--border)", paddingTop: "0.65rem" }}>
            Native 95% CI (<code>compact_gnn − lgb_tuned</code>): <code>{held_out.native_ci_gnn_vs_lgb}</code> (single seed <code>42</code>). Pure-NumPy default runtime hits <code>{phase6_perf.numpy_cold_init_ms} ms</code> cold init and <code>{phase6_perf.warm_locate_bug_median_ms} ms</code> warm median with zero PyTorch imports.
          </p>
        </div>

        <div style={{ display: "grid", gap: "1rem", alignContent: "start" }}>
          <div className="og-panel" style={{ padding: "1.2rem" }}>
            <p style={{ margin: 0, fontSize: "0.82rem", color: "var(--text-muted)" }}>Verified pre-fix dependency graphs</p>
            <p className="font-mono" style={{ margin: "0.2rem 0 0", fontSize: "1.8rem", fontWeight: 500 }}>
              {held_out.total_generated_graphs.toLocaleString()}
            </p>
            <p style={{ margin: "0.25rem 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
              OntoGraph-20K v1.1 (0 cross-split repo/family/commit overlap)
            </p>
          </div>
          <div className="og-panel" style={{ padding: "1.2rem" }}>
            <p style={{ margin: 0, fontSize: "0.82rem", color: "var(--text-muted)" }}>MCP conformance (@modelcontextprotocol/conformance@0.2.0)</p>
            <p className="font-mono" style={{ margin: "0.2rem 0 0", fontSize: "1.8rem", fontWeight: 500 }}>
              {conformance.passed}/{conformance.passed}
            </p>
            <p style={{ margin: "0.25rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
              {conformance.scope}
            </p>
          </div>
          <div className="og-panel" style={{ padding: "1.2rem" }}>
            <p style={{ margin: 0, fontSize: "0.82rem", color: "var(--text-muted)" }}>Compact 3-tool MCP schema</p>
            <p className="font-mono" style={{ margin: "0.2rem 0 0", fontSize: "1.8rem", fontWeight: 500 }}>
              {phase7_mcp.compact_tools_bytes.toLocaleString()} B
            </p>
            <p style={{ margin: "0.25rem 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
              {phase7_mcp.schema_reduction_pct}% vs full 7-tool ({phase7_mcp.full_tools_bytes.toLocaleString()} B) · ≤ {phase7_mcp.inline_markdown_cap_bytes.toLocaleString()} B inline
            </p>
          </div>
          <div className="og-panel" style={{ padding: "1.2rem" }}>
            <p style={{ margin: 0, fontSize: "0.82rem", color: "var(--text-muted)" }}>50K dirty-path incremental sync</p>
            <p className="font-mono" style={{ margin: "0.2rem 0 0", fontSize: "1.8rem", fontWeight: 500 }}>
              {phase6_perf.sync_50k_dirty_1file_ms} ms
            </p>
            <p style={{ margin: "0.25rem 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
              Down from {phase6_perf.sync_50k_dirty_before_ms.toLocaleString()} ms · packing compliance {packing_meta.budget_compliance_pct}%
            </p>
          </div>
        </div>
      </div>

      {!compact && (
        <div className="og-panel" style={{ padding: "1.25rem", overflowX: "auto" }}>
          <h3 style={{ margin: "0 0 0.75rem", fontSize: "1.35rem" }}>Live headless agy A/B results (Phase 7)</h3>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.84rem" }}>
            <thead>
              <tr style={{ borderBottom: "1px solid var(--border-control)", textAlign: "left", color: "var(--text-muted)" }}>
                <th style={{ padding: "0.55rem 0.65rem" }}>Repository</th>
                <th style={{ padding: "0.55rem 0.65rem" }}>Arm</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>Fresh In</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>Cumul In</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>Wall Sec</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>Native</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>Call-1</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>Score</th>
              </tr>
            </thead>
            <tbody>
              {agent_ab.map((r) => (
                <tr key={`${r.repo}-${r.arm}`} style={{ borderBottom: "1px solid var(--border)" }}>
                  <td style={{ padding: "0.55rem 0.65rem" }}>
                    <span className="font-mono">{r.repo}</span>
                    <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>{r.scale} · {r.runs}</div>
                  </td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem" }}>{r.arm}</td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>{r.fresh_delta}</td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>{r.cumul_delta}</td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>{r.wall_delta}</td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>{r.native_delta}</td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>{r.unguided_call1}</td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>{r.score}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p style={{ margin: "0.8rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
            Run sequentially on <code>.git</code>-stripped workspaces with <code>gemini-helium-medium</code>, <code>--tool-profile compact --wire-format markdown --budget deep</code>, and zero PyTorch imports. Final <code>bed55b4</code> unseen runs use <code>n=1</code> repeat per task (2 tasks per repo).
          </p>
        </div>
      )}

      {!compact && (
        <div className="og-panel" style={{ padding: "1.25rem", overflowX: "auto" }}>
          <h3 style={{ margin: "0 0 0.75rem", fontSize: "1.35rem" }}>Scalability across repository sizes</h3>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.84rem" }}>
            <thead>
              <tr style={{ borderBottom: "1px solid var(--border-control)", textAlign: "left", color: "var(--text-muted)" }}>
                <th style={{ padding: "0.55rem 0.65rem" }}>Fixture</th>
                <th style={{ padding: "0.55rem 0.65rem" }}>Kind</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>Files</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>task_context p95</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>find_symbol p95</th>
                <th style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>Budget OK</th>
              </tr>
            </thead>
            <tbody>
              {scaleRows.map((s) => (
                <tr key={s.label} style={{ borderBottom: "1px solid var(--border)" }}>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem" }}>{s.label}</td>
                  <td style={{ padding: "0.55rem 0.65rem", color: "var(--text-muted)" }}>{s.kind}</td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>{s.files.toLocaleString()}</td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>
                    {s.task_context_p95_ms != null ? `${s.task_context_p95_ms.toFixed(1)} ms` : "—"}
                  </td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>
                    {s.find_symbol_p95_ms != null ? `${s.find_symbol_p95_ms.toFixed(1)} ms` : "—"}
                  </td>
                  <td className="font-mono" style={{ padding: "0.55rem 0.65rem", textAlign: "right" }}>{s.budget_ok_pct}%</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p style={{ margin: "0.8rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
            {held_out.hardware_note} Synthetic scale tests measure throughput/memory, not real-world localization quality. Single-seed (<code>seed=42</code>) results; homogenized untyped GNN ablation was skipped (no claim made that typed relations outperform untyped).
          </p>
        </div>
      )}
    </div>
  );
}
