import { useEffect, useRef } from "react";
import * as THREE from "three";
import {
  PLANE_ORDER,
  PLANE_Y,
  RELATION_STYLE,
  type DemoTrace,
  type PlaneName,
  type RelationName,
  type XRayLayout,
} from "./xrayTypes";

export interface XRayCameraCommand {
  zoomDelta?: number;
  reset?: boolean;
  seq: number;
}

interface CodebaseXRayCanvasProps {
  mode: "hero" | "explorer" | "demo";
  trace: DemoTrace;
  layout: XRayLayout;
  visibleIds: Set<string>;
  activeEdgeIds: Set<string>;
  signalIds: Set<string>;
  selectedId: string | null;
  packageOnly: boolean;
  allowedRelations: Set<RelationName>;
  demoProgress?: number;
  cameraCommand?: XRayCameraCommand;
  heightCss?: string;
  onSelectNode?: (id: string) => void;
  onSelectPackage?: (pkgId: string) => void;
  onWebGLFail?: () => void;
}

function clamp01(v: number): number {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

function easeOutCubic(t: number): number {
  const c = clamp01(t);
  return 1 - Math.pow(1 - c, 3);
}

export default function CodebaseXRayCanvas({
  mode,
  trace,
  layout,
  visibleIds,
  activeEdgeIds,
  signalIds,
  selectedId,
  packageOnly,
  allowedRelations,
  demoProgress = 0,
  cameraCommand,
  heightCss = "460px",
  onSelectNode,
  onSelectPackage,
  onWebGLFail,
}: CodebaseXRayCanvasProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const labelsRef = useRef<HTMLDivElement | null>(null);
  const reticleRef = useRef<HTMLDivElement | null>(null);

  const propsRef = useRef({
    mode,
    visibleIds,
    activeEdgeIds,
    signalIds,
    selectedId,
    packageOnly,
    allowedRelations,
    demoProgress,
    onSelectNode,
    onSelectPackage,
  });
  propsRef.current = {
    mode,
    visibleIds,
    activeEdgeIds,
    signalIds,
    selectedId,
    packageOnly,
    allowedRelations,
    demoProgress,
    onSelectNode,
    onSelectPackage,
  };

  const camStateRef = useRef({
    yaw: mode === "hero" ? -0.58 : -0.52,
    pitch: mode === "hero" ? 0.42 : 0.48,
    dist: mode === "hero" ? 10.6 : 11.4,
    targetYaw: mode === "hero" ? -0.58 : -0.52,
    targetPitch: mode === "hero" ? 0.42 : 0.48,
    targetDist: mode === "hero" ? 10.6 : 11.4,
  });

  useEffect(() => {
    if (!cameraCommand) return;
    const cs = camStateRef.current;
    if (cameraCommand.reset) {
      cs.targetYaw = mode === "hero" ? -0.58 : -0.52;
      cs.targetPitch = mode === "hero" ? 0.42 : 0.48;
      cs.targetDist = mode === "hero" ? 10.6 : 11.4;
    }
    if (cameraCommand.zoomDelta) {
      cs.targetDist = Math.max(6.8, Math.min(16.5, cs.targetDist + cameraCommand.zoomDelta));
    }
  }, [cameraCommand, mode]);

  useEffect(() => {
    const host = hostRef.current;
    const labelLayer = labelsRef.current;
    const reticle = reticleRef.current;
    if (!host || !labelLayer || !reticle) return;

    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    let reduced = mq.matches;
    const onMq = () => {
      reduced = mq.matches;
    };
    mq.addEventListener("change", onMq);

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      mq.removeEventListener("change", onMq);
      onWebGLFail?.();
      return;
    }

    renderer.setClearColor(0x000000, 0);
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.12;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100);

    scene.add(new THREE.AmbientLight(0xd9e3ff, 0.85));
    const keyLight = new THREE.DirectionalLight(0xffffff, 1.3);
    keyLight.position.set(5, 9, 6);
    scene.add(keyLight);
    const blueLight = new THREE.PointLight(0x4c7dff, 1.8, 22);
    blueLight.position.set(-4.5, 2.5, 4.5);
    scene.add(blueLight);
    const signalLight = new THREE.PointLight(0x64b8ff, 2.1, 20);
    signalLight.position.set(2.5, -0.5, 3.8);
    scene.add(signalLight);

    const root = new THREE.Group();
    scene.add(root);

    const disposables: Array<{ dispose: () => void }> = [];

    const planeGroups = new Map<PlaneName, THREE.Group>();
    const planeGeo = new THREE.PlaneGeometry(5.6, 3.15);
    disposables.push(planeGeo);

    const planeEdgePts = [
      new THREE.Vector3(-2.8, 0, -1.575),
      new THREE.Vector3(2.8, 0, -1.575),
      new THREE.Vector3(2.8, 0, 1.575),
      new THREE.Vector3(-2.8, 0, 1.575),
      new THREE.Vector3(-2.8, 0, -1.575),
    ];
    const planeBorderGeo = new THREE.BufferGeometry().setFromPoints(planeEdgePts);
    disposables.push(planeBorderGeo);

    const gridPts: THREE.Vector3[] = [];
    for (let gx = -2.4; gx <= 2.41; gx += 0.8) {
      gridPts.push(new THREE.Vector3(gx, 0.002, -1.575), new THREE.Vector3(gx, 0.002, 1.575));
    }
    for (let gz = -1.2; gz <= 1.21; gz += 0.6) {
      gridPts.push(new THREE.Vector3(-2.8, 0.002, gz), new THREE.Vector3(2.8, 0.002, gz));
    }
    const gridGeo = new THREE.BufferGeometry().setFromPoints(gridPts);
    disposables.push(gridGeo);

    for (const plane of PLANE_ORDER) {
      const g = new THREE.Group();
      g.position.set(0, PLANE_Y[plane], 0);

      const pMat = new THREE.MeshPhysicalMaterial({
        color: 0x0b1020,
        roughness: 0.35,
        metalness: 0.15,
        transparent: true,
        opacity: 0.56,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const pMesh = new THREE.Mesh(planeGeo, pMat);
      pMesh.rotation.x = -Math.PI / 2;
      g.add(pMesh);

      const bMat = new THREE.LineBasicMaterial({
        color: 0x86c5ff,
        transparent: true,
        opacity: 0.28,
      });
      g.add(new THREE.Line(planeBorderGeo, bMat));

      const gMat = new THREE.LineBasicMaterial({
        color: 0x86c5ff,
        transparent: true,
        opacity: 0.075,
      });
      g.add(new THREE.LineSegments(gridGeo, gMat));

      root.add(g);
      planeGroups.set(plane, g);
      disposables.push(pMat, bMat, gMat);
    }

    const fileTileMeshes: Array<{
      tile: (typeof layout.fileTiles)[number];
      mesh: THREE.Mesh;
      mat: THREE.MeshBasicMaterial;
      borderMat: THREE.LineBasicMaterial;
    }> = [];

    for (const tile of layout.fileTiles) {
      const tGeo = new THREE.BoxGeometry(tile.w, 0.025, tile.d);
      const tMat = new THREE.MeshBasicMaterial({
        color: 0x162244,
        transparent: true,
        opacity: 0.42,
        depthWrite: false,
      });
      const tMesh = new THREE.Mesh(tGeo, tMat);
      tMesh.position.set(tile.x, 0.018, tile.z);
      const eGeo = new THREE.EdgesGeometry(tGeo);
      const eMat = new THREE.LineBasicMaterial({
        color: 0x4c7dff,
        transparent: true,
        opacity: 0.34,
      });
      tMesh.add(new THREE.LineSegments(eGeo, eMat));
      planeGroups.get(tile.plane)?.add(tMesh);
      fileTileMeshes.push({ tile, mesh: tMesh, mat: tMat, borderMat: eMat });
      disposables.push(tGeo, tMat, eGeo, eMat);
    }

    const pkgHitTargets: THREE.Mesh[] = [];
    const pkgVisuals: Array<{
      pkg: (typeof layout.packageSummaries)[number];
      mesh: THREE.Mesh;
      mat: THREE.MeshBasicMaterial;
      borderMat: THREE.LineBasicMaterial;
    }> = [];

    for (const pkg of layout.packageSummaries) {
      const pGeo = new THREE.BoxGeometry(1.55, 0.08, 0.92);
      const pMat = new THREE.MeshBasicMaterial({
        color: 0x1a2a54,
        transparent: true,
        opacity: 0.65,
        depthWrite: false,
      });
      const pMesh = new THREE.Mesh(pGeo, pMat);
      pMesh.position.set(pkg.x, PLANE_Y[pkg.plane] + 0.06, pkg.z);
      pMesh.userData = { pkgId: pkg.id };
      const peGeo = new THREE.EdgesGeometry(pGeo);
      const peMat = new THREE.LineBasicMaterial({
        color: 0x4c7dff,
        transparent: true,
        opacity: 0.72,
      });
      pMesh.add(new THREE.LineSegments(peGeo, peMat));
      root.add(pMesh);
      pkgHitTargets.push(pMesh);
      pkgVisuals.push({ pkg, mesh: pMesh, mat: pMat, borderMat: peMat });
      disposables.push(pGeo, pMat, peGeo, peMat);
    }

    const confirmedList = layout.entityNodes.filter((n) => n.kind !== "UNRESOLVED");
    const unresList = layout.entityNodes.filter((n) => n.kind === "UNRESOLVED");

    const confGeo = new THREE.SphereGeometry(0.085, 20, 20);
    const confMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      roughness: 0.25,
      metalness: 0.3,
    });
    const confInst = new THREE.InstancedMesh(confGeo, confMat, Math.max(1, confirmedList.length));
    confInst.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    root.add(confInst);

    const unresGeo = new THREE.TorusGeometry(0.082, 0.016, 10, 24);
    const unresMat = new THREE.MeshBasicMaterial({
      color: 0x8a91a5,
      transparent: true,
      opacity: 0.72,
    });
    const unresInst = new THREE.InstancedMesh(unresGeo, unresMat, Math.max(1, unresList.length));
    unresInst.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    root.add(unresInst);

    const hitGeo = new THREE.SphereGeometry(0.24, 10, 10);
    const hitMat = new THREE.MeshBasicMaterial({ visible: false });
    const nodeHitTargets: THREE.Mesh[] = [];
    for (const n of layout.entityNodes) {
      const pos = layout.positions.get(n.id);
      if (!pos) continue;
      const hm = new THREE.Mesh(hitGeo, hitMat);
      hm.position.set(pos.x, pos.y, pos.z);
      hm.userData = { nodeId: n.id };
      root.add(hm);
      nodeHitTargets.push(hm);
    }
    disposables.push(confGeo, confMat, unresGeo, unresMat, hitGeo, hitMat);

    const rankedCandidates = trace.retrieval.candidates_final.slice(0, 6);
    const barGeo = new THREE.BoxGeometry(0.18, 1.0, 0.18);
    barGeo.translate(0, 0.5, 0);
    const barMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      roughness: 0.28,
      metalness: 0.25,
      transparent: true,
      opacity: 0.9,
    });
    const barInst = new THREE.InstancedMesh(barGeo, barMat, Math.max(1, rankedCandidates.length));
    barInst.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    root.add(barInst);
    disposables.push(barGeo, barMat);

    const symptomOrbGeo = new THREE.SphereGeometry(0.18, 24, 24);
    const symptomOrbMat = new THREE.MeshBasicMaterial({
      color: 0x64b8ff,
      transparent: true,
      opacity: 0,
    });
    const symptomOrb = new THREE.Mesh(symptomOrbGeo, symptomOrbMat);
    root.add(symptomOrb);

    const packetGeo = new THREE.BoxGeometry(0.72, 0.42, 0.22);
    const packetMat = new THREE.MeshStandardMaterial({
      color: 0x0b0e17,
      emissive: 0x64b8ff,
      emissiveIntensity: 0.55,
      roughness: 0.25,
      metalness: 0.4,
      transparent: true,
      opacity: 0,
    });
    const packetMesh = new THREE.Mesh(packetGeo, packetMat);
    const packetEdgeGeo = new THREE.EdgesGeometry(packetGeo);
    const packetEdgeMat = new THREE.LineBasicMaterial({
      color: 0x64b8ff,
      transparent: true,
      opacity: 0,
    });
    packetMesh.add(new THREE.LineSegments(packetEdgeGeo, packetEdgeMat));
    packetMesh.position.set(2.35, 0.15, 0.9);
    root.add(packetMesh);
    disposables.push(symptomOrbGeo, symptomOrbMat, packetGeo, packetMat, packetEdgeGeo, packetEdgeMat);

    interface EdgeVisual {
      edge: (typeof layout.semanticEdges)[number];
      curve: THREE.CatmullRomCurve3;
      line: THREE.Line;
      mat: THREE.LineBasicMaterial | THREE.LineDashedMaterial;
      pulse: THREE.Mesh;
      pulseMat: THREE.MeshBasicMaterial;
      phase: number;
    }

    const edgeVisuals: EdgeVisual[] = [];
    const pulseGeo = new THREE.SphereGeometry(0.044, 10, 10);
    disposables.push(pulseGeo);

    layout.semanticEdges.forEach((edge, idx) => {
      const a = layout.positions.get(edge.src);
      const b = layout.positions.get(edge.dst);
      if (!a || !b) return;
      const va = new THREE.Vector3(a.x, a.y, a.z);
      const vb = new THREE.Vector3(b.x, b.y, b.z);
      const mid = va.clone().lerp(vb, 0.5);
      if (Math.abs(va.y - vb.y) < 0.15) {
        mid.y += 0.22;
      } else {
        mid.x += (idx % 2 === 0 ? 1 : -1) * 0.18;
      }
      const curve = new THREE.CatmullRomCurve3([va, mid, vb]);
      const pts = curve.getPoints(20);
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const style = RELATION_STYLE[edge.relation];
      const isUncertain = !edge.trusted;

      let mat: THREE.LineBasicMaterial | THREE.LineDashedMaterial;
      if (isUncertain || style.dash) {
        const dash = isUncertain ? [0.05, 0.08] : style.dash!;
        mat = new THREE.LineDashedMaterial({
          color: isUncertain ? 0x8a91a5 : style.colorHex,
          dashSize: dash[0],
          gapSize: dash[1],
          transparent: true,
          opacity: 0.25,
          depthWrite: false,
        });
      } else {
        mat = new THREE.LineBasicMaterial({
          color: style.colorHex,
          transparent: true,
          opacity: 0.25,
          depthWrite: false,
        });
      }
      const line = new THREE.Line(geo, mat);
      if (mat instanceof THREE.LineDashedMaterial) {
        line.computeLineDistances();
      }
      root.add(line);

      const pMat = new THREE.MeshBasicMaterial({
        color: 0x64b8ff,
        transparent: true,
        opacity: 0,
        depthWrite: false,
      });
      const pulse = new THREE.Mesh(pulseGeo, pMat);
      root.add(pulse);

      edgeVisuals.push({
        edge,
        curve,
        line,
        mat,
        pulse,
        pulseMat: pMat,
        phase: (idx * 0.17) % 1,
      });
      disposables.push(geo, mat, pMat);
    });

    const laneColors = [0x64b8ff, 0x9eb8de, 0x6ed4c8, 0xd4ecff];
    const laneLines: Array<{ line: THREE.Line; mat: THREE.LineBasicMaterial }> = [];
    for (let i = 0; i < 4; i++) {
      const ly = PLANE_Y[PLANE_ORDER[i]];
      const lGeo = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(-3.35, ly + 0.08, 0),
        new THREE.Vector3(2.85, ly + 0.08, 0),
      ]);
      const lMat = new THREE.LineBasicMaterial({
        color: laneColors[i],
        transparent: true,
        opacity: 0,
      });
      const ll = new THREE.Line(lGeo, lMat);
      root.add(ll);
      laneLines.push({ line: ll, mat: lMat });
      disposables.push(lGeo, lMat);
    }

    labelLayer.innerHTML = "";
    const planeLabelEls = new Map<PlaneName, HTMLDivElement>();
    for (const pl of PLANE_ORDER) {
      const el = document.createElement("div");
      el.style.cssText =
        "position:absolute;left:0;top:0;font-size:9.5px;font-weight:500;color:#8eb2ff;opacity:0.72;pointer-events:none;white-space:nowrap;letter-spacing:0.02em;";
      el.textContent = pl;
      labelLayer.appendChild(el);
      planeLabelEls.set(pl, el);
    }

    const nodeLabelEls = new Map<string, HTMLDivElement>();
    for (const n of layout.entityNodes) {
      const el = document.createElement("div");
      el.className = "font-mono";
      el.style.cssText =
        "position:absolute;left:0;top:0;font-size:8.5px;line-height:1.15;padding:1px 4.5px;border-radius:4px;max-width:116px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;pointer-events:none;background:rgba(5,6,10,0.88);border:1px solid rgba(237,239,245,0.14);color:#edeff5;opacity:0;transition:opacity 150ms cubic-bezier(0.22,1,0.36,1);";
      el.textContent = n.label;
      labelLayer.appendChild(el);
      nodeLabelEls.set(n.id, el);
    }

    const pkgLabelEls = new Map<string, HTMLDivElement>();
    for (const p of layout.packageSummaries) {
      const el = document.createElement("div");
      el.className = "font-mono";
      el.style.cssText =
        "position:absolute;left:0;top:0;font-size:8.5px;line-height:1.15;padding:1.5px 5px;border-radius:4px;white-space:nowrap;pointer-events:none;background:rgba(11,14,22,0.9);border:1px solid rgba(76,125,255,0.42);color:#cfe0ff;opacity:0;";
      el.textContent = p.name;
      labelLayer.appendChild(el);
      pkgLabelEls.set(p.id, el);
    }

    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    host.appendChild(renderer.domElement);

    let width = 640;
    let height = 440;
    const resize = () => {
      const r = host.getBoundingClientRect();
      width = Math.max(280, Math.floor(r.width));
      height = Math.max(260, Math.floor(r.height));
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    };

    const raycaster = new THREE.Raycaster();
    const ptr = new THREE.Vector2();
    const drag = { active: false, x: 0, y: 0, moved: false };
    let hoveredId: string | null = null;

    const onDown = (e: PointerEvent) => {
      if (propsRef.current.mode === "hero") return;
      drag.active = true;
      drag.x = e.clientX;
      drag.y = e.clientY;
      drag.moved = false;
      host.setPointerCapture(e.pointerId);
    };

    const onMove = (e: PointerEvent) => {
      const r = host.getBoundingClientRect();
      const nx = ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1;
      const ny = -(((e.clientY - r.top) / Math.max(1, r.height)) * 2 - 1);
      if (drag.active) {
        const dx = e.clientX - drag.x;
        const dy = e.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 2) drag.moved = true;
        camStateRef.current.targetYaw += dx * 0.007;
        camStateRef.current.targetPitch = Math.max(
          0.14,
          Math.min(1.15, camStateRef.current.targetPitch + dy * 0.0055)
        );
        drag.x = e.clientX;
        drag.y = e.clientY;
        host.style.cursor = "grabbing";
        return;
      }
      ptr.set(nx, ny);
      raycaster.setFromCamera(ptr, camera);
      const nodeHits = propsRef.current.packageOnly ? [] : raycaster.intersectObjects(nodeHitTargets);
      if (nodeHits.length) {
        hoveredId = String(nodeHits[0].object.userData.nodeId || "");
      } else {
        const pkgHits = raycaster.intersectObjects(pkgHitTargets);
        hoveredId = pkgHits.length ? String(pkgHits[0].object.userData.pkgId || "") : null;
      }
      host.style.cursor = hoveredId
        ? "pointer"
        : propsRef.current.mode === "hero"
          ? "default"
          : "grab";
    };

    const onUp = (e: PointerEvent) => {
      if (propsRef.current.mode === "hero") return;
      const isClick = !drag.moved;
      drag.active = false;
      if (isClick) {
        const r = host.getBoundingClientRect();
        ptr.set(
          ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1,
          -(((e.clientY - r.top) / Math.max(1, r.height)) * 2 - 1)
        );
        raycaster.setFromCamera(ptr, camera);
        const nodeHits = propsRef.current.packageOnly ? [] : raycaster.intersectObjects(nodeHitTargets);
        if (nodeHits.length) {
          propsRef.current.onSelectNode?.(String(nodeHits[0].object.userData.nodeId));
        } else {
          const pkgHits = raycaster.intersectObjects(pkgHitTargets);
          if (pkgHits.length) {
            propsRef.current.onSelectPackage?.(String(pkgHits[0].object.userData.pkgId));
          }
        }
      }
      host.style.cursor = hoveredId ? "pointer" : "grab";
    };

    const onLeave = () => {
      hoveredId = null;
      drag.active = false;
    };

    const onWheel = (e: WheelEvent) => {
      if (propsRef.current.mode !== "explorer" || !e.ctrlKey) return;
      e.preventDefault();
      camStateRef.current.targetDist = Math.max(
        6.8,
        Math.min(16.5, camStateRef.current.targetDist + Math.sign(e.deltaY) * 0.7)
      );
    };

    let inView = true;
    const io = new IntersectionObserver(
      (entries) => {
        inView = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.02 }
    );
    io.observe(host);

    let resizeRaf = 0;
    const ro = new ResizeObserver(() => {
      if (resizeRaf) return;
      resizeRaf = window.requestAnimationFrame(() => {
        resizeRaf = 0;
        resize();
      });
    });
    ro.observe(host);

    host.addEventListener("pointerdown", onDown);
    host.addEventListener("pointermove", onMove);
    host.addEventListener("pointerup", onUp);
    host.addEventListener("pointerleave", onLeave);
    host.addEventListener("wheel", onWheel, { passive: false });

    resize();

    const dummy = new THREE.Object3D();
    const tmpColor = new THREE.Color();
    const tmpVec = new THREE.Vector3();
    const pTemp = new THREE.Vector3();

    const cStructure = new THREE.Color(0x86c5ff);
    const cSignal = new THREE.Color(0x64b8ff);
    const cDim = new THREE.Color(0x2d323e);
    const cBright = new THREE.Color(0xf7f8fa);

    const t0 = performance.now();
    let raf = 0;

    const draw = (now: number) => {
      if (inView && !document.hidden) {
        const dt = Math.max(0, (now - t0) * 0.001);
        const cur = propsRef.current;
        const cs = camStateRef.current;

        const dp = clamp01(cur.demoProgress ?? 0);
        const sceneFloat = dp * 6;
        const sceneIdx = Math.min(5, Math.floor(sceneFloat));
        const localT = clamp01((sceneFloat - sceneIdx) / 0.72);
        const localEase = easeOutCubic(localT);

        if (cur.mode === "demo") {
          const demoYaws = [-0.66, -0.58, -0.42, -0.54, -0.34, -0.46];
          const demoPitches = [0.36, 0.44, 0.5, 0.42, 0.34, 0.4];
          const demoDists = [11.8, 11.2, 11.4, 10.6, 10.2, 10.5];
          const nextIdx = Math.min(5, sceneIdx + 1);
          const blend = clamp01((sceneFloat - sceneIdx - 0.78) / 0.22);
          cs.targetYaw = demoYaws[sceneIdx] + (demoYaws[nextIdx] - demoYaws[sceneIdx]) * blend;
          cs.targetPitch = demoPitches[sceneIdx] + (demoPitches[nextIdx] - demoPitches[sceneIdx]) * blend;
          cs.targetDist = demoDists[sceneIdx] + (demoDists[nextIdx] - demoDists[sceneIdx]) * blend;
        }

        const lerpRate = reduced ? 1 : 0.1;
        cs.yaw += (cs.targetYaw - cs.yaw) * lerpRate;
        cs.pitch += (cs.targetPitch - cs.pitch) * lerpRate;
        cs.dist += (cs.targetDist - cs.dist) * lerpRate;

        const aspectAdj = width < 520 ? 1.28 : 1.0;
        const d = cs.dist * aspectAdj;
        camera.position.set(
          Math.sin(cs.yaw) * Math.cos(cs.pitch) * d,
          Math.sin(cs.pitch) * d + 0.15,
          Math.cos(cs.yaw) * Math.cos(cs.pitch) * d
        );
        camera.lookAt(0, -0.05, 0);

        const indexReveal =
          cur.mode === "demo"
            ? sceneIdx === 0
              ? 0.25
              : sceneIdx === 1
                ? 0.25 + 0.75 * localEase
                : 1
            : 1;

        PLANE_ORDER.forEach((pl, idx) => {
          const pg = planeGroups.get(pl)!;
          const targetY = PLANE_Y[pl];
          const riseOffset =
            cur.mode === "demo" && sceneIdx <= 1
              ? (1 - indexReveal) * (-1.4 - idx * 0.25)
              : 0;
          pg.position.y = targetY + riseOffset;
        });

        for (const ft of fileTileMeshes) {
          const tileHasVisible =
            !cur.packageOnly &&
            (cur.visibleIds.size === 0 ||
              ft.tile.memberIds.some((id) => cur.visibleIds.has(id)));
          const tileHasSignal = ft.tile.memberIds.some((id) => cur.signalIds.has(id));
          ft.mesh.visible = !cur.packageOnly;
          ft.mat.opacity = tileHasVisible ? (tileHasSignal ? 0.56 : 0.36) : 0.08;
          ft.mat.color.setHex(tileHasSignal ? 0x3b1b15 : 0x121722);
          ft.borderMat.color.setHex(tileHasSignal ? 0x64b8ff : 0x9eb8de);
          ft.borderMat.opacity = tileHasVisible ? (tileHasSignal ? 0.65 : 0.34) : 0.08;
        }

        for (const pv of pkgVisuals) {
          const showUnifiedPkg = cur.mode === "explorer";
          pv.mesh.visible = cur.packageOnly || showUnifiedPkg;
          const isHot = hoveredId === pv.pkg.id;
          const hasSig = pv.pkg.nodeIds.some((id) => cur.signalIds.has(id));
          pv.mat.color.setHex(hasSig ? 0x162b4d : 0x101726);
          pv.mat.opacity = cur.packageOnly ? (isHot ? 0.85 : 0.62) : (isHot ? 0.44 : 0.2);
          pv.borderMat.color.setHex(hasSig ? 0x64b8ff : 0x9eb8de);
          pv.borderMat.opacity = cur.packageOnly ? (isHot ? 1.0 : 0.7) : (isHot ? 0.86 : 0.42);
        }

        const focusNodeId = hoveredId && !cur.packageOnly ? hoveredId : cur.selectedId;
        const showBars = cur.mode === "demo" && sceneIdx === 4;
        const showSymptom = cur.mode === "demo" && sceneIdx === 0;
        const showLanes = cur.mode === "demo" && sceneIdx === 2;
        const showPacket = cur.mode === "demo" && sceneIdx === 5;

        symptomOrbMat.opacity = showSymptom ? 0.92 : 0;
        if (showSymptom) {
          const sx = -2.9 + localEase * 2.5;
          const sy = 2.1 - localEase * 0.45;
          const sc = 1.65 - localEase * 0.95;
          symptomOrb.position.set(sx, sy, 0.35);
          symptomOrb.scale.set(sc, sc, sc);
        }

        laneLines.forEach((ll, idx) => {
          ll.mat.opacity = showLanes ? 0.72 * clamp01(localEase * 1.4 - idx * 0.14) : 0;
        });

        packetMat.opacity = showPacket ? 0.88 * localEase : 0;
        packetEdgeMat.opacity = showPacket ? 0.95 * localEase : 0;
        packetMesh.scale.setScalar(showPacket ? 0.65 + 0.35 * localEase : 0.001);

        const labelCands: Array<{
          id: string;
          x: number;
          y: number;
          hot: boolean;
          prio: number;
        }> = [];

        confirmedList.forEach((n, idx) => {
          const pos = layout.positions.get(n.id)!;
          const pg = planeGroups.get(pos.plane)!;
          const worldY = pg.position.y + 0.09;
          const isVisible =
            !cur.packageOnly && (cur.visibleIds.size === 0 || cur.visibleIds.has(n.id));
          const isSignal = cur.signalIds.has(n.id);
          const isFocus = n.id === focusNodeId;

          let px = pos.x;
          let py = worldY;
          let pz = pos.z;

          if (showPacket && isSignal) {
            px = pos.x + (packetMesh.position.x - pos.x) * localEase * 0.82;
            py = worldY + (packetMesh.position.y - worldY) * localEase * 0.82;
            pz = pos.z + (packetMesh.position.z - pos.z) * localEase * 0.82;
          }

          const sc = cur.packageOnly
            ? 0.0001
            : isFocus
              ? 1.55
              : isVisible
                ? isSignal
                  ? 1.25
                  : 1.0
                : 0.42;

          dummy.position.set(px, py, pz);
          dummy.scale.setScalar(sc * indexReveal);
          dummy.updateMatrix();
          confInst.setMatrixAt(idx, dummy.matrix);

          if (isFocus) tmpColor.copy(cBright);
          else if (isVisible && isSignal) tmpColor.copy(cSignal);
          else if (isVisible) tmpColor.copy(cStructure);
          else tmpColor.copy(cDim);
          confInst.setColorAt(idx, tmpColor);

          if (isVisible && !cur.packageOnly && !showBars && !showPacket) {
            tmpVec.set(px, py, pz).project(camera);
            if (tmpVec.z < 1) {
              const sx = (tmpVec.x * 0.5 + 0.5) * width;
              const sy = (-tmpVec.y * 0.5 + 0.5) * height;
              if (isFocus) {
                reticle.style.opacity = "1";
                reticle.style.transform = `translate3d(${(sx - 24).toFixed(1)}px, ${(sy - 24).toFixed(1)}px, 0)`;
              }
              if (isFocus || isSignal || cur.visibleIds.size <= 12) {
                labelCands.push({
                  id: n.id,
                  x: sx,
                  y: sy,
                  hot: isFocus || isSignal,
                  prio: isFocus ? 20 : isSignal ? 10 : 4,
                });
              }
            }
          }
        });
        confInst.instanceMatrix.needsUpdate = true;
        if (confInst.instanceColor) confInst.instanceColor.needsUpdate = true;

        unresList.forEach((n, idx) => {
          const pos = layout.positions.get(n.id)!;
          const pg = planeGroups.get(pos.plane)!;
          const isVisible =
            !cur.packageOnly && (cur.visibleIds.size === 0 || cur.visibleIds.has(n.id));
          const isFocus = n.id === focusNodeId;
          dummy.position.set(pos.x, pg.position.y + 0.09, pos.z);
          dummy.rotation.set(Math.PI / 2, 0, 0);
          dummy.scale.setScalar(cur.packageOnly ? 0.0001 : isFocus ? 1.45 : isVisible ? 1.0 : 0.35);
          dummy.updateMatrix();
          unresInst.setMatrixAt(idx, dummy.matrix);
        });
        unresInst.instanceMatrix.needsUpdate = true;

        if (!focusNodeId || cur.packageOnly || showBars || showPacket) {
          reticle.style.opacity = "0";
        }

        rankedCandidates.forEach((cand, idx) => {
          if (!showBars) {
            dummy.position.set(0, -10, 0);
            dummy.scale.set(0.001, 0.001, 0.001);
            dummy.updateMatrix();
            barInst.setMatrixAt(idx, dummy.matrix);
            return;
          }
          const c1Pos = Math.min(5, Math.max(0, (cand.c1_rank ?? idx + 1) - 1));
          const finalPos = idx;
          const slot = c1Pos + (finalPos - c1Pos) * localEase;
          const bx = -2.1 + slot * 0.84;
          const normH = Math.max(0.35, 1.85 - finalPos * 0.24) * localEase;
          dummy.position.set(bx, -1.65, 0.55);
          dummy.rotation.set(0, 0, 0);
          dummy.scale.set(1, normH, 1);
          dummy.updateMatrix();
          barInst.setMatrixAt(idx, dummy.matrix);
          tmpColor.setHex(finalPos <= 2 ? 0x64b8ff : 0x9eb8de);
          barInst.setColorAt(idx, tmpColor);
        });
        barInst.instanceMatrix.needsUpdate = true;
        if (barInst.instanceColor) barInst.instanceColor.needsUpdate = true;

        const connectReveal =
          cur.mode === "demo"
            ? sceneIdx < 3
              ? 0.15
              : sceneIdx === 3
                ? 0.25 + 0.75 * localEase
                : 1
            : 1;

        for (const ev of edgeVisuals) {
          const allowed = !cur.packageOnly && cur.allowedRelations.has(ev.edge.relation);
          const inActive =
            allowed &&
            (cur.activeEdgeIds.size === 0 || cur.activeEdgeIds.has(ev.edge.id));
          const isSignalEdge =
            inActive &&
            ev.edge.trusted &&
            cur.signalIds.has(ev.edge.src) &&
            cur.signalIds.has(ev.edge.dst);

          ev.line.visible = allowed && !showBars;
          if (!allowed || showBars) {
            ev.pulseMat.opacity = 0;
            continue;
          }

          if (!ev.edge.trusted) {
            ev.mat.color.setHex(0x8a91a5);
            ev.mat.opacity = inActive ? 0.55 : 0.12;
            ev.pulseMat.opacity = 0;
          } else if (isSignalEdge) {
            ev.mat.color.setHex(0x64b8ff);
            ev.mat.opacity = 0.88 * connectReveal;
            if (!reduced && (cur.mode === "hero" || (cur.mode === "demo" && sceneIdx >= 3) || cur.mode === "explorer")) {
              const rawU = (dt * 0.42 + ev.phase) % 1;
              const u = Math.max(0.01, Math.min(0.99, rawU < 0 ? rawU + 1 : rawU));
              ev.curve.getPointAt(u, pTemp);
              ev.pulse.position.copy(pTemp);
              ev.pulseMat.opacity = 0.95 * connectReveal;
            } else {
              ev.pulseMat.opacity = 0;
            }
          } else {
            ev.mat.color.setHex(RELATION_STYLE[ev.edge.relation].colorHex);
            ev.mat.opacity = inActive ? 0.42 : 0.08;
            ev.pulseMat.opacity = 0;
          }
        }

        for (const pl of PLANE_ORDER) {
          const el = planeLabelEls.get(pl)!;
          const pg = planeGroups.get(pl)!;
          tmpVec.set(-2.95, pg.position.y + 0.05, 1.55).project(camera);
          const sx = Math.max(10, Math.min(width - 70, (tmpVec.x * 0.5 + 0.5) * width));
          const sy = Math.max(10, Math.min(height - 20, (-tmpVec.y * 0.5 + 0.5) * height));
          el.style.transform = `translate3d(${sx.toFixed(1)}px, ${sy.toFixed(1)}px, 0)`;
        }

        for (const p of layout.packageSummaries) {
          const el = pkgLabelEls.get(p.id)!;
          if (!cur.packageOnly && cur.mode !== "explorer") {
            el.style.opacity = "0";
            continue;
          }
          tmpVec.set(p.x, PLANE_Y[p.plane] + 0.14, p.z + 0.56).project(camera);
          const sx = Math.max(10, Math.min(width - 130, (tmpVec.x * 0.5 + 0.5) * width - 48));
          const sy = Math.max(10, Math.min(height - 26, (-tmpVec.y * 0.5 + 0.5) * height - 10));
          el.style.transform = `translate3d(${sx.toFixed(1)}px, ${sy.toFixed(1)}px, 0)`;
          el.style.opacity = cur.packageOnly ? "1" : "0.74";
        }

        labelCands.sort((a, b) => b.prio - a.prio);
        const placed: Array<{ x: number; y: number; w: number; h: number }> = [];
        const shown = new Set<string>();
        const maxLabels = cur.mode === "hero" ? 6 : 8;
        for (const c of labelCands) {
          if (shown.size >= maxLabels) break;
          const el = nodeLabelEls.get(c.id);
          if (!el) continue;
          const lw = Math.min(118, (el.textContent?.length ?? 8) * 5.2 + 12);
          const lh = 15;
          const lx = Math.max(10, Math.min(width - lw - 10, c.x + 10));
          let ly = Math.max(10, Math.min(height - lh - 10, c.y - lh / 2));
          let hit = false;
          for (const p of placed) {
            if (!(lx + lw + 4 < p.x || lx > p.x + p.w + 4 || ly + lh + 4 < p.y || ly > p.y + p.h + 4)) {
              ly = p.y + p.h + 5;
              if (ly + lh > height - 10) hit = true;
            }
          }
          if (hit && c.prio < 20) continue;
          placed.push({ x: lx, y: ly, w: lw, h: lh });
          shown.add(c.id);
          el.style.transform = `translate3d(${lx.toFixed(1)}px, ${ly.toFixed(1)}px, 0)`;
          el.style.opacity = "1";
          el.style.borderColor = c.hot ? "rgba(100,184,255,0.78)" : "rgba(158,184,222,0.34)";
        }
        for (const [id, el] of nodeLabelEls.entries()) {
          if (!shown.has(id)) el.style.opacity = "0";
        }

        renderer.render(scene, camera);
      }
      raf = window.requestAnimationFrame(draw);
    };

    try {
      draw(performance.now());
    } catch {
      onWebGLFail?.();
      return;
    }
    raf = window.requestAnimationFrame(draw);

    return () => {
      window.cancelAnimationFrame(raf);
      if (resizeRaf) window.cancelAnimationFrame(resizeRaf);
      mq.removeEventListener("change", onMq);
      ro.disconnect();
      io.disconnect();
      host.removeEventListener("pointerdown", onDown);
      host.removeEventListener("pointermove", onMove);
      host.removeEventListener("pointerup", onUp);
      host.removeEventListener("pointerleave", onLeave);
      host.removeEventListener("wheel", onWheel);
      for (const d of disposables) d.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === host) host.removeChild(renderer.domElement);
    };
  }, [layout, trace, onWebGLFail]);

  return (
    <div style={{ position: "relative", width: "100%", height: heightCss, overflow: "hidden" }}>
      <div
        ref={hostRef}
        role="img"
        aria-label="Layered isometric 3D codebase planes: Interface, Routes, Code, and Data"
        style={{ width: "100%", height: "100%", touchAction: "none" }}
      />
      <div
        ref={reticleRef}
        aria-hidden="true"
        style={{
          position: "absolute",
          left: 0,
          top: 0,
          width: "48px",
          height: "48px",
          border: "1px solid var(--signal-line)",
          borderRadius: "4px",
          pointerEvents: "none",
          opacity: 0,
          transition: "opacity var(--dur-feedback) var(--ease-standard)",
        }}
      />
      <div
        ref={labelsRef}
        aria-hidden="true"
        style={{ position: "absolute", inset: 0, pointerEvents: "none", overflow: "hidden" }}
      />
    </div>
  );
}
