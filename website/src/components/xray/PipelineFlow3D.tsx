import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Pause, Play, RotateCcw, SkipBack, SkipForward } from "lucide-react";
import rawTrace from "../../data/demo-trace.json";
import type { DemoTrace } from "./xrayTypes";

const TRACE = rawTrace as unknown as DemoTrace;

interface PipelineStage {
  index: number;
  code: string;
  title: string;
  subtitle: string;
  metric: string;
  colorHex: number;
  accentCss: string;
  position: [number, number, number];
  cameraOffset: [number, number, number];
  details: string[];
  showPacket?: boolean;
}

const STAGES: PipelineStage[] = [
  {
    index: 0,
    code: "01",
    title: "SQLite Index",
    subtitle: "Offline AST extraction, FTS5 lexical index, and immutable OGCSR v1 graph.",
    metric: "13.7 s / 50K cold · 62–107 ms dirty sync",
    colorHex: 0x86c5ff,
    accentCss: "var(--structure-text)",
    position: [-5.4, 0.25, 0.0],
    cameraOffset: [-4.9, 1.35, 5.4],
    details: [
      "Parallel Tree-sitter ASTs (Python, JS/TS) + Universal Tags across 11 extra languages.",
      "Directory-Merkle + git dirty-path fast sync with Linux inotify watching.",
      "SHA-256 content-addressed source cache; strictly read-only on target files.",
    ],
  },
  {
    index: 1,
    code: "02",
    title: "Pure-NumPy GNN",
    subtitle: "Sparse 126,151-param Rel-GATv2 ranks candidates locally without PyTorch.",
    metric: "10.54 ms cold init · 63.36 MiB RSS · torch=False",
    colorHex: 0xff9c54,
    accentCss: "var(--amber)",
    position: [-2.7, -0.2, 0.45],
    cameraOffset: [-2.4, 1.2, 5.1],
    details: [
      "Exact float32 NumPy/SciPy forward pass (max parity diff 2.44e-6 vs PyTorch).",
      "40-slot frozen features-v1 combining lexical, anchor, and typed graph topology.",
      "Zero-ML light_c1 and optional lgb_tuned fallbacks with explicit policy reporting.",
    ],
  },
  {
    index: 2,
    code: "03",
    title: "Multi-Method Pack",
    subtitle: "Behavioral AST selector and concave knapsack compile connected symbols.",
    metric: "1-hop callers/callees + branch folding",
    colorHex: 0xff5d2e,
    accentCss: "var(--signal-text)",
    position: [0.0, 0.3, -0.2],
    cameraOffset: [0.0, 1.25, 4.95],
    details: [
      "Auto-bundles primary behavioral handlers with compact 1-hop intra/cross-file callees.",
      "Folds unrelated sibling blocks into exact line-numbered expand_context handles.",
      "Suppresses test files and passive type noise unless explicitly requested.",
    ],
  },
  {
    index: 3,
    code: "04",
    title: "≤ 9.8 KiB Zero-Spill Markdown",
    subtitle: "Token-native wire format stays strictly below the 10 KiB client disk-spill cap.",
    metric: "0 extra disk-spill turns · -28%+ BPE vs JSON",
    colorHex: 0xf7f8fa,
    accentCss: "var(--text)",
    position: [2.7, -0.15, 0.35],
    cameraOffset: [2.5, 1.15, 5.05],
    details: [
      "Compiles redacted source excerpts and exact 1-based line ranges into clean Markdown.",
      "Avoids client stdout-to-file spill (>10 KiB) that otherwise forces an extra read turn.",
      "Records delivered ranges post-pack so repeat queries never resend identical lines.",
    ],
    showPacket: true,
  },
  {
    index: 4,
    code: "05",
    title: "Coding Agent",
    subtitle: "Delivers verified code straight into your MCP host on Call 1.",
    metric: "2,101 B 3-tool schema · 32/32 conformance",
    colorHex: 0x86c5ff,
    accentCss: "var(--structure-text)",
    position: [5.4, 0.2, 0.0],
    cameraOffset: [4.8, 1.35, 5.4],
    details: [
      "Works over STDIO or loopback Streamable HTTP across 13 MCP coding editors.",
      "Session anti-churn memory blocks redundant polls and duplicate edge replays.",
      "Follow-up inspect_symbol calls batch up to 8 symbols in a single round trip.",
    ],
    showPacket: true,
  },
];

export default function PipelineFlow3D() {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [activeIdx, setActiveIdx] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [progress, setProgress] = useState(0);
  const [webglOk, setWebglOk] = useState(true);
  const [isMobile, setIsMobile] = useState(false);

  const activeIdxRef = useRef(0);
  const playingRef = useRef(true);
  const progressRef = useRef(0);
  const orbitRef = useRef({ yaw: 0, pitch: 0 });
  const dragRef = useRef({ active: false, x: 0, y: 0 });

  activeIdxRef.current = activeIdx;
  playingRef.current = playing;

  useEffect(() => {
    const check = () => setIsMobile(window.innerWidth < 768);
    check();
    window.addEventListener("resize", check, { passive: true });
    return () => window.removeEventListener("resize", check);
  }, []);

  const selectStage = (idx: number, pauseAuto = true) => {
    const clamped = Math.max(0, Math.min(STAGES.length - 1, idx));
    const p = clamped / (STAGES.length - 1);
    progressRef.current = p;
    setProgress(p);
    setActiveIdx(clamped);
    if (pauseAuto) setPlaying(false);
  };

  useEffect(() => {
    if (isMobile) return;
    const host = stageRef.current;
    if (!host) return;

    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    let reduced = mq.matches;
    const onMq = () => {
      reduced = mq.matches;
      if (reduced) setPlaying(false);
    };
    mq.addEventListener("change", onMq);
    if (reduced) setPlaying(false);

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      setWebglOk(false);
      mq.removeEventListener("change", onMq);
      return;
    }

    setWebglOk(true);
    renderer.setClearColor(0x000000, 0);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.15;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
    camera.position.set(-4.9, 1.35, 5.4);

    scene.add(new THREE.AmbientLight(0xdce6f5, 0.8));
    const keyLight = new THREE.DirectionalLight(0xffffff, 1.45);
    keyLight.position.set(4, 7, 6);
    scene.add(keyLight);

    const moltenLight = new THREE.PointLight(0xff5d2e, 2.6, 16);
    moltenLight.position.set(0, 1.2, 2.4);
    scene.add(moltenLight);

    const frostLight = new THREE.PointLight(0x86c5ff, 2.0, 18);
    frostLight.position.set(-4.5, 1.5, 2.8);
    scene.add(frostLight);

    const rig = new THREE.Group();
    scene.add(rig);

    const disposables: Array<{ dispose: () => void }> = [];

    const floorGrid = new THREE.GridHelper(18, 28, 0x263144, 0x121620);
    floorGrid.position.set(0, -1.35, 0);
    const gridMats = Array.isArray(floorGrid.material) ? floorGrid.material : [floorGrid.material];
    for (const gm of gridMats) {
      gm.transparent = true;
      gm.opacity = 0.28;
    }
    rig.add(floorGrid);

    const stageVecs = STAGES.map((s) => new THREE.Vector3(...s.position));
    const spline = new THREE.CatmullRomCurve3(stageVecs, false, "catmullrom", 0.35);

    const trackGeo = new THREE.TubeGeometry(spline, 110, 0.022, 10, false);
    const trackMat = new THREE.MeshBasicMaterial({
      color: 0x86c5ff,
      transparent: true,
      opacity: 0.32,
      depthWrite: false,
    });
    rig.add(new THREE.Mesh(trackGeo, trackMat));
    disposables.push(trackGeo, trackMat);

    const glowTrackGeo = new THREE.TubeGeometry(spline, 110, 0.055, 8, false);
    const glowTrackMat = new THREE.MeshBasicMaterial({
      color: 0xff5d2e,
      transparent: true,
      opacity: 0.14,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    rig.add(new THREE.Mesh(glowTrackGeo, glowTrackMat));
    disposables.push(glowTrackGeo, glowTrackMat);

    const chamberCoreGeo = new THREE.OctahedronGeometry(0.42, 1);
    const chamberShellGeo = new THREE.IcosahedronGeometry(0.68, 1);
    const chamberRingGeo = new THREE.TorusGeometry(0.84, 0.012, 12, 64);
    const hitGeo = new THREE.SphereGeometry(0.95, 12, 12);
    const hitMat = new THREE.MeshBasicMaterial({ visible: false });
    disposables.push(chamberCoreGeo, chamberShellGeo, chamberRingGeo, hitGeo, hitMat);

    interface ChamberRef {
      group: THREE.Group;
      core: THREE.Mesh;
      coreMat: THREE.MeshStandardMaterial;
      shell: THREE.Mesh;
      shellMat: THREE.MeshBasicMaterial;
      ring: THREE.Mesh;
      ringMat: THREE.MeshBasicMaterial;
    }

    const chambers: ChamberRef[] = [];
    const hitTargets: THREE.Mesh[] = [];

    for (const st of STAGES) {
      const grp = new THREE.Group();
      grp.position.set(...st.position);
      rig.add(grp);

      const coreMat = new THREE.MeshStandardMaterial({
        color: st.colorHex,
        emissive: st.colorHex,
        emissiveIntensity: 0.38,
        roughness: 0.24,
        metalness: 0.42,
        transparent: true,
        opacity: 0.92,
      });
      const core = new THREE.Mesh(chamberCoreGeo, coreMat);
      grp.add(core);

      const shellMat = new THREE.MeshBasicMaterial({
        color: st.colorHex,
        wireframe: true,
        transparent: true,
        opacity: 0.24,
      });
      const shell = new THREE.Mesh(chamberShellGeo, shellMat);
      grp.add(shell);

      const ringMat = new THREE.MeshBasicMaterial({
        color: st.colorHex,
        transparent: true,
        opacity: 0.35,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const ring = new THREE.Mesh(chamberRingGeo, ringMat);
      ring.rotation.x = Math.PI * 0.42;
      grp.add(ring);

      const hit = new THREE.Mesh(hitGeo, hitMat);
      hit.userData = { stageIndex: st.index };
      grp.add(hit);
      hitTargets.push(hit);

      disposables.push(coreMat, shellMat, ringMat);
      chambers.push({ group: grp, core, coreMat, shell, shellMat, ring, ringMat });
    }

    const pulseCount = 44;
    const pulseGeo = new THREE.SphereGeometry(0.05, 10, 10);
    const pulseMat = new THREE.MeshBasicMaterial({
      color: 0xffffff,
      transparent: true,
      opacity: 0.95,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const pulses = new THREE.InstancedMesh(pulseGeo, pulseMat, pulseCount);
    const pColorA = new THREE.Color(0xff5d2e);
    const pColorB = new THREE.Color(0x86c5ff);
    const pColorW = new THREE.Color(0xf7f8fa);
    const tmpColor = new THREE.Color();
    for (let i = 0; i < pulseCount; i++) {
      const f = i / pulseCount;
      if (f < 0.35) tmpColor.copy(pColorB);
      else if (f < 0.78) tmpColor.copy(pColorA);
      else tmpColor.copy(pColorW);
      pulses.setColorAt(i, tmpColor);
    }
    if (pulses.instanceColor) pulses.instanceColor.needsUpdate = true;
    rig.add(pulses);
    disposables.push(pulseGeo, pulseMat);

    const canvas = renderer.domElement;
    canvas.style.display = "block";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    host.innerHTML = "";
    host.appendChild(canvas);

    let contextLost = false;
    const onLost = (e: Event) => {
      e.preventDefault();
      contextLost = true;
      setWebglOk(false);
    };
    const onRestored = () => {
      contextLost = false;
      setWebglOk(true);
    };
    canvas.addEventListener("webglcontextlost", onLost, false);
    canvas.addEventListener("webglcontextrestored", onRestored, false);

    const resize = () => {
      const r = host.getBoundingClientRect();
      const w = Math.max(280, Math.floor(r.width));
      const h = Math.max(280, Math.floor(r.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();

    const onDown = (e: PointerEvent) => {
      dragRef.current = { active: true, x: e.clientX, y: e.clientY };
      host.setPointerCapture(e.pointerId);
      host.style.cursor = "grabbing";
    };
    const onMove = (e: PointerEvent) => {
      if (!dragRef.current.active) return;
      const dx = e.clientX - dragRef.current.x;
      const dy = e.clientY - dragRef.current.y;
      orbitRef.current.yaw = Math.max(-0.55, Math.min(0.55, orbitRef.current.yaw + dx * 0.0045));
      orbitRef.current.pitch = Math.max(-0.35, Math.min(0.35, orbitRef.current.pitch + dy * 0.004));
      dragRef.current.x = e.clientX;
      dragRef.current.y = e.clientY;
    };
    const onUp = (e: PointerEvent) => {
      const wasDrag = dragRef.current.active;
      dragRef.current.active = false;
      host.style.cursor = "grab";
      if (wasDrag) {
        const r = host.getBoundingClientRect();
        pointer.set(
          ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1,
          -(((e.clientY - r.top) / Math.max(1, r.height)) * 2 - 1)
        );
        raycaster.setFromCamera(pointer, camera);
        const hits = raycaster.intersectObjects(hitTargets);
        if (hits.length > 0) {
          const hitIdx = Number(hits[0].object.userData.stageIndex);
          if (Number.isFinite(hitIdx)) selectStage(hitIdx, true);
        }
      }
    };

    host.addEventListener("pointerdown", onDown);
    host.addEventListener("pointermove", onMove);
    host.addEventListener("pointerup", onUp);

    let visible = true;
    const io = new IntersectionObserver(
      (entries) => {
        visible = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.05 }
    );
    io.observe(host);

    const ro = new ResizeObserver(resize);
    ro.observe(host);
    resize();

    const dummy = new THREE.Object3D();
    const pt = new THREE.Vector3();
    const targetCamPos = new THREE.Vector3();
    const targetLookAt = new THREE.Vector3();
    const currentLookAt = new THREE.Vector3(...STAGES[0].position);

    let raf = 0;
    let prevNow = performance.now();
    let elapsed = 0;
    let uiSyncAccum = 0;

    const tick = (now: number) => {
      const step = Math.min(0.05, Math.max(0.001, (now - prevNow) * 0.001));
      prevNow = now;

      if (visible && !document.hidden && !contextLost) {
        if (!reduced) elapsed += step;

        if (playingRef.current && !reduced) {
          progressRef.current = (progressRef.current + step * 0.055) % 1;
          uiSyncAccum += step;
          if (uiSyncAccum >= 0.08) {
            uiSyncAccum = 0;
            const p = progressRef.current;
            setProgress(p);
            const nextIdx = Math.min(STAGES.length - 1, Math.round(p * (STAGES.length - 1)));
            if (nextIdx !== activeIdxRef.current) setActiveIdx(nextIdx);
          }
        }

        const p = progressRef.current;
        const floatIdx = p * (STAGES.length - 1);
        const i0 = Math.floor(floatIdx);
        const i1 = Math.min(STAGES.length - 1, i0 + 1);
        const frac = floatIdx - i0;
        const smoothFrac = frac * frac * (3 - 2 * frac);

        const s0 = STAGES[i0];
        const s1 = STAGES[i1];

        targetCamPos.set(
          THREE.MathUtils.lerp(s0.cameraOffset[0], s1.cameraOffset[0], smoothFrac) + orbitRef.current.yaw * 3.4,
          THREE.MathUtils.lerp(s0.cameraOffset[1], s1.cameraOffset[1], smoothFrac) - orbitRef.current.pitch * 2.2,
          THREE.MathUtils.lerp(s0.cameraOffset[2], s1.cameraOffset[2], smoothFrac)
        );
        targetLookAt.set(
          THREE.MathUtils.lerp(s0.position[0], s1.position[0], smoothFrac),
          THREE.MathUtils.lerp(s0.position[1], s1.position[1], smoothFrac),
          THREE.MathUtils.lerp(s0.position[2], s1.position[2], smoothFrac)
        );

        const damp = 1 - Math.exp(-step * 5.2);
        camera.position.lerp(targetCamPos, damp);
        currentLookAt.lerp(targetLookAt, damp);
        camera.lookAt(currentLookAt);

        moltenLight.position.lerp(
          pt.set(currentLookAt.x, currentLookAt.y + 1.2, currentLookAt.z + 2.2),
          damp
        );

        for (let i = 0; i < chambers.length; i++) {
          const ch = chambers[i];
          const dist = Math.abs(floatIdx - i);
          const focus = Math.max(0, 1 - dist * 1.15);
          const targetScale = 0.84 + focus * 0.34;
          ch.group.scale.lerp(pt.set(targetScale, targetScale, targetScale), damp);
          ch.core.rotation.y = (reduced ? 0.5 : elapsed * (0.45 + focus * 0.55)) + i * 0.7;
          ch.core.rotation.x = Math.sin((reduced ? 0 : elapsed * 0.6) + i) * 0.25;
          ch.shell.rotation.y = -(reduced ? 0.3 : elapsed * 0.22) + i;
          ch.ring.rotation.z = (reduced ? 0 : elapsed * 0.4) + i * 0.8;
          ch.coreMat.emissiveIntensity = 0.24 + focus * 0.88;
          ch.shellMat.opacity = 0.14 + focus * 0.34;
          ch.ringMat.opacity = 0.18 + focus * 0.58;
        }

        for (let i = 0; i < pulseCount; i++) {
          const u = ((i / pulseCount) + (reduced ? p : elapsed * 0.14)) % 1;
          spline.getPointAt(u, pt);
          const wave = Math.sin(u * Math.PI * 6 + elapsed * 3.0) * 0.07;
          dummy.position.set(pt.x, pt.y + wave, pt.z + Math.cos(u * Math.PI * 5 + i) * 0.06);
          const distToHead = Math.abs(u - p);
          const sz = distToHead < 0.08 ? 1.55 : 0.78;
          dummy.scale.setScalar(sz);
          dummy.updateMatrix();
          pulses.setMatrixAt(i, dummy.matrix);
        }
        pulses.instanceMatrix.needsUpdate = true;

        renderer.render(scene, camera);
      }
      raf = window.requestAnimationFrame(tick);
    };

    renderer.render(scene, camera);
    raf = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(raf);
      mq.removeEventListener("change", onMq);
      canvas.removeEventListener("webglcontextlost", onLost);
      canvas.removeEventListener("webglcontextrestored", onRestored);
      host.removeEventListener("pointerdown", onDown);
      host.removeEventListener("pointermove", onMove);
      host.removeEventListener("pointerup", onUp);
      ro.disconnect();
      io.disconnect();
      for (const d of disposables) d.dispose();
      renderer.dispose();
      if (canvas.parentNode === host) host.removeChild(canvas);
    };
  }, [isMobile]);

  const stage = STAGES[activeIdx];
  const packetPreview = useMemo(() => {
    const raw = TRACE.delivery?.packet_markdown ?? "";
    return raw.length > 760 ? `${raw.slice(0, 760)}\n...` : raw;
  }, []);

  return (
    <div className="og-glass" style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)" }}>
      <div
        style={{
          padding: "1rem 1.25rem",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.85rem",
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", flexWrap: "wrap" }}>
          <span className="og-chip og-chip-signal font-mono">Stage {stage.code} / 05</span>
          <span style={{ fontSize: "0.95rem", fontWeight: 500 }}>{stage.title}</span>
          <span className="font-mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
            {stage.metric}
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={() => selectStage(activeIdx - 1, true)}
            aria-label="Previous stage"
            style={{ paddingInline: "0.6rem" }}
          >
            <SkipBack size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="og-btn og-btn-primary og-btn-sm"
            onClick={() => setPlaying((v) => !v)}
            style={{ gap: "0.35rem" }}
          >
            {playing ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}
            <span>{playing ? "Pause" : "Play"}</span>
          </button>
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={() => selectStage(activeIdx + 1, true)}
            aria-label="Next stage"
            style={{ paddingInline: "0.6rem" }}
          >
            <SkipForward size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="og-btn og-btn-secondary og-btn-sm"
            onClick={() => {
              orbitRef.current = { yaw: 0, pitch: 0 };
              selectStage(0, false);
              setPlaying(true);
            }}
            aria-label="Replay pipeline"
            style={{ paddingInline: "0.6rem" }}
          >
            <RotateCcw size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      <div
        className="og-pipe-split"
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(0, 1.35fr) minmax(0, 0.95fr)",
        }}
      >
        <div
          style={{
            position: "relative",
            height: isMobile ? "auto" : "clamp(340px, 38vw, 440px)",
            background: "rgba(3, 3, 5, 0.78)",
            borderRight: "1px solid var(--border)",
            minWidth: 0,
          }}
        >
          {!isMobile && webglOk ? (
            <>
              <div
                ref={stageRef}
                role="img"
                aria-label="Smooth 3D OntoGraph execution pipeline from SQLite index through Pure-NumPy GNN to coding agent."
                style={{ width: "100%", height: "100%", cursor: "grab", touchAction: "none" }}
              />
              <div
                style={{
                  position: "absolute",
                  left: "1rem",
                  bottom: "0.85rem",
                  display: "flex",
                  gap: "0.5rem",
                  alignItems: "center",
                  pointerEvents: "none",
                }}
              >
                <span className="font-mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                  Drag to orbit · click any 3D stage
                </span>
              </div>
            </>
          ) : (
            <div style={{ padding: "1.25rem", display: "grid", gap: "0.55rem" }}>
              {STAGES.map((st) => {
                const on = st.index === activeIdx;
                return (
                  <button
                    key={st.code}
                    type="button"
                    onClick={() => selectStage(st.index, true)}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: "0.75rem",
                      padding: "0.7rem 0.9rem",
                      borderRadius: "var(--radius-md)",
                      background: on ? "var(--signal-soft)" : "var(--surface-sunk)",
                      border: `1px solid ${on ? "var(--signal-line)" : "var(--border)"}`,
                      color: "var(--text)",
                      textAlign: "left",
                      cursor: "pointer",
                    }}
                  >
                    <span className="font-mono" style={{ fontSize: "0.8rem" }}>
                      {st.code} · {st.title}
                    </span>
                    <span style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>{on ? "Active" : "View"}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div
          style={{
            padding: "1.5rem 1.65rem",
            background: "rgba(6, 7, 11, 0.88)",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            gap: "1.1rem",
            minWidth: 0,
          }}
        >
          <div style={{ display: "grid", gap: "0.95rem", minWidth: 0 }}>
            <div style={{ display: "grid", gap: "0.35rem" }}>
              <span className="font-mono" style={{ fontSize: "0.74rem", color: stage.accentCss }}>
                Step {stage.code}
              </span>
              <h3 style={{ margin: 0, fontSize: "1.22rem", fontWeight: 500 }}>{stage.title}</h3>
              <p style={{ margin: 0, fontSize: "0.88rem", color: "var(--text-secondary)", lineHeight: 1.55 }}>
                {stage.subtitle}
              </p>
            </div>

            <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: "0.55rem" }}>
              {stage.details.map((d) => (
                <li
                  key={d}
                  style={{
                    display: "flex",
                    alignItems: "baseline",
                    gap: "0.55rem",
                    fontSize: "0.84rem",
                    color: "var(--text-muted)",
                    lineHeight: 1.5,
                  }}
                >
                  <span style={{ color: "var(--signal)", flexShrink: 0 }}>•</span>
                  <span>{d}</span>
                </li>
              ))}
            </ul>

            {stage.showPacket && packetPreview && (
              <div style={{ display: "grid", gap: "0.35rem", minWidth: 0 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.74rem", color: "var(--text-muted)" }}>
                  <span>Recorded zero-spill Markdown packet</span>
                  <span className="font-mono">{TRACE.delivery?.wire_bytes ?? 2504} B</span>
                </div>
                <pre
                  className="og-code-well"
                  style={{ margin: 0, padding: "0.65rem 0.75rem", fontSize: "0.7rem", maxHeight: "120px", overflow: "auto" }}
                >
                  <code>{packetPreview}</code>
                </pre>
              </div>
            )}
          </div>

          <div style={{ borderTop: "1px solid var(--border)", paddingTop: "0.8rem", display: "grid", gap: "0.35rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.76rem", color: "var(--text-muted)" }}>
              <span>Pipeline progress</span>
              <span className="font-mono">{Math.round(progress * 100)}%</span>
            </div>
            <input
              type="range"
              min={0}
              max={1000}
              value={Math.round(progress * 1000)}
              aria-label="Scrub pipeline stage progress"
              className="og-range"
              style={{ width: "100%" }}
              onChange={(e) => {
                const p = Number(e.target.value) / 1000;
                progressRef.current = p;
                setProgress(p);
                setPlaying(false);
                setActiveIdx(Math.min(STAGES.length - 1, Math.round(p * (STAGES.length - 1))));
              }}
            />
          </div>
        </div>
      </div>

      <div
        style={{
          padding: "0.85rem 1.25rem",
          borderTop: "1px solid var(--border)",
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
          gap: "0.5rem",
        }}
      >
        {STAGES.map((st) => {
          const on = st.index === activeIdx;
          return (
            <button
              key={st.code}
              type="button"
              onClick={() => selectStage(st.index, true)}
              style={{
                padding: "0.55rem 0.7rem",
                borderRadius: "var(--radius-md)",
                border: `1px solid ${on ? "var(--signal-line)" : "var(--border)"}`,
                background: on ? "var(--signal-soft)" : "var(--surface-sunk)",
                color: on ? "var(--text)" : "var(--text-muted)",
                fontSize: "0.78rem",
                textAlign: "left",
                cursor: "pointer",
                transition: "border-color var(--dur-feedback) var(--ease-standard), color var(--dur-feedback) var(--ease-standard)",
              }}
            >
              <span className="font-mono" style={{ opacity: 0.7, marginRight: "0.35rem" }}>{st.code}</span>
              <span>{st.title}</span>
            </button>
          );
        })}
      </div>

      <style>{`
        @media (max-width: 900px) {
          .og-pipe-split {
            grid-template-columns: minmax(0, 1fr) !important;
          }
          .og-pipe-split > div:first-child {
            border-right: none !important;
            border-bottom: 1px solid var(--border);
          }
        }
      `}</style>
    </div>
  );
}
