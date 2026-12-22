import { useRef, useState, type ReactNode } from "react";

interface Props {
  children: ReactNode;
  className?: string;
  style?: React.CSSProperties;
}

/** Aceternity / Magic UI-inspired mouse-tracking warm spotlight card. */
export default function SpotlightCard({ children, className = "", style }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [pos, setPos] = useState({ x: 50, y: 50, active: false });

  function handleMove(e: React.PointerEvent<HTMLDivElement>) {
    const el = ref.current;
    if (!el || e.pointerType === "touch") return;
    const rect = el.getBoundingClientRect();
    setPos({
      x: ((e.clientX - rect.left) / Math.max(1, rect.width)) * 100,
      y: ((e.clientY - rect.top) / Math.max(1, rect.height)) * 100,
      active: true,
    });
  }

  return (
    <div
      ref={ref}
      className={`og-panel og-spotlight-card ${className}`}
      onPointerMove={handleMove}
      onPointerLeave={() => setPos((p) => ({ ...p, active: false }))}
      style={{
        position: "relative",
        overflow: "hidden",
        ...style,
      }}
    >
      <div
        aria-hidden="true"
        style={{
          position: "absolute",
          inset: 0,
          pointerEvents: "none",
          opacity: pos.active ? 1 : 0,
          transition: "opacity 240ms cubic-bezier(0.2, 0, 0, 1)",
          background: `radial-gradient(360px circle at ${pos.x}% ${pos.y}%, var(--spotlight-tint), transparent 62%)`,
        }}
      />
      <div style={{ position: "relative", zIndex: 1, height: "100%", display: "contents" }}>
        {children}
      </div>
    </div>
  );
}
