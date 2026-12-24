import { useMemo, useState } from "react";
import { ChevronDown } from "lucide-react";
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

  const fullCommand = plat.install[pref].replace(
    "ontograph setup --tool-profile compact --wire-format markdown --install-rules",
    setupCmd
  );

  return (
    <div className="og-glass" style={{ overflow: "hidden" }}>
      {/* Top platform & mode bar */}
      <div
        style={{
          padding: "1.1rem 1.5rem",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          flexWrap: "wrap",
          gap: "1rem",
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <div className="og-seg" role="tablist" aria-label="Operating system">
          {(["linux", "macos", "windows_wsl"] as OsKey[]).map((k) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={osKey === k}
              className="og-seg-btn"
              onClick={() => setOsKey(k)}
            >
              {manifest.platforms[k].label}
            </button>
          ))}
        </div>

        <div className="og-seg" role="tablist" aria-label="Installation mode">
          {(["recommended", "advanced"] as PrefKey[]).map((k) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={pref === k}
              className="og-seg-btn"
              onClick={() => setPref(k)}
            >
              {k === "recommended" ? "Standard" : "Dynamic"}
            </button>
          ))}
        </div>
      </div>

      <div style={{ padding: "1.75rem 1.5rem", display: "grid", gap: "1.5rem" }}>
        {/* Client selector */}
        <div style={{ display: "grid", gap: "0.65rem" }}>
          <span style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>Choose your editor</span>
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
                    minHeight: "36px",
                    paddingInline: "0.95rem",
                    borderRadius: "var(--radius-pill)",
                    fontSize: "0.84rem",
                    border: `1px solid ${active ? "var(--accent-line)" : "var(--border)"}`,
                    background: active ? "var(--accent-soft)" : "transparent",
                    color: active ? "var(--accent-text)" : "var(--text-secondary)",
                    fontWeight: active ? 500 : 400,
                    cursor: "pointer",
                    transition: "background-color 140ms var(--ease-out), border-color 140ms var(--ease-out), color 140ms var(--ease-out)",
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
                minHeight: "36px",
                paddingInline: "0.9rem",
                borderRadius: "var(--radius-pill)",
                fontSize: "0.84rem",
                border: "1px solid var(--border)",
                background: "transparent",
                color: "var(--text-muted)",
                display: "inline-flex",
                alignItems: "center",
                gap: "0.3rem",
                cursor: "pointer",
              }}
            >
              <span>More clients</span>
              <ChevronDown
                size={14}
                aria-hidden="true"
                style={{
                  transform: showOther ? "rotate(180deg)" : "rotate(0deg)",
                  transition: "transform 160ms var(--ease-out)",
                }}
              />
            </button>
          </div>
          {showOther && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", paddingTop: "0.25rem" }}>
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
                      paddingInline: "0.85rem",
                      borderRadius: "var(--radius-pill)",
                      fontSize: "0.8rem",
                      border: `1px solid ${active ? "var(--accent-line)" : "var(--border)"}`,
                      background: active ? "var(--accent-soft)" : "transparent",
                      color: active ? "var(--accent-text)" : "var(--text-muted)",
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

        {/* Command block */}
        <div style={{ display: "grid", gap: "0.6rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
            <span style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
              Run from your terminal (installs locally from source, v{manifest.version})
            </span>
            <CopyButton text={fullCommand} label="Copy command" />
          </div>
          <pre className="og-code-well" style={{ margin: 0, padding: "1.1rem 1.25rem" }}>
            <code>{fullCommand}</code>
          </pre>
        </div>

        {/* Flat 2-column metadata strip */}
        <div
          style={{
            display: "grid",
            gap: "1.5rem",
            gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
            paddingTop: "1.1rem",
            borderTop: "1px solid var(--border)",
            fontSize: "0.86rem",
          }}
        >
          <div>
            <p style={{ margin: "0 0 0.4rem", fontWeight: 500, color: "var(--text)" }}>Prerequisites ({plat.label})</p>
            <p style={{ margin: 0, color: "var(--text-muted)" }}>
              {plat.prerequisites.join(", ")}. {plat.note}
            </p>
          </div>
          <div>
            <p style={{ margin: "0 0 0.4rem", fontWeight: 500, color: "var(--text)" }}>{client.name} configuration</p>
            <p style={{ margin: "0 0 0.35rem", color: "var(--text-muted)" }}>{client.reload_hint}</p>
            <p className="font-mono" style={{ margin: 0, fontSize: "0.76rem", color: "var(--text-dim)" }}>
              Target: {client.default_scope === "global" ? client.global_path : (client.project_path ?? client.global_path)}
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
