import { useEffect, useRef, useState } from "react";
import { Pause, Play } from "lucide-react";
import OrbitPosterSvg from "./OrbitPosterSvg";
import { OrbitController } from "./OrbitController";

export default function OrbitSculpture() {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const hitRef = useRef<HTMLDivElement | null>(null);
  const controllerRef = useRef<OrbitController | null>(null);

  const [webglReady, setWebglReady] = useState(false);
  const [fallback, setFallback] = useState(false);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    const host = hostRef.current;
    const canvas = canvasRef.current;
    const hit = hitRef.current;
    if (!host || !canvas || !hit) return;

    const heroEl = (host.closest("[data-orbit-hero]") as HTMLElement | null) ?? host;

    const ctrl = new OrbitController(canvas, host, heroEl, hit, host, {
      onReady: () => {
        setFallback(false);
        setWebglReady(true);
      },
      onFallback: () => {
        setWebglReady(false);
        setFallback(true);
      },
    });
    controllerRef.current = ctrl;
    ctrl.start();

    return () => {
      ctrl.dispose();
      controllerRef.current = null;
    };
  }, []);

  const togglePause = () => {
    setPaused((prev) => {
      const next = !prev;
      controllerRef.current?.setPaused(next);
      return next;
    });
  };

  return (
    <div ref={hostRef} className="og-orbit-layer" data-orbit-root="1">
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        className="og-orbit-canvas"
        style={{
          opacity: webglReady && !fallback ? 1 : 0,
        }}
      />

      <div className="og-container og-orbit-grid-shell">
        <div className="og-orbit-spacer" aria-hidden="true" />
        <div className="og-orbit-slot">
          <div
            ref={hitRef}
            className="og-orbit-hit"
            role="img"
            aria-label="Interactive three-dimensional OntoGraph Orbit filament sculpture. Click to emit a golden signal wave, drag to rotate, double-click for dependency graph, or triple-click for logo."
          >
            <OrbitPosterSvg visible={!webglReady || fallback} />
          </div>

          {webglReady && !fallback && (
            <button
              type="button"
              onClick={togglePause}
              aria-pressed={paused}
              aria-label={paused ? "Resume orbit motion" : "Pause orbit motion"}
              className="og-orbit-pause"
            >
              {paused ? <Play size={12} aria-hidden="true" /> : <Pause size={12} aria-hidden="true" />}
              <span>{paused ? "Play" : "Pause"}</span>
            </button>
          )}
        </div>
      </div>

      <style>{`
        .og-orbit-layer {
          position: absolute;
          inset: 0;
          pointer-events: none;
          z-index: 1;
        }
        .og-orbit-canvas {
          position: absolute;
          inset: 0;
          width: 100%;
          height: 100%;
          display: block;
          pointer-events: none;
          transition: opacity 220ms cubic-bezier(0.22, 1, 0.36, 1);
        }
        .og-orbit-grid-shell {
          height: 100%;
          display: grid;
          grid-template-columns: minmax(0, 54%) minmax(0, 46%);
          align-items: center;
          padding-top: calc(var(--header-h) + clamp(1.2rem, 3vw, 2.5rem));
          padding-bottom: clamp(2.5rem, 6vw, 4.5rem);
        }
        .og-orbit-slot {
          position: relative;
          display: flex;
          align-items: center;
          justify-content: center;
          justify-self: end;
          width: clamp(300px, 27.5vw, 468px);
          height: clamp(300px, 27.5vw, 468px);
          margin-right: clamp(0px, 1.5vw, 24px);
          transform: translateY(-3%);
        }
        .og-orbit-hit {
          width: 100%;
          height: 100%;
          border-radius: 50%;
          pointer-events: auto;
          cursor: grab;
          touch-action: pan-y;
          user-select: none;
          -webkit-user-select: none;
        }
        .og-orbit-pause {
          position: absolute;
          right: 0.35rem;
          bottom: 0.35rem;
          pointer-events: auto;
          display: inline-flex;
          align-items: center;
          gap: 0.3rem;
          padding: 0.25rem 0.55rem;
          border-radius: 999px;
          border: 1px solid var(--border);
          background: rgba(6, 10, 22, 0.78);
          color: var(--text-muted);
          font-family: var(--font-mono);
          font-size: 0.68rem;
          cursor: pointer;
          opacity: 0;
          transition: opacity 160ms ease, color 160ms ease, border-color 160ms ease;
        }
        .og-orbit-pause:focus-visible,
        .og-orbit-pause[aria-pressed="true"] {
          opacity: 0.9;
        }
        .og-orbit-pause:hover,
        .og-orbit-pause:focus-visible {
          color: var(--text);
          border-color: var(--border-strong);
        }
        @media (max-width: 1080px) {
          .og-orbit-slot {
            width: clamp(260px, 31vw, 390px);
            height: clamp(260px, 31vw, 390px);
            margin-right: 0;
          }
        }
        @media (max-width: 899px) {
          .og-orbit-layer {
            position: relative;
            inset: auto;
            width: 100%;
            height: clamp(255px, 68vw, 360px);
            margin-top: 0.75rem;
          }
          .og-orbit-canvas {
            position: absolute;
            width: 100%;
            height: 100%;
          }
          .og-orbit-grid-shell {
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 0 !important;
          }
          .og-orbit-spacer {
            display: none;
          }
          .og-orbit-slot {
            justify-self: center;
            width: clamp(245px, 64vw, 340px);
            height: clamp(245px, 64vw, 340px);
            margin: 0 auto;
            transform: none;
          }
        }
      `}</style>
    </div>
  );
}
