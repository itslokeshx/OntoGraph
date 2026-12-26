import { useMemo, useState } from "react";
import { ChevronDown } from "lucide-react";
import manifest from "../data/install_manifest.json";
import CopyButton from "./CopyButton";

type OsKey = "linux" | "macos" | "windows_wsl";
type ModeKey = "recommended" | "advanced";

const PRIMARY_CLIENTS = ["opencode", "claude-code", "antigravity", "vscode", "cursor", "codex"];

const RULES_TARGET_MAP: Record<string, string> = {
  cursor: ".cursor/rules/ontograph.mdc",
  "claude-code": "CLAUDE.md",
  opencode: "AGENTS.md",
  codex: "AGENTS.md",
  vscode: ".github/copilot-instructions.md",
  antigravity: "GEMINI.md",
  "gemini-cli": "GEMINI.md",
  windsurf: ".windsurfrules",
  cline: ".clinerules",
  "roo-code": ".roorules",
  jetbrains: "AGENTS.md",
  devin: "AGENTS.md",
  generic: "AGENTS.md",
};

function detectOs(): OsKey {
  if (typeof navigator === "undefined") return "linux";
  const ua = (navigator.userAgent || "").toLowerCase();
  if (ua.includes("mac")) return "macos";
  if (ua.includes("win")) return "windows_wsl";
  return "linux";
}

function quoteShellPath(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "/path/to/your/project";
  if (/^[A-Za-z0-9_./~:-]+$/.test(trimmed)) return trimmed;
  return `'${trimmed.replace(/'/g, "'\\''")}'`;
}

export default function Installer() {
  const [osKey, setOsKey] = useState<OsKey>(() => detectOs());
  const [clientId, setClientId] = useState<string>("opencode");
  const [mode, setMode] = useState<ModeKey>("recommended");
  const [globalScope, setGlobalScope] = useState(false);
  const [projectPath, setProjectPath] = useState("");
  const [showOther, setShowOther] = useState(false);

  const plat = manifest.platforms[osKey];
  const client = useMemo(
    () => manifest.clients.find((c) => c.id === clientId) ?? manifest.clients[0],
    [clientId]
  );

  const primaryList = manifest.clients.filter((c) => PRIMARY_CLIENTS.includes(c.id));
  const otherList = manifest.clients.filter((c) => !PRIMARY_CLIENTS.includes(c.id));

  const isScripted = mode === "advanced";
  const supportsGlobalToggle =
    isScripted && client.default_scope === "project" && Boolean(client.global_path);
  const effectiveGlobal = client.default_scope === "global" || (supportsGlobalToggle && globalScope);
  const resolvedProject = quoteShellPath(projectPath);

  const installCommand = useMemo(() => {
    const firstLine = plat.install.recommended.split("\n")[0];
    return firstLine || 'uv tool install "git+https://github.com/itslokeshx/OntoGraph.git@v2"';
  }, [plat]);

  const setupCommand = useMemo(() => {
    if (!isScripted) return "ontograph setup";
    const parts = ["ontograph setup"];
    if (client.id !== "generic") parts.push(`--client ${client.id}`);
    parts.push(`--workspace ${resolvedProject}`);
    if (supportsGlobalToggle && globalScope) parts.push("--scope global");
    parts.push("--yes");
    return parts.join(" ");
  }, [isScripted, client.id, resolvedProject, supportsGlobalToggle, globalScope]);

  const targetConfigPath = effectiveGlobal
    ? (client.global_path ?? client.project_path ?? "editor MCP settings")
    : (client.project_path ? `${resolvedProject}/${client.project_path}` : (client.global_path ?? "editor MCP settings"));
  const rulesPath = `${resolvedProject}/${RULES_TARGET_MAP[client.id] ?? "AGENTS.md"}`;

  const capabilitySummary = client.native_hook_supported
    ? "Code search & context optimization + automatic terminal output compression"
    : "Code search & context optimization (CLI terminal fallback available via ontograph run)";

  return (
    <div className="og-glass" style={{ overflow: "hidden", minWidth: 0 }}>
      <div
        style={{
          padding: "1rem 1.25rem",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          flexWrap: "wrap",
          gap: "0.75rem",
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

        <div className="og-seg" role="tablist" aria-label="Setup mode">
          {(["recommended", "advanced"] as ModeKey[]).map((k) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={mode === k}
              className="og-seg-btn"
              onClick={() => setMode(k)}
            >
              {k === "recommended" ? "Guided setup (recommended)" : "Scripted / CI"}
            </button>
          ))}
        </div>
      </div>

      <div style={{ padding: "1.4rem 1.25rem", display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "1.45rem" }}>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "1.1rem", alignItems: "end" }}>
          <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "0.6rem" }}>
            <span style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>Preview your coding agent</span>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem" }}>
              {primaryList.map((c) => {
                const active = clientId === c.id;
                return (
                  <button
                    key={c.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setClientId(c.id)}
                    className="og-client-btn"
                  >
                    {c.name}
                  </button>
                );
              })}
              <button
                type="button"
                onClick={() => setShowOther((v) => !v)}
                aria-expanded={showOther}
                className="og-client-btn"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.3rem",
                }}
              >
                <span>More clients</span>
                <ChevronDown
                  size={14}
                  aria-hidden="true"
                  style={{
                    transform: showOther ? "rotate(180deg)" : "rotate(0deg)",
                    transition: "transform var(--dur-feedback) var(--ease-standard)",
                  }}
                />
              </button>
            </div>
            {showOther && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", paddingTop: "0.2rem" }}>
                {otherList.map((c) => {
                  const active = clientId === c.id;
                  return (
                    <button
                      key={c.id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setClientId(c.id)}
                      className="og-client-btn"
                      style={{ minHeight: "32px", paddingInline: "0.8rem", fontSize: "0.78rem" }}
                    >
                      {c.name}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {isScripted && (
            <div style={{ display: "grid", gap: "0.45rem", minWidth: 0 }}>
              <label htmlFor="og-project-path" style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
                Project folder to authorize <span style={{ color: "var(--text-dim)" }}>(optional)</span>
              </label>
              <input
                id="og-project-path"
                type="text"
                value={projectPath}
                onChange={(e) => setProjectPath(e.target.value)}
                placeholder="/path/to/your/project"
                spellCheck={false}
                autoComplete="off"
                className="font-mono"
                style={{
                  width: "100%",
                  minHeight: "38px",
                  padding: "0.45rem 0.75rem",
                  borderRadius: "var(--radius-md)",
                  border: "1px solid var(--border-strong)",
                  background: "var(--surface-sunk)",
                  color: "var(--text)",
                  fontSize: "0.8rem",
                }}
              />
            </div>
          )}
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "0.55rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", flexWrap: "wrap" }}>
              <span
                className="font-mono"
                style={{
                  fontSize: "0.72rem",
                  padding: "0.14rem 0.45rem",
                  borderRadius: "var(--radius-sm)",
                  background: "var(--signal-soft)",
                  color: "var(--signal-text)",
                  border: "1px solid var(--signal-line)",
                }}
              >
                Step 1
              </span>
              <span style={{ fontSize: "0.86rem", fontWeight: 500, color: "var(--text)" }}>
                Install OntoGraph once (v{manifest.version})
              </span>
              <span style={{ fontSize: "0.8rem", color: "var(--text-dim)" }}>
                Pre-PyPI source install via uv (becomes <code className="font-mono">uv tool install ontograph-mcp</code> after PyPI publish)
              </span>
            </div>
            <CopyButton text={installCommand} label="Copy Step 1" />
          </div>
          <pre className="og-code-well" style={{ margin: 0, padding: "0.95rem 1.1rem" }}>
            <code>{installCommand}</code>
          </pre>
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "0.55rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", flexWrap: "wrap" }}>
              <span
                className="font-mono"
                style={{
                  fontSize: "0.72rem",
                  padding: "0.14rem 0.45rem",
                  borderRadius: "var(--radius-sm)",
                  background: "var(--signal-soft)",
                  color: "var(--signal-text)",
                  border: "1px solid var(--signal-line)",
                }}
              >
                Step 2
              </span>
              <span style={{ fontSize: "0.86rem", fontWeight: 500, color: "var(--text)" }}>
                {isScripted ? `Configure ${client.name} non-interactively` : "Run guided setup once"}
              </span>
              <span style={{ fontSize: "0.8rem", color: "var(--text-dim)" }}>
                {isScripted
                  ? "Authorizes the folder, writes config & instructions, and verifies local runtime"
                  : "Detects your coding agents, asks which project folder to authorize, and verifies setup"}
              </span>
            </div>
            <CopyButton text={setupCommand} label="Copy Step 2" />
          </div>
          <pre className="og-code-well" style={{ margin: 0, padding: "0.95rem 1.1rem" }}>
            <code>{setupCommand}</code>
          </pre>
          {supportsGlobalToggle && (
            <label
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.5rem",
                fontSize: "0.81rem",
                color: "var(--text-muted)",
                cursor: "pointer",
                width: "fit-content",
                paddingTop: "0.15rem",
              }}
            >
              <input
                type="checkbox"
                checked={globalScope}
                onChange={(e) => setGlobalScope(e.target.checked)}
                style={{ accentColor: "var(--signal)" }}
              />
              <span>
                Write once to global {client.name} config (<code className="font-mono" style={{ fontSize: "0.76rem", color: "var(--structure-text)" }}>{client.global_path}</code>)
              </span>
            </label>
          )}
        </div>

        <div
          style={{
            display: "grid",
            gap: "1.25rem",
            gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
            paddingTop: "1rem",
            borderTop: "1px solid var(--border)",
            fontSize: "0.84rem",
          }}
        >
          <div style={{ minWidth: 0 }}>
            <p style={{ margin: "0 0 0.35rem", fontWeight: 500, color: "var(--text)" }}>Prerequisites ({plat.label})</p>
            <p style={{ margin: 0, color: "var(--text-muted)" }}>
              {plat.prerequisites.join(", ")}. {plat.note}
            </p>
          </div>
          <div style={{ minWidth: 0 }}>
            <p style={{ margin: "0 0 0.35rem", fontWeight: 500, color: "var(--text)" }}>What gets configured ({client.name})</p>
            <p style={{ margin: "0 0 0.3rem", color: "var(--text-muted)" }}>{capabilitySummary}</p>
            <p className="font-mono" style={{ margin: "0 0 0.18rem", fontSize: "0.74rem", color: "var(--text-dim)", wordBreak: "break-all" }}>
              Config: {targetConfigPath}
            </p>
            <p className="font-mono" style={{ margin: 0, fontSize: "0.74rem", color: "var(--text-dim)", wordBreak: "break-all" }}>
              Rules: {rulesPath}
            </p>
          </div>
          <div style={{ minWidth: 0 }}>
            <p style={{ margin: "0 0 0.35rem", fontWeight: 500, color: "var(--text)" }}>After setup</p>
            <p style={{ margin: 0, color: "var(--text-muted)" }}>
              {client.reload_hint} Check readiness any time with <code className="font-mono">ontograph status</code>. Then use normal prompts — no special commands required.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
