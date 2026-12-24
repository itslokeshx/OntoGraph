import { useMemo, useState } from "react";
import { AlertCircle, CheckCircle2, ChevronDown, Terminal } from "lucide-react";
import manifest from "../data/install_manifest.json";
import CopyButton from "./CopyButton";

type OsKey = "linux" | "macos" | "windows_wsl";
type PrefKey = "recommended" | "advanced";

const PRIMARY_CLIENTS = ["antigravity", "vscode", "cursor", "opencode", "claude-code", "codex", "gemini-cli"];

function detectOs(): OsKey {
  if (typeof navigator === "undefined") return "linux";
  const ua = (navigator.userAgent || "").toLowerCase();
  if (ua.includes("mac")) return "macos";
  if (ua.includes("win")) return "windows_wsl";
  return "linux";
}

export default function Installer() {
  const [osKey, setOsKey] = useState<OsKey>(() => detectOs());
  const [clientId, setClientId] = useState<string>("antigravity");
  const [pref, setPref] = useState<PrefKey>("recommended");
  const [showOther, setShowOther] = useState(false);

  const plat = manifest.platforms[osKey];
  const client = useMemo(
    () => manifest.clients.find((c) => c.id === clientId) ?? manifest.clients[0],
    [clientId]
  );

  const primaryList = manifest.clients.filter((c) => PRIMARY_CLIENTS.includes(c.id));
  const otherList = manifest.clients.filter((c) => !PRIMARY_CLIENTS.includes(c.id));

  const setupCmd =
    client.id === "generic"
      ? "ontograph setup --tool-profile compact --wire-format markdown --install-rules"
      : `ontograph setup --client ${client.id} --tool-profile compact --wire-format markdown --install-rules`;

  const fullCommand = `${plat.install[pref].replace("ontograph setup --tool-profile compact --wire-format markdown --install-rules", setupCmd)}`;

  return (
    <div className="og-panel" style={{ overflow: "hidden" }}>
      <div
        style={{
          padding: "1rem 1.25rem",
          borderBottom: "1px solid var(--border)",
          background: "var(--surface-sunk)",
          display: "flex",
          flexWrap: "wrap",
          gap: "1rem",
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <div role="tablist" aria-label="Operating system" style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
          {(["linux", "macos", "windows_wsl"] as OsKey[]).map((k) => {
            const active = osKey === k;
            return (
              <button
                key={k}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setOsKey(k)}
                style={{
                  minHeight: "36px",
                  paddingInline: "0.8rem",
                  borderRadius: "999px",
                  fontSize: "0.82rem",
                  fontWeight: active ? 500 : 400,
                  border: `1px solid ${active ? "var(--btn-primary-bg)" : "transparent"}`,
                  background: active ? "var(--btn-primary-bg)" : "transparent",
                  color: active ? "var(--btn-primary-fg)" : "var(--text-muted)",
                  cursor: "pointer",
                  transition: "background-color 150ms cubic-bezier(0.2,0,0,1), color 150ms cubic-bezier(0.2,0,0,1)",
                }}
              >
                {manifest.platforms[k].label}
              </button>
            );
          })}
        </div>

        <div role="tablist" aria-label="Installation preference" style={{ display: "flex", gap: "0.35rem" }}>
          {(["recommended", "advanced"] as PrefKey[]).map((k) => {
            const active = pref === k;
            return (
              <button
                key={k}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setPref(k)}
                style={{
                  minHeight: "34px",
                  paddingInline: "0.75rem",
                  borderRadius: "var(--radius-md)",
                  fontSize: "0.8125rem",
                  border: `1px solid ${active ? "var(--text)" : "var(--border)"}`,
                  background: active ? "var(--surface)" : "transparent",
                  color: active ? "var(--text)" : "var(--text-muted)",
                  cursor: "pointer",
                }}
              >
                {k === "recommended" ? "Recommended" : "Advanced"}
              </button>
            );
          })}
        </div>
      </div>

      <div style={{ padding: "1.25rem", display: "grid", gap: "1.25rem" }}>
        <div>
          <p style={{ margin: "0 0 0.6rem", fontSize: "0.84rem", fontWeight: 500, color: "var(--text-muted)" }}>
            Choose your AI coding editor (no automatic editor detection performed)
          </p>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.45rem" }}>
            {primaryList.map((c) => {
              const active = clientId === c.id;
              return (
                <button
                  key={c.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setClientId(c.id)}
                  style={{
                    minHeight: "38px",
                    paddingInline: "0.85rem",
                    borderRadius: "var(--radius-md)",
                    fontSize: "0.85rem",
                    border: `1px solid ${active ? "var(--accent)" : "var(--border-control)"}`,
                    background: active ? "var(--accent-soft)" : "var(--surface)",
                    color: active ? "var(--accent-text)" : "var(--text)",
                    fontWeight: active ? 500 : 400,
                    cursor: "pointer",
                  }}
                >
                  {c.name}
                </button>
              );
            })}
            <button
              type="button"
              onClick={() => setShowOther((v) => !v)}
              aria-expanded={showOther}
              style={{
                minHeight: "38px",
                paddingInline: "0.85rem",
                borderRadius: "var(--radius-md)",
                fontSize: "0.85rem",
                border: "1px solid var(--border)",
                background: "transparent",
                color: "var(--text-muted)",
                display: "inline-flex",
                alignItems: "center",
                gap: "0.3rem",
                cursor: "pointer",
              }}
            >
              <span>Other clients</span>
              <ChevronDown
                size={14}
                aria-hidden="true"
                style={{
                  transform: showOther ? "rotate(180deg)" : "rotate(0deg)",
                  transition: "transform 180ms cubic-bezier(0.2,0,0,1)",
                }}
              />
            </button>
          </div>
          {showOther && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", marginTop: "0.55rem" }}>
              {otherList.map((c) => {
                const active = clientId === c.id;
                return (
                  <button
                    key={c.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setClientId(c.id)}
                    style={{
                      minHeight: "34px",
                      paddingInline: "0.75rem",
                      borderRadius: "var(--radius-md)",
                      fontSize: "0.8125rem",
                      border: `1px solid ${active ? "var(--accent)" : "var(--border)"}`,
                      background: active ? "var(--accent-soft)" : "var(--surface)",
                      color: active ? "var(--accent-text)" : "var(--text)",
                      cursor: "pointer",
                    }}
                  >
                    {c.name}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "flex-start",
            gap: "0.65rem",
            padding: "0.7rem 0.9rem",
            borderRadius: "var(--radius-md)",
            border: "1px solid var(--border)",
            background: "var(--bg-elev)",
            color: "var(--text-secondary)",
            fontSize: "0.82rem",
          }}
        >
          <AlertCircle size={16} aria-hidden="true" style={{ flexShrink: 0, marginTop: "2px" }} />
          <span>
            <strong>Local install ({manifest.version}):</strong> Not published to PyPI yet
            (package name <code>ontograph</code> is taken by an unrelated project). Commands below
            install cleanly from your local clone and wheel.
          </span>
        </div>

        <div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", marginBottom: "0.45rem", flexWrap: "wrap" }}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "0.84rem", fontWeight: 500 }}>
              <Terminal size={15} aria-hidden="true" />
              Copy and run in your terminal
            </span>
            <CopyButton text={fullCommand} label="Copy command" />
          </div>
          <pre className="og-code-well" style={{ margin: 0, padding: "1rem 1.1rem" }}>
            <code>{fullCommand}</code>
          </pre>
        </div>

        <div
          style={{
            display: "grid",
            gap: "1rem",
            gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
            paddingTop: "0.5rem",
            borderTop: "1px solid var(--border)",
            fontSize: "0.85rem",
          }}
        >
          <div>
            <p style={{ margin: "0 0 0.35rem", fontWeight: 600 }}>Prerequisites ({plat.label})</p>
            <ul style={{ margin: 0, paddingLeft: "1.15rem", color: "var(--text-muted)" }}>
              {plat.prerequisites.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
            <p style={{ margin: "0.45rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Platform status: <strong>{plat.support}</strong> — {plat.note}
            </p>
          </div>

          <div>
            <p style={{ margin: "0 0 0.35rem", fontWeight: 600 }}>Next steps ({client.name})</p>
            <p style={{ margin: "0 0 0.4rem", color: "var(--text-muted)" }}>{client.reload_hint}</p>
            <p style={{ margin: 0, fontSize: "0.8rem", color: "var(--text-muted)" }}>
              Config: <code>{client.default_scope === "global" ? client.global_path : (client.project_path ?? client.global_path)}</code>
            </p>
            <p style={{ margin: "0.35rem 0 0", fontSize: "0.78rem", display: "inline-flex", alignItems: "center", gap: "0.35rem", color: client.verification_status === "VERIFIED" ? "var(--ok-text)" : "var(--text-muted)" }}>
              {client.verification_status === "VERIFIED" && <CheckCircle2 size={14} aria-hidden="true" />}
              <span>{client.status_label} — {client.status_note}</span>
            </p>
          </div>
        </div>

        <details style={{ borderTop: "1px solid var(--border)", paddingTop: "0.75rem", fontSize: "0.84rem" }}>
          <summary style={{ cursor: "pointer", fontWeight: 500, minHeight: "34px", display: "list-item" }}>
            Verify connection, troubleshooting &amp; uninstall
          </summary>
          <div style={{ display: "grid", gap: "0.75rem", paddingTop: "0.65rem" }}>
            <div>
              <p style={{ margin: "0 0 0.3rem", fontWeight: 500 }}>Verify</p>
              <pre className="og-code-well" style={{ margin: 0, padding: "0.65rem 0.85rem" }}><code>{manifest.verify_command}</code></pre>
            </div>
            <div>
              <p style={{ margin: "0 0 0.3rem", fontWeight: 500 }}>Common issues</p>
              <ul style={{ margin: 0, paddingLeft: "1.15rem", color: "var(--text-muted)" }}>
                {manifest.troubleshooting.map((t) => (
                  <li key={t.symptom}><strong>{t.symptom}:</strong> {t.fix}</li>
                ))}
              </ul>
            </div>
            <div>
              <p style={{ margin: "0 0 0.3rem", fontWeight: 500 }}>Disconnect or uninstall</p>
              <pre className="og-code-well" style={{ margin: 0, padding: "0.65rem 0.85rem" }}><code>{`ontograph setup --client ${client.id} --workspace /path/to/repo --disconnect\n${plat.uninstall}`}</code></pre>
            </div>
          </div>
        </details>
      </div>
    </div>
  );
}
