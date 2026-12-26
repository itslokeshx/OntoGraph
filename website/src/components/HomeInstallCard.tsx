import { useEffect, useMemo, useState } from "react";
import manifest from "../data/install_manifest.json";
import CopyButton from "./CopyButton";

type OsKey = "linux" | "macos" | "windows_wsl";

function detectClientOs(): OsKey {
  if (typeof navigator === "undefined") return "linux";
  const ua = (navigator.userAgent || "").toLowerCase();
  if (ua.includes("mac")) return "macos";
  if (ua.includes("win")) return "windows_wsl";
  return "linux";
}

export default function HomeInstallCard() {
  const [osKey, setOsKey] = useState<OsKey>("linux");

  useEffect(() => {
    setOsKey(detectClientOs());
  }, []);

  const plat = manifest.platforms[osKey];
  const { step1, step2, both } = useMemo(() => {
    const lines = plat.install.recommended
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    const c1 = lines[0] ?? "uv tool install ontograph-mcp";
    const c2 = lines[1] ?? "ontograph setup";
    return { step1: c1, step2: c2, both: `${c1}\n${c2}` };
  }, [plat]);

  return (
    <div
      className="og-glass"
      style={{
        maxWidth: "820px",
        marginInline: "auto",
        padding: "clamp(1.5rem, 3.6vw, 2.65rem)",
        display: "grid",
        gridTemplateColumns: "minmax(0, 1fr)",
        gap: "1.35rem",
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-end",
          gap: "1rem",
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "grid", gap: "0.4rem", minWidth: 0 }}>
          <h2 style={{ fontSize: "var(--text-h2)", lineHeight: 1.06, margin: 0 }}>
            Install once.<br />
            <span className="og-muted-line">Code as usual.</span>
          </h2>
          <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: "0.95rem", maxWidth: "48ch" }}>
            Select your coding agents and authorize your coding projects folder during <code className="font-mono">ontograph setup</code>. No per-prompt switching.
          </p>
        </div>

        <div className="og-tabs-quiet" role="tablist" aria-label="Operating system">
          {(["linux", "macos", "windows_wsl"] as OsKey[]).map((k) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={osKey === k}
              className="og-tab-quiet"
              onClick={() => setOsKey(k)}
            >
              {manifest.platforms[k].label}
            </button>
          ))}
        </div>
      </div>

      <div
        style={{
          borderRadius: "var(--radius-md)",
          backgroundColor: "var(--surface-sunk)",
          border: "1px solid var(--border)",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            padding: "0.75rem 1rem",
            borderBottom: "1px solid var(--border)",
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "baseline", gap: "0.7rem", minWidth: 0, flex: "1 1 260px" }}>
            <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--signal-text)", flexShrink: 0 }}>
              01
            </span>
            <code className="font-mono" style={{ fontSize: "0.82rem", color: "var(--text)", overflowWrap: "anywhere" }}>
              {step1}
            </code>
          </div>
          <CopyButton text={step1} label="Copy" compact />
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            padding: "0.75rem 1rem",
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "baseline", gap: "0.7rem", minWidth: 0, flex: "1 1 260px" }}>
            <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--signal-text)", flexShrink: 0 }}>
              02
            </span>
            <code className="font-mono" style={{ fontSize: "0.82rem", color: "var(--text)", overflowWrap: "anywhere" }}>
              {step2}
            </code>
          </div>
          <CopyButton text={step2} label="Copy" compact />
        </div>
      </div>

      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.85rem",
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "0.65rem", flexWrap: "wrap" }}>
          <CopyButton text={both} label="Copy both" />
          <a href="/setup" className="og-btn og-btn-primary og-btn-sm">
            <span>All 13 clients</span>
            <span className="og-arrow" aria-hidden="true">→</span>
          </a>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
          <a href="/docs/quickstart" className="og-inline-link" style={{ fontSize: "0.8rem" }}>
            <span>Prerequisites &amp; verification</span>
            <span className="og-arrow" aria-hidden="true">→</span>
          </a>
        </div>
      </div>

      <div
        style={{
          paddingTop: "0.85rem",
          borderTop: "1px solid var(--border)",
          display: "grid",
          gap: "0.35rem",
          fontSize: "0.78rem",
          color: "var(--text-muted)",
          lineHeight: 1.55,
        }}
      >
        <p style={{ margin: 0 }}>
          <strong style={{ fontWeight: 500, color: "var(--text-secondary)" }}>
            {plat.label} ({plat.support}):
          </strong>{" "}
          {plat.prerequisites.join(" · ")}. {plat.note}
        </p>
        {manifest.pypi_published && (
          <p style={{ margin: 0, color: "var(--text-dim)" }}>
            Available on PyPI as{" "}
            <a
              href={`https://pypi.org/project/ontograph-mcp/${manifest.version}/`}
              style={{ color: "var(--structure-text)", textDecoration: "underline" }}
            >
              ontograph-mcp {manifest.version}
            </a>
            . Upgrade anytime with{" "}
            <code className="font-mono" style={{ color: "var(--structure-text)" }}>
              {manifest.upgrade_command}
            </code>
            .
          </p>
        )}
      </div>
    </div>
  );
}
