import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { Pause, Play, RotateCcw } from "lucide-react";
import HeroGraph from "./HeroGraph";

interface GraphNode {
  id: string;
  label: string;
  pos: [number, number, number];
  focal?: boolean;
  summary: string;
}

interface GraphEdge {
  from: string;
  to: string;
  rel: string;
  accent?: boolean;
}

const NODES: GraphNode[] = [
  { id: "ui", label: "CheckoutButton.tsx", pos: [-1.85, 0.72, 0.55], summary: "React component triggering checkout submission" },
  { id: "api", label: "api/payment.ts", pos: [-1.0, 0.2, 1.05], summary: "HTTP client posting to /api/payments" },
  { id: "route", label: "POST /api/payments", pos: [-0.15, -0.18, 0.58], focal: true, summary: "Route boundary linking client to backend" },
  { id: "ctrl", label: "paymentController.ts", pos: [0.78, 0.36, 0.2], summary: "Validates auth header and delegates chargeOrder" },
  { id: "auth", label: "authenticateUser()", pos: [0.22, 1.15, -0.45], summary: "Shared auth symbol inspected during impact analysis" },
  { id: "svc", label: "paymentService.ts", pos: [1.45, -0.18, -0.52], focal: true, summary: "Core domain logic orchestrating order state" },
  { id: "model", label: "models/Order.ts", pos: [1.05, -1.08, -0.92], summary: "Persistent Order entity accessed by chargeOrder" },
  { id: "test", label: "tests/payment.test.ts", pos: [-0.55, -1.08, -0.42], summary: "Unit test covering auth and order charging" },
  { id: "cfg", label: "authMiddleware.ts", pos: [-1.32, 1.05, -0.62], summary: "Session guard ahead of protected endpoints" },
  { id: "err", label: "HttpError", pos: [1.9, 0.85, 0.42], summary: "Typed error surfaced in runtime stack traces" },
  { id: "idx", label: "index.ts", pos: [-1.72, -0.62, -0.1], summary: "Application entry point registering routes" },
];

const EDGES: GraphEdge[] = [
  { from: "ui", to: "api", rel: "UI_LINK", accent: true },
  { from: "api", to: "route", rel: "HTTP_LINK", accent: true },
  { from: "route", to: "ctrl", rel: "CALLS", accent: true },
  { from: "ctrl", to: "auth", rel: "CALLS" },
  { from: "ctrl", to: "svc", rel: "IMPORTS", accent: true },
  { from: "svc", to: "model", rel: "ACCESSES_DATA", accent: true },
  { from: "svc", to: "err", rel: "CALLS" },
  { from: "test", to: "svc", rel: "TESTS" },
  { from: "test", to: "auth", rel: "TESTS" },
  { from: "idx", to: "route", rel: "CONTAINS" },
  { from: "cfg", to: "auth", rel: "IMPORTS" },
  { from: "cfg", to: "ctrl", rel: "IMPORTS" },
  { from: "idx", to: "ui", rel: "IMPORTS" },
];

const DEFAULT_ROT = { x: 0.22, y: -0.32 };

export default function ThreeHeroGraph() {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const labelLayerRef = useRef<HTMLDivElement | null>(null);
  const rotRef = useRef({ ...DEFAULT_ROT });
  const targetParallaxRef = useRef({ x: 0, y: 0 });
  const dragRef = useRef({ active: false, x: 0, y: 0 });
  const visibleRef = useRef(true);
  const hoverIdRef = useRef<string | null>(null);

  const [webglFailed, setWebglFailed] = useState(false);
  const [paused, setPaused] = useState(false);
  const [reduced, setReduced] = useState(false);
  const [selectedId, setSelectedId] = useState("svc");
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => {
      setReduced(mq.matches);
      if (mq.matches) setPaused(true);
    };
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  useEffect(() => {
    const mount = mountRef.current;
    const labelLayer = labelLayerRef.current;
    if (!mount || !labelLayer) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
    } catch {
      setWebglFailed(true);
      return;
    }

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    camera.position.set(0, 0, 7.2);

    const group = new THREE.Group();
    scene.add(group);

    // Subtle spatial architectural star-field/lattice points orbiting far behind the core graph
    const dotCount = 110;
    const dotPos = new Float32Array(dotCount * 3);
    for (let i = 0; i < dotCount; i++) {
      // Deterministic golden-spiral shell distribution (no Math.random SSR mismatch).
      const t = i / dotCount;
      const phi = Math.acos(1 - 2 * t);
      const theta = Math.PI * (1 + Math.sqrt(5)) * i;
      const radius = 2.85 + ((i * 37) % 13) * 0.07;
      dotPos[i * 3] = radius * Math.sin(phi) * Math.cos(theta);
      dotPos[i * 3 + 1] = radius * Math.cos(phi) * 0.78;
      dotPos[i * 3 + 2] = radius * Math.sin(phi) * Math.sin(theta);
    }
    const dotGeo = new THREE.BufferGeometry();
    dotGeo.setAttribute("position", new THREE.BufferAttribute(dotPos, 3));
    const dotMat = new THREE.PointsMaterial({ size: 0.032, transparent: true, opacity: 0.28 });
    const dotCloud = new THREE.Points(dotGeo, dotMat);
    group.add(dotCloud);

    // Subtle scientific orbital rings
    const ringGeo = new THREE.RingGeometry(2.38, 2.392, 96);
    const ringMat = new THREE.MeshBasicMaterial({ side: THREE.DoubleSide, transparent: true, opacity: 0.35 });
    const ringA = new THREE.Mesh(ringGeo, ringMat);
    ringA.rotation.x = Math.PI * 0.42;
    ringA.rotation.y = 0.25;
    group.add(ringA);

    const ringB = new THREE.Mesh(ringGeo, ringMat.clone());
    ringB.scale.setScalar(0.84);
    ringB.rotation.x = -Math.PI * 0.36;
    ringB.rotation.z = 0.35;
    group.add(ringB);

    // Nodes
    const nodeMeshes = new Map<string, THREE.Mesh>();
    const nodeHalos = new Map<string, THREE.Mesh>();
    const baseSphere = new THREE.SphereGeometry(0.11, 20, 20);
    const focalSphere = new THREE.SphereGeometry(0.145, 24, 24);
    const haloGeo = new THREE.RingGeometry(0.21, 0.245, 32);

    const nodeById = new Map(NODES.map((n) => [n.id, n]));
    for (const n of NODES) {
      const mat = new THREE.MeshBasicMaterial({ color: 0x24231f });
      const mesh = new THREE.Mesh(n.focal ? focalSphere : baseSphere, mat);
      mesh.position.set(...n.pos);
      mesh.userData = { id: n.id };
      group.add(mesh);
      nodeMeshes.set(n.id, mesh);

      const hMat = new THREE.MeshBasicMaterial({
        color: 0xb94f32,
        side: THREE.DoubleSide,
        transparent: true,
        opacity: n.id === selectedRef.current ? 0.65 : 0.0,
      });
      const halo = new THREE.Mesh(haloGeo, hMat);
      halo.position.set(...n.pos);
      group.add(halo);
      nodeHalos.set(n.id, halo);
    }

    // Edges + GLSL-like flowing signal pulses along focal accent edges
    const edgeLines: Array<{ edge: GraphEdge; line: THREE.Line; mat: THREE.LineBasicMaterial }> = [];
    const pulsePackets: Array<{ a: THREE.Vector3; b: THREE.Vector3; phase: number; mesh: THREE.Mesh }> = [];
    const pulseGeo = new THREE.SphereGeometry(0.048, 12, 12);

    for (let i = 0; i < EDGES.length; i++) {
      const edge = EDGES[i];
      const na = nodeById.get(edge.from)!;
      const nb = nodeById.get(edge.to)!;
      const va = new THREE.Vector3(...na.pos);
      const vb = new THREE.Vector3(...nb.pos);
      const geo = new THREE.BufferGeometry().setFromPoints([va, vb]);
      const mat = new THREE.LineBasicMaterial({ color: 0x68665f, transparent: true, opacity: 0.35 });
      const line = new THREE.Line(geo, mat);
      group.add(line);
      edgeLines.push({ edge, line, mat });

      if (edge.accent) {
        const pm = new THREE.MeshBasicMaterial({ color: 0xb94f32, transparent: true, opacity: 0.85 });
        const pkt = new THREE.Mesh(pulseGeo, pm);
        group.add(pkt);
        pulsePackets.push({ a: va, b: vb, phase: i * 0.22, mesh: pkt });
      }
    }

    // Crisp projected DOM labels for connected/focal nodes
    const labelEls = new Map<string, HTMLSpanElement>();
    labelLayer.innerHTML = "";
    for (const n of NODES) {
      const span = document.createElement("span");
      span.className = "font-mono";
      span.style.cssText =
        "position:absolute;left:0;top:0;font-size:11px;line-height:1.2;padding:2px 5px;border-radius:4px;white-space:nowrap;pointer-events:none;transform:translate(-9999px,-9999px);transition:opacity 150ms cubic-bezier(0.2,0,0,1);";
      labelLayer.appendChild(span);
      labelEls.set(n.id, span);
    }

    // Graph showcase is intentionally #080808 in both modes, so always use crisp light graph tokens.
    const readThemeColors = () => {
      const s = getComputedStyle(document.documentElement);
      const ink = new THREE.Color(s.getPropertyValue("--graph-ink").trim() || "#FAF9F5");
      const muted = new THREE.Color(s.getPropertyValue("--graph-muted").trim() || "#B8B7B0");
      const border = new THREE.Color(s.getPropertyValue("--graph-border").trim() || "#2C2C29");
      const accent = new THREE.Color(s.getPropertyValue("--accent-clay").trim() || "#D97757");
      const surface = s.getPropertyValue("--graph-bg").trim() || "#080808";
      const textCss = s.getPropertyValue("--graph-ink").trim() || "#FAF9F5";
      const mutedCss = s.getPropertyValue("--graph-muted").trim() || "#B8B7B0";
      return { ink, muted, border, accent, surface, textCss, mutedCss };
    };
    // Cache colors and refresh only on theme toggle — never call getComputedStyle inside rAF!
    let cachedColors = readThemeColors();
    const themeObs = new MutationObserver(() => {
      cachedColors = readThemeColors();
    });
    themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    const raycaster = new THREE.Raycaster();
    const ptr = new THREE.Vector2();
    const tempV = new THREE.Vector3();
    let width = 480;
    let height = 380;

    const resize = () => {
      const rect = mount.getBoundingClientRect();
      width = Math.max(260, Math.floor(rect.width));
      height = Math.max(260, Math.floor(rect.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      const narrow = width < 480;
      camera.position.z = narrow ? 8.6 : 6.7;
      camera.updateProjectionMatrix();
    };
    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    mount.appendChild(renderer.domElement);

    const onPointerMove = (e: PointerEvent) => {
      const rect = mount.getBoundingClientRect();
      const nx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1;
      const ny = -(((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1);
      targetParallaxRef.current = { x: ny * 0.14, y: nx * 0.2 };
      if (dragRef.current.active) {
        rotRef.current.y += (e.clientX - dragRef.current.x) * 0.008;
        rotRef.current.x = Math.max(-0.9, Math.min(0.9, rotRef.current.x + (e.clientY - dragRef.current.y) * 0.007));
        dragRef.current.x = e.clientX;
        dragRef.current.y = e.clientY;
        return;
      }
      ptr.set(nx, ny);
      raycaster.setFromCamera(ptr, camera);
      const hits = raycaster.intersectObjects(Array.from(nodeMeshes.values()));
      hoverIdRef.current = hits.length ? String(hits[0].object.userData.id) : null;
      mount.style.cursor = hoverIdRef.current ? "pointer" : dragRef.current.active ? "grabbing" : "grab";
    };

    const onPointerDown = (e: PointerEvent) => {
      dragRef.current = { active: true, x: e.clientX, y: e.clientY };
      mount.setPointerCapture(e.pointerId);
    };

    const onPointerUp = (e: PointerEvent) => {
      dragRef.current.active = false;
      const rect = mount.getBoundingClientRect();
      ptr.set(
        ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1,
        -(((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1)
      );
      raycaster.setFromCamera(ptr, camera);
      const hits = raycaster.intersectObjects(Array.from(nodeMeshes.values()));
      if (hits.length) setSelectedId(String(hits[0].object.userData.id));
    };

    const onLeave = () => {
      hoverIdRef.current = null;
      dragRef.current.active = false;
      targetParallaxRef.current = { x: 0, y: 0 };
    };

    mount.addEventListener("pointermove", onPointerMove);
    mount.addEventListener("pointerdown", onPointerDown);
    mount.addEventListener("pointerup", onPointerUp);
    mount.addEventListener("pointerleave", onLeave);

    const ro = new ResizeObserver(resize);
    ro.observe(mount);
    const io = new IntersectionObserver(
      (entries) => {
        visibleRef.current = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.05 }
    );
    io.observe(mount);

    let raf = 0;
    const t0 = performance.now();
    const render = (now: number) => {
      // Always render once when visible; avoid waking up heavy allocators on scroll-back.
      if (visibleRef.current || !reduced) {
        if (!visibleRef.current) {
          raf = window.requestAnimationFrame(render);
          return;
        }
        const dtSec = (now - t0) * 0.001;
        if (!paused && !reduced && !dragRef.current.active) {
          rotRef.current.y += 0.0022;
          dotCloud.rotation.y -= 0.0009;
        }
        group.rotation.x += (rotRef.current.x + targetParallaxRef.current.x - group.rotation.x) * 0.08;
        group.rotation.y += (rotRef.current.y + targetParallaxRef.current.y - group.rotation.y) * 0.08;

        const c = cachedColors;
        dotMat.color.copy(c.muted);
        ringMat.color.copy(c.border);
        (ringB.material as THREE.MeshBasicMaterial).color.copy(c.border);

        const active = hoverIdRef.current ?? selectedRef.current;
        for (const { edge, mat } of edgeLines) {
          const connected = edge.from === active || edge.to === active;
          mat.color.copy(connected || edge.accent ? c.accent : c.muted);
          mat.opacity = connected ? 0.95 : edge.accent ? 0.36 : 0.24;
        }

        for (const pkt of pulsePackets) {
          const u = reduced ? 0.5 : (dtSec * 0.32 + pkt.phase) % 1;
          pkt.mesh.position.lerpVectors(pkt.a, pkt.b, u);
          (pkt.mesh.material as THREE.MeshBasicMaterial).color.copy(c.accent);
        }

        for (const n of NODES) {
          const mesh = nodeMeshes.get(n.id)!;
          const halo = nodeHalos.get(n.id)!;
          const isActive = n.id === active;
          const isNeighbor = EDGES.some(
            (e) => (e.from === active && e.to === n.id) || (e.to === active && e.from === n.id)
          );
          (mesh.material as THREE.MeshBasicMaterial).color.copy(isActive || n.focal ? c.accent : c.ink);
          halo.lookAt(camera.position);
          const hm = halo.material as THREE.MeshBasicMaterial;
          hm.color.copy(c.accent);
          hm.opacity = isActive ? 0.72 + (reduced ? 0 : Math.sin(dtSec * 3.0) * 0.16) : 0;

          const span = labelEls.get(n.id)!;
          const show = isActive || isNeighbor || Boolean(n.focal);
          if (!show) {
            span.style.opacity = "0";
            continue;
          }
          mesh.getWorldPosition(tempV);
          tempV.project(camera);
          const narrow = width < 480;
          const txt = narrow ? (n.label.split("/").pop() ?? n.label) : n.label;
          span.textContent = txt;
          const sx = (tempV.x * 0.5 + 0.5) * width;
          const sy = (-tempV.y * 0.5 + 0.5) * height;
          const flipLeft = n.id === "route" || n.id === "test" || sx > width * 0.66;
          const yOffset = n.id === "model" ? 16 : n.id === "route" ? 14 : -9;
          const clampedY = Math.max(10, Math.min(height - 22, sy + yOffset));
          if (flipLeft) {
            span.style.left = "auto";
            span.style.right = `${Math.max(10, width - sx + 12).toFixed(1)}px`;
            span.style.top = `${clampedY.toFixed(1)}px`;
            span.style.transform = "none";
          } else {
            span.style.right = "auto";
            span.style.left = `${Math.max(10, Math.min(width - 130, sx + 12)).toFixed(1)}px`;
            span.style.top = `${clampedY.toFixed(1)}px`;
            span.style.transform = "none";
          }
          span.style.background = `color-mix(in srgb, ${c.surface} 90%, transparent)`;
          span.style.color = isActive ? c.textCss : c.mutedCss;
          span.style.fontWeight = isActive ? "500" : "400";
          span.style.fontSize = narrow ? "10px" : "11px";
          span.style.opacity = "1";
        }

        renderer.render(scene, camera);
      }
      raf = window.requestAnimationFrame(render);
    };

    resize();
    raf = window.requestAnimationFrame(render);

    return () => {
      window.cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
      themeObs.disconnect();
      mount.removeEventListener("pointermove", onPointerMove);
      mount.removeEventListener("pointerdown", onPointerDown);
      mount.removeEventListener("pointerup", onPointerUp);
      mount.removeEventListener("pointerleave", onLeave);
      renderer.dispose();
      if (renderer.domElement.parentNode === mount) mount.removeChild(renderer.domElement);
    };
  }, [paused, reduced]);

  if (webglFailed) {
    return <HeroGraph />;
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      rotRef.current.y -= 0.16;
      setPaused(true);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      rotRef.current.y += 0.16;
      setPaused(true);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      rotRef.current.x = Math.max(-0.9, rotRef.current.x - 0.12);
      setPaused(true);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      rotRef.current.x = Math.min(0.9, rotRef.current.x + 0.12);
      setPaused(true);
    } else if (e.key.toLowerCase() === "r") {
      rotRef.current = { ...DEFAULT_ROT };
    }
  }

  const selected = NODES.find((n) => n.id === selectedId) ?? NODES[5];
  const connectedCount = EDGES.filter((e) => e.from === selected.id || e.to === selected.id).length;

  return (
    <div className="og-panel" style={{ display: "flex", flexDirection: "column", overflow: "hidden", minWidth: 0 }}>
      <div
        style={{
          position: "relative",
          width: "100%",
          height: "clamp(300px, 35vw, 405px)",
          background: "var(--graph-bg)",
        }}
      >
        <div
          ref={mountRef}
          tabIndex={0}
          role="img"
          aria-label="Interactive WebGL 3D dependency graph. Drag or use arrow keys to rotate, click nodes to inspect edges."
          onKeyDown={handleKeyDown}
          style={{ width: "100%", height: "100%", touchAction: "none", cursor: "grab" }}
        />
        <div
          ref={labelLayerRef}
          aria-hidden="true"
          style={{ position: "absolute", inset: 0, pointerEvents: "none", overflow: "hidden" }}
        />
        <div style={{ position: "absolute", top: "12px", right: "12px", display: "flex", gap: "6px" }}>
          <button
            type="button"
            onClick={() => setPaused((p) => !p)}
            aria-label={paused ? "Resume 3D graph rotation" : "Pause 3D graph rotation"}
            style={{
              width: "34px",
              height: "34px",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--graph-border)",
              background: "rgba(31, 31, 29, 0.85)",
              color: "var(--graph-ink)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            {paused ? <Play size={14} aria-hidden="true" /> : <Pause size={14} aria-hidden="true" />}
          </button>
          <button
            type="button"
            onClick={() => {
              rotRef.current = { ...DEFAULT_ROT };
              setSelectedId("svc");
            }}
            aria-label="Reset 3D graph view"
            style={{
              width: "34px",
              height: "34px",
              borderRadius: "var(--radius-md)",
              border: "1px solid var(--graph-border)",
              background: "rgba(31, 31, 29, 0.85)",
              color: "var(--graph-ink)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            <RotateCcw size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      <div
        style={{
          borderTop: "1px solid var(--border)",
          background: "var(--surface-sunk)",
          padding: "0.85rem 1rem",
          display: "grid",
          gap: "0.45rem",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "0.75rem", flexWrap: "wrap" }}>
          <span className="font-mono" style={{ fontSize: "0.82rem", fontWeight: 500 }}>
            {selected.label}
          </span>
          <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
            {connectedCount} direct {connectedCount === 1 ? "edge" : "edges"} · WebGL 3D graph
          </span>
        </div>
        <p style={{ margin: 0, fontSize: "0.82rem", color: "var(--text-muted)" }}>{selected.summary}</p>
        <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", paddingTop: "0.1rem" }}>
          {NODES.filter((n) => ["ui", "route", "svc", "model", "test"].includes(n.id)).map((n) => (
            <button
              key={n.id}
              type="button"
              onClick={() => setSelectedId(n.id)}
              aria-pressed={selectedId === n.id}
              className="font-mono"
              style={{
                fontSize: "0.72rem",
                padding: "0.2rem 0.5rem",
                minHeight: "28px",
                borderRadius: "var(--radius-sm)",
                border: `1px solid ${selectedId === n.id ? "var(--accent)" : "var(--border)"}`,
                background: selectedId === n.id ? "var(--accent-soft)" : "var(--surface)",
                color: selectedId === n.id ? "var(--accent-text)" : "var(--text-muted)",
                cursor: "pointer",
              }}
            >
              {n.label.split("/").pop()}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
