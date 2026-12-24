import { useState } from "react";
import { Check, Copy } from "lucide-react";

interface Props {
  text: string;
  label?: string;
  compact?: boolean;
}

export default function CopyButton({ text, label = "Copy", compact = false }: Props) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  }

  return (
    <button
      type="button"
      onClick={handleCopy}
      aria-label={copied ? "Copied to clipboard" : `${label} command`}
      className="og-btn og-btn-secondary"
      style={{
        minHeight: compact ? "34px" : "38px",
        paddingInline: compact ? "0.65rem" : "0.9rem",
        fontSize: "0.8125rem",
        whiteSpace: "nowrap",
        position: "relative",
      }}
    >
      <span
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          width: "14px",
          height: "14px",
          position: "relative",
        }}
      >
        <Copy
          size={14}
          aria-hidden="true"
          style={{
            position: "absolute",
            transition: "opacity var(--dur-feedback) var(--ease-standard), transform var(--dur-feedback) var(--ease-standard)",
            opacity: copied ? 0 : 1,
            transform: copied ? "scale(0.35)" : "scale(1)",
          }}
        />
        <Check
          size={14}
          aria-hidden="true"
          style={{
            position: "absolute",
            color: "var(--structure-text)",
            transition: "opacity var(--dur-feedback) var(--ease-standard), transform var(--dur-feedback) var(--ease-standard)",
            opacity: copied ? 1 : 0,
            transform: copied ? "scale(1)" : "scale(0.35)",
          }}
        />
      </span>
      <span>{copied ? "Copied" : label}</span>
      <span className="sr-only" aria-live="polite">
        {copied ? "Command copied to clipboard" : ""}
      </span>
    </button>
  );
}
