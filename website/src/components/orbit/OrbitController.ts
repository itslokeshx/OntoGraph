import {
  BEACON_STRIDE_FLOATS,
  FILAMENT_STRIDE_FLOATS,
  QUALITY_PROFILES,
  SHELL_STRIDE_FLOATS,
  buildBeaconGeometry,
  buildFilamentGeometry,
  buildShellGeometry,
  type OrbitQuality,
} from "./orbitGeometry";
import {
  FOUR_PI,
  PINCH_ANGLE,
  RESTING_QUAT,
  SECRET_GRAPH_NODES,
  SIGNAL_PHI,
  TWO_PI,
  evaluateLogoPulsePoint,
  evaluateOrbitCenter,
  evaluateTubeFrame,
  mat4FromQuatScaleTranslate,
  mat4Multiply,
  mat4Perspective,
  projectPoint,
  quatFromAxisAngle,
  quatIdentity,
  quatMultiply,
  quatNormalize,
  quatSlerp,
  type Vec3,
} from "./orbitMath";
import {
  BEACON_FRAG_GL2,
  BEACON_VERT_GL2,
  FILAMENT_FRAG_GL2,
  FILAMENT_VERT_GL2,
  FLARE_FRAG_GL2,
  FLARE_VERT_GL2,
  SHELL_FRAG_GL2,
  SHELL_VERT_GL2,
} from "./orbitShaders";

type EasterMode = "none" | "graph" | "logo";

interface PulseSlot {
  u0: number;
  age: number;
  active: boolean;
}

export interface OrbitControllerCallbacks {
  onReady: (quality: OrbitQuality) => void;
  onFallback: () => void;
  onModeChange?: (mode: EasterMode) => void;
}

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}

function smoothstep(edge0: number, edge1: number, x: number): number {
  const t = clamp((x - edge0) / Math.max(0.0001, edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}

function easeOutCubic(t: number): number {
  const c = clamp(t, 0, 1);
  return 1 - Math.pow(1 - c, 3);
}

function softLimit(v: number, limit: number): number {
  return limit * Math.tanh(v / limit);
}

function wrapDist(a: number, b: number): number {
  const d = (a - b + 0.5) % 1;
  return Math.abs((d < 0 ? d + 1 : d) - 0.5);
}

function stepCriticallyDamped(
  cur: number,
  vel: number,
  target: number,
  omega: number,
  dt: number
): [number, number] {
  const f = 1 + omega * dt;
  const exp = Math.exp(-omega * dt);
  const diff = cur - target;
  const nextCur = target + (diff * f + vel * dt) * exp;
  const nextVel = (vel - diff * omega * omega * dt) * exp;
  return [nextCur, nextVel];
}

function compileShader(
  gl: WebGL2RenderingContext,
  type: number,
  source: string
): WebGLShader | null {
  const sh = gl.createShader(type);
  if (!sh) return null;
  gl.shaderSource(sh, source);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    gl.deleteShader(sh);
    return null;
  }
  return sh;
}

function createProgram(
  gl: WebGL2RenderingContext,
  vertSrc: string,
  fragSrc: string
): WebGLProgram | null {
  const vs = compileShader(gl, gl.VERTEX_SHADER, vertSrc);
  const fs = compileShader(gl, gl.FRAGMENT_SHADER, fragSrc);
  if (!vs || !fs) {
    if (vs) gl.deleteShader(vs);
    if (fs) gl.deleteShader(fs);
    return null;
  }
  const prog = gl.createProgram();
  if (!prog) {
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    return null;
  }
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    gl.deleteProgram(prog);
    return null;
  }
  return prog;
}

function selectInitialQuality(gl: WebGL2RenderingContext): OrbitQuality {
  if (typeof window === "undefined") return "medium";
  const w = window.innerWidth;
  if (w < 768) return "low";
  const cores = navigator.hardwareConcurrency || 4;
  let rendererStr = "";
  try {
    const ext = gl.getExtension("WEBGL_debug_renderer_info");
    if (ext) {
      rendererStr = String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) || "").toLowerCase();
    } else {
      rendererStr = String(gl.getParameter(gl.RENDERER) || "").toLowerCase();
    }
  } catch {
    rendererStr = "";
  }
  if (
    rendererStr.includes("swiftshader") ||
    rendererStr.includes("llvmpipe") ||
    rendererStr.includes("software")
  ) {
    return "medium";
  }
  if (rendererStr.includes("intel") || cores <= 4 || w <= 1400) {
    return "medium";
  }
  return cores >= 8 && w >= 1400 ? "high" : "medium";
}

const CAM_DIST = 4.65;
const FOV_RAD = (34 * Math.PI) / 180;
const INITIAL_SIGNAL_U = (((PINCH_ANGLE % TWO_PI) + TWO_PI) % TWO_PI) / FOUR_PI;
const MAX_DRAG_YAW = 0.56;
const MAX_DRAG_PITCH = 0.44;

export class OrbitController {
  private canvas: HTMLCanvasElement;
  private canvasHostEl: HTMLElement;
  private scrollHeroEl: HTMLElement;
  private hitEl: HTMLElement;
  private statusHost: HTMLElement;
  private callbacks: OrbitControllerCallbacks;

  private gl: WebGL2RenderingContext | null = null;
  private quality: OrbitQuality = "medium";
  private disposed = false;
  private contextLost = false;

  private shellProg: WebGLProgram | null = null;
  private filamentProg: WebGLProgram | null = null;
  private flareProg: WebGLProgram | null = null;
  private beaconProg: WebGLProgram | null = null;

  private shellVao: WebGLVertexArrayObject | null = null;
  private shellVbo: WebGLBuffer | null = null;
  private shellIbo: WebGLBuffer | null = null;
  private shellIndexCount = 0;

  private filamentVao: WebGLVertexArrayObject | null = null;
  private filamentVbo: WebGLBuffer | null = null;
  private filamentIbo: WebGLBuffer | null = null;
  private filamentIndexCount = 0;

  private flareVao: WebGLVertexArrayObject | null = null;
  private flareVbo: WebGLBuffer | null = null;

  private beaconVao: WebGLVertexArrayObject | null = null;
  private beaconVbo: WebGLBuffer | null = null;
  private beaconCount = 0;

  private shellLoc: Record<string, WebGLUniformLocation | null> = {};
  private filLoc: Record<string, WebGLUniformLocation | null> = {};
  private flareLoc: Record<string, WebGLUniformLocation | null> = {};
  private beaconLoc: Record<string, WebGLUniformLocation | null> = {};

  private cssW = 1200;
  private cssH = 800;
  private dpr = 1;
  private anchorCx = 900;
  private anchorCy = 400;
  private anchorSize = 420;

  private rafId = 0;
  private running = false;
  private prevNow = 0;
  private elapsed = 0;
  private appearElapsed = 0;
  private reducedMotion = false;
  private paused = false;
  private heroVisible = true;
  private finePointer = true;

  private scrollTarget = 0;
  private scrollCur = 0;

  private ptrTargetX = 0;
  private ptrTargetY = 0;
  private ptrCurX = 0;
  private ptrCurY = 0;
  private ptrVelX = 0;
  private ptrVelY = 0;

  private ptrStrengthTarget = 0;
  private ptrStrengthCur = 0;
  private ptrStrengthVel = 0;

  private ptrPxTargetX = -2000;
  private ptrPxTargetY = -2000;
  private ptrPxCurX = -2000;
  private ptrPxCurY = -2000;

  private hoverDirTargetX = 1;
  private hoverDirTargetY = 0;
  private hoverDirCurX = 1;
  private hoverDirCurY = 0;

  private centerHoverTarget = 0;
  private centerHoverCur = 0;

  private dragYawRaw = 0;
  private dragPitchRaw = 0;
  private dragYawVel = 0;
  private dragPitchVel = 0;
  private dragStretchTargetX = 0;
  private dragStretchTargetY = 0;
  private dragStretchCurX = 0;
  private dragStretchCurY = 0;
  private dragStretchVelX = 0;
  private dragStretchVelY = 0;

  private dragging = false;
  private dragPointerId = -1;
  private downX = 0;
  private downY = 0;
  private lastDragX = 0;
  private lastDragY = 0;
  private dragMoved = false;
  private dragTouchLocked = false;

  private signalU = INITIAL_SIGNAL_U;
  private pulses: PulseSlot[] = [
    { u0: 0, age: 0, active: false },
    { u0: 0, age: 0, active: false },
    { u0: 0, age: 0, active: false },
  ];
  private pulseCursor = 0;
  private pulseUniformBuf = new Float32Array(12);

  private easterMode: EasterMode = "none";
  private easterElapsed = 0;
  private easterStartScrollY = 0;
  private clickCount = 0;
  private clickResetTimer = 0;

  private lastMvp: Float32Array = new Float32Array(16);
  private slowFrameCount = 0;
  private fpsSamples = 0;
  private fpsAccumMs = 0;

  private mqReduced: MediaQueryList | null = null;
  private mqFine: MediaQueryList | null = null;
  private resizeObs: ResizeObserver | null = null;
  private interObs: IntersectionObserver | null = null;

  constructor(
    canvas: HTMLCanvasElement,
    canvasHostEl: HTMLElement,
    scrollHeroEl: HTMLElement,
    hitEl: HTMLElement,
    statusHost: HTMLElement,
    callbacks: OrbitControllerCallbacks
  ) {
    this.canvas = canvas;
    this.canvasHostEl = canvasHostEl;
    this.scrollHeroEl = scrollHeroEl;
    this.hitEl = hitEl;
    this.statusHost = statusHost;
    this.callbacks = callbacks;
  }

  public start(): void {
    const gl = this.canvas.getContext("webgl2", {
      alpha: true,
      antialias: true,
      depth: false,
      stencil: false,
      premultipliedAlpha: true,
      preserveDrawingBuffer: false,
      powerPreference: "high-performance",
    });

    if (!gl) {
      this.callbacks.onFallback();
      return;
    }

    this.gl = gl;
    this.quality = selectInitialQuality(gl);

    if (!this.initPrograms(gl) || !this.uploadGeometry(gl, this.quality)) {
      this.destroyGpuResources();
      this.callbacks.onFallback();
      return;
    }

    this.mqReduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    this.reducedMotion = this.mqReduced.matches;
    this.mqFine = window.matchMedia("(pointer: fine)");
    this.finePointer = this.mqFine.matches;

    if (this.reducedMotion) {
      this.appearElapsed = 1.0;
    }

    this.bindEvents();
    this.measureLayout();
    this.syncScrollImmediate();
    this.renderFrame();

    this.statusHost.dataset.orbitReady = "1";
    this.statusHost.dataset.orbitQuality = this.quality;
    this.statusHost.dataset.orbitMode = this.easterMode;
    this.callbacks.onReady(this.quality);

    if (!this.reducedMotion) {
      this.startLoop();
    }
  }

  public setPaused(p: boolean): void {
    this.paused = p;
    if (p) {
      this.stopLoop();
    } else if (!this.reducedMotion && this.heroVisible && !document.hidden) {
      this.startLoop();
    }
  }

  public dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.stopLoop();
    if (this.clickResetTimer) {
      window.clearTimeout(this.clickResetTimer);
      this.clickResetTimer = 0;
    }
    this.unbindEvents();
    this.destroyGpuResources();
  }

  private initPrograms(gl: WebGL2RenderingContext): boolean {
    this.shellProg = createProgram(gl, SHELL_VERT_GL2, SHELL_FRAG_GL2);
    this.filamentProg = createProgram(gl, FILAMENT_VERT_GL2, FILAMENT_FRAG_GL2);
    this.flareProg = createProgram(gl, FLARE_VERT_GL2, FLARE_FRAG_GL2);
    this.beaconProg = createProgram(gl, BEACON_VERT_GL2, BEACON_FRAG_GL2);

    if (!this.shellProg || !this.filamentProg || !this.flareProg || !this.beaconProg) {
      return false;
    }

    this.shellLoc = {
      uModel: gl.getUniformLocation(this.shellProg, "uModel"),
      uProj: gl.getUniformLocation(this.shellProg, "uProj"),
      uViewport: gl.getUniformLocation(this.shellProg, "uViewport"),
      uTime: gl.getUniformLocation(this.shellProg, "uTime"),
      uFlow: gl.getUniformLocation(this.shellProg, "uFlow"),
      uScrollOpen: gl.getUniformLocation(this.shellProg, "uScrollOpen"),
      uPointerPx: gl.getUniformLocation(this.shellProg, "uPointerPx"),
      uPointerStrength: gl.getUniformLocation(this.shellProg, "uPointerStrength"),
      uHoverDir: gl.getUniformLocation(this.shellProg, "uHoverDir"),
      uDragStretch: gl.getUniformLocation(this.shellProg, "uDragStretch"),
      uPulses: gl.getUniformLocation(this.shellProg, "uPulses"),
      uAppearTwist: gl.getUniformLocation(this.shellProg, "uAppearTwist"),
      uCenterZ: gl.getUniformLocation(this.shellProg, "uCenterZ"),
      uOpacity: gl.getUniformLocation(this.shellProg, "uOpacity"),
      uDepthPass: gl.getUniformLocation(this.shellProg, "uDepthPass"),
    };

    this.filLoc = {
      uModel: gl.getUniformLocation(this.filamentProg, "uModel"),
      uProj: gl.getUniformLocation(this.filamentProg, "uProj"),
      uViewport: gl.getUniformLocation(this.filamentProg, "uViewport"),
      uTime: gl.getUniformLocation(this.filamentProg, "uTime"),
      uFlow: gl.getUniformLocation(this.filamentProg, "uFlow"),
      uScrollOpen: gl.getUniformLocation(this.filamentProg, "uScrollOpen"),
      uPointerPx: gl.getUniformLocation(this.filamentProg, "uPointerPx"),
      uPointerStrength: gl.getUniformLocation(this.filamentProg, "uPointerStrength"),
      uHoverDir: gl.getUniformLocation(this.filamentProg, "uHoverDir"),
      uDragStretch: gl.getUniformLocation(this.filamentProg, "uDragStretch"),
      uPulses: gl.getUniformLocation(this.filamentProg, "uPulses"),
      uGraphMorph: gl.getUniformLocation(this.filamentProg, "uGraphMorph"),
      uGraphHighlight: gl.getUniformLocation(this.filamentProg, "uGraphHighlight"),
      uLogoMorph: gl.getUniformLocation(this.filamentProg, "uLogoMorph"),
      uLogoWave: gl.getUniformLocation(this.filamentProg, "uLogoWave"),
      uCenterHover: gl.getUniformLocation(this.filamentProg, "uCenterHover"),
      uAppearFibers: gl.getUniformLocation(this.filamentProg, "uAppearFibers"),
      uAppearTwist: gl.getUniformLocation(this.filamentProg, "uAppearTwist"),
      uSignalU: gl.getUniformLocation(this.filamentProg, "uSignalU"),
      uSignalAlpha: gl.getUniformLocation(this.filamentProg, "uSignalAlpha"),
      uLineScale: gl.getUniformLocation(this.filamentProg, "uLineScale"),
      uCenterZ: gl.getUniformLocation(this.filamentProg, "uCenterZ"),
      uOpacity: gl.getUniformLocation(this.filamentProg, "uOpacity"),
      uDepthPass: gl.getUniformLocation(this.filamentProg, "uDepthPass"),
    };

    this.flareLoc = {
      uModel: gl.getUniformLocation(this.flareProg, "uModel"),
      uProj: gl.getUniformLocation(this.flareProg, "uProj"),
      uWorldPos: gl.getUniformLocation(this.flareProg, "uWorldPos"),
      uWorldTan: gl.getUniformLocation(this.flareProg, "uWorldTan"),
      uViewport: gl.getUniformLocation(this.flareProg, "uViewport"),
      uSizePx: gl.getUniformLocation(this.flareProg, "uSizePx"),
      uIntensity: gl.getUniformLocation(this.flareProg, "uIntensity"),
    };

    this.beaconLoc = {
      uModel: gl.getUniformLocation(this.beaconProg, "uModel"),
      uProj: gl.getUniformLocation(this.beaconProg, "uProj"),
      uDpr: gl.getUniformLocation(this.beaconProg, "uDpr"),
      uGraphReveal: gl.getUniformLocation(this.beaconProg, "uGraphReveal"),
      uGraphHighlight: gl.getUniformLocation(this.beaconProg, "uGraphHighlight"),
      uLogoMorph: gl.getUniformLocation(this.beaconProg, "uLogoMorph"),
    };

    return true;
  }

  private uploadGeometry(gl: WebGL2RenderingContext, quality: OrbitQuality): boolean {
    this.freeGeometry(gl);
    const profile = QUALITY_PROFILES[quality];

    const shell = buildShellGeometry(profile);
    this.shellVao = gl.createVertexArray();
    this.shellVbo = gl.createBuffer();
    this.shellIbo = gl.createBuffer();
    if (!this.shellVao || !this.shellVbo || !this.shellIbo) return false;

    gl.bindVertexArray(this.shellVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.shellVbo);
    gl.bufferData(gl.ARRAY_BUFFER, shell.vertices, gl.STATIC_DRAW);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.shellIbo);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, shell.indices, gl.STATIC_DRAW);

    const sStride = SHELL_STRIDE_FLOATS * 4;
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, sStride, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 3, gl.FLOAT, false, sStride, 12);
    gl.enableVertexAttribArray(2);
    gl.vertexAttribPointer(2, 2, gl.FLOAT, false, sStride, 24);
    gl.enableVertexAttribArray(3);
    gl.vertexAttribPointer(3, 3, gl.FLOAT, false, sStride, 32);
    gl.enableVertexAttribArray(4);
    gl.vertexAttribPointer(4, 3, gl.FLOAT, false, sStride, 44);
    this.shellIndexCount = shell.indexCount;

    const fil = buildFilamentGeometry(profile);
    this.filamentVao = gl.createVertexArray();
    this.filamentVbo = gl.createBuffer();
    this.filamentIbo = gl.createBuffer();
    if (!this.filamentVao || !this.filamentVbo || !this.filamentIbo) return false;

    gl.bindVertexArray(this.filamentVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.filamentVbo);
    gl.bufferData(gl.ARRAY_BUFFER, fil.vertices, gl.STATIC_DRAW);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.filamentIbo);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, fil.indices, gl.STATIC_DRAW);

    const fStride = FILAMENT_STRIDE_FLOATS * 4;
    for (let loc = 0; loc <= 9; loc++) {
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 3, gl.FLOAT, false, fStride, loc * 12);
    }
    this.filamentIndexCount = fil.indexCount;

    this.flareVao = gl.createVertexArray();
    this.flareVbo = gl.createBuffer();
    if (!this.flareVao || !this.flareVbo) return false;
    gl.bindVertexArray(this.flareVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.flareVbo);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 8, 0);

    const beacons = buildBeaconGeometry();
    this.beaconVao = gl.createVertexArray();
    this.beaconVbo = gl.createBuffer();
    if (!this.beaconVao || !this.beaconVbo) return false;
    gl.bindVertexArray(this.beaconVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.beaconVbo);
    gl.bufferData(gl.ARRAY_BUFFER, beacons.vertices, gl.STATIC_DRAW);
    const bStride = BEACON_STRIDE_FLOATS * 4;
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, bStride, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 3, gl.FLOAT, false, bStride, 12);
    this.beaconCount = beacons.count;

    gl.bindVertexArray(null);
    return true;
  }

  private freeGeometry(gl: WebGL2RenderingContext): void {
    if (this.shellVao) gl.deleteVertexArray(this.shellVao);
    if (this.shellVbo) gl.deleteBuffer(this.shellVbo);
    if (this.shellIbo) gl.deleteBuffer(this.shellIbo);
    if (this.filamentVao) gl.deleteVertexArray(this.filamentVao);
    if (this.filamentVbo) gl.deleteBuffer(this.filamentVbo);
    if (this.filamentIbo) gl.deleteBuffer(this.filamentIbo);
    if (this.flareVao) gl.deleteVertexArray(this.flareVao);
    if (this.flareVbo) gl.deleteBuffer(this.flareVbo);
    if (this.beaconVao) gl.deleteVertexArray(this.beaconVao);
    if (this.beaconVbo) gl.deleteBuffer(this.beaconVbo);
    this.shellVao = null;
    this.shellVbo = null;
    this.shellIbo = null;
    this.filamentVao = null;
    this.filamentVbo = null;
    this.filamentIbo = null;
    this.flareVao = null;
    this.flareVbo = null;
    this.beaconVao = null;
    this.beaconVbo = null;
  }

  private destroyGpuResources(): void {
    const gl = this.gl;
    if (!gl) return;
    this.freeGeometry(gl);
    if (this.shellProg) gl.deleteProgram(this.shellProg);
    if (this.filamentProg) gl.deleteProgram(this.filamentProg);
    if (this.flareProg) gl.deleteProgram(this.flareProg);
    if (this.beaconProg) gl.deleteProgram(this.beaconProg);
    this.shellProg = null;
    this.filamentProg = null;
    this.flareProg = null;
    this.beaconProg = null;
  }

  private measureLayout = (): void => {
    const gl = this.gl;
    if (!gl || this.disposed) return;

    const cRect = this.canvasHostEl.getBoundingClientRect();
    const hRect = this.hitEl.getBoundingClientRect();

    this.cssW = Math.max(240, Math.round(cRect.width));
    this.cssH = Math.max(240, Math.round(cRect.height));
    this.anchorCx = hRect.left - cRect.left + hRect.width * 0.5;
    this.anchorCy = hRect.top - cRect.top + hRect.height * 0.5;
    this.anchorSize = Math.max(180, Math.min(hRect.width, hRect.height));

    const maxDpr = QUALITY_PROFILES[this.quality].maxDpr;
    this.dpr = Math.min(window.devicePixelRatio || 1, maxDpr);

    const pxW = Math.max(1, Math.floor(this.cssW * this.dpr));
    const pxH = Math.max(1, Math.floor(this.cssH * this.dpr));

    if (this.canvas.width !== pxW || this.canvas.height !== pxH) {
      this.canvas.width = pxW;
      this.canvas.height = pxH;
    }
    gl.viewport(0, 0, pxW, pxH);

    if (this.reducedMotion || this.paused) {
      this.renderFrame();
    }
  };

  private computeScrollTarget(): number {
    const rect = this.scrollHeroEl.getBoundingClientRect();
    const span = Math.max(1, rect.height);
    return clamp(-rect.top / span, 0, 1);
  }

  private syncScrollImmediate(): void {
    this.scrollTarget = this.computeScrollTarget();
    this.scrollCur = this.scrollTarget;
  }

  private onScroll = (): void => {
    const nextY = window.scrollY;
    this.scrollTarget = this.computeScrollTarget();

    if (this.easterMode !== "none" && Math.abs(nextY - this.easterStartScrollY) > 75) {
      this.setEasterMode("none");
    }

    if (this.reducedMotion && !this.contextLost) {
      this.scrollCur = this.scrollTarget * 0.1;
      this.renderFrame();
    }
  };

  private onGlobalPointerMove = (e: PointerEvent): void => {
    if (!this.finePointer || this.reducedMotion) return;
    if (this.dragging) return;

    const cRect = this.canvasHostEl.getBoundingClientRect();
    const localX = e.clientX - cRect.left;
    const localY = e.clientY - cRect.top;

    const dx = localX - this.anchorCx;
    const dy = localY - this.anchorCy;
    const normR = Math.max(120, this.anchorSize * 0.78);
    const dist = Math.hypot(dx, dy);

    if (dist < normR * 2.1 && localY >= -48 && localY <= this.cssH + 48) {
      this.ptrTargetX = clamp(dx / normR, -1, 1);
      this.ptrTargetY = clamp(dy / normR, -1, 1);
      this.ptrPxTargetX = localX;
      this.ptrPxTargetY = this.cssH - localY;
      this.ptrStrengthTarget = smoothstep(normR * 1.48, normR * 0.44, dist);
      if (dist > 8) {
        this.hoverDirTargetX = dx / dist;
        this.hoverDirTargetY = -dy / dist;
      }
      const holeR = this.anchorSize * 0.22;
      this.centerHoverTarget = smoothstep(holeR * 1.35, holeR * 0.6, dist);
    } else {
      this.ptrTargetX = 0;
      this.ptrTargetY = 0;
      this.ptrStrengthTarget = 0;
      this.centerHoverTarget = 0;
    }
  };

  private onPointerLeaveWindow = (): void => {
    this.ptrTargetX = 0;
    this.ptrTargetY = 0;
    this.ptrStrengthTarget = 0;
    this.centerHoverTarget = 0;
  };

  private onHitPointerDown = (e: PointerEvent): void => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    this.dragging = true;
    this.dragPointerId = e.pointerId;
    this.downX = e.clientX;
    this.downY = e.clientY;
    this.lastDragX = e.clientX;
    this.lastDragY = e.clientY;
    this.dragMoved = false;
    this.dragTouchLocked = e.pointerType !== "touch";
    this.dragYawVel = 0;
    this.dragPitchVel = 0;

    if (e.pointerType !== "touch") {
      try {
        this.hitEl.setPointerCapture(e.pointerId);
      } catch {}
      this.hitEl.style.cursor = "grabbing";
    }
  };

  private onHitPointerMove = (e: PointerEvent): void => {
    if (!this.dragging || e.pointerId !== this.dragPointerId) return;
    const totalDx = e.clientX - this.downX;
    const totalDy = e.clientY - this.downY;

    if (!this.dragTouchLocked) {
      if (Math.hypot(totalDx, totalDy) < 8) return;
      if (Math.abs(totalDx) > Math.abs(totalDy) * 1.35) {
        this.dragTouchLocked = true;
        try {
          this.hitEl.setPointerCapture(e.pointerId);
        } catch {}
      } else {
        this.dragging = false;
        this.dragPointerId = -1;
        return;
      }
    }

    if (Math.hypot(totalDx, totalDy) >= 6) {
      this.dragMoved = true;
    }

    if (this.dragMoved) {
      const dx = e.clientX - this.lastDragX;
      const dy = e.clientY - this.lastDragY;
      this.lastDragX = e.clientX;
      this.lastDragY = e.clientY;

      this.dragYawRaw = clamp(this.dragYawRaw + dx * 0.0068, -1.6, 1.6);
      this.dragPitchRaw = clamp(this.dragPitchRaw + dy * 0.0062, -1.4, 1.4);
      this.dragYawVel = clamp(dx * 0.055, -2.6, 2.6);
      this.dragPitchVel = clamp(dy * 0.055, -2.6, 2.6);
      this.dragStretchTargetX = clamp(totalDx / 180, -0.75, 0.75);
      this.dragStretchTargetY = clamp(-totalDy / 180, -0.75, 0.75);
    }
  };

  private onHitPointerUp = (e: PointerEvent): void => {
    if (!this.dragging || e.pointerId !== this.dragPointerId) return;
    const wasClick = !this.dragMoved;
    this.endDrag(e.pointerId);

    if (wasClick) {
      this.handleSculptureClick(e.clientX, e.clientY);
    }
  };

  private onHitPointerCancel = (e: PointerEvent): void => {
    if (!this.dragging || e.pointerId !== this.dragPointerId) return;
    this.endDrag(e.pointerId);
  };

  private onWindowBlur = (): void => {
    if (this.dragging) {
      this.endDrag(this.dragPointerId);
    }
    this.onPointerLeaveWindow();
  };

  private endDrag(pointerId: number): void {
    this.dragging = false;
    this.dragPointerId = -1;
    this.dragStretchTargetX = 0;
    this.dragStretchTargetY = 0;
    this.hitEl.style.cursor = "grab";
    try {
      if (pointerId >= 0 && this.hitEl.hasPointerCapture(pointerId)) {
        this.hitEl.releasePointerCapture(pointerId);
      }
    } catch {}
  }

  private findClosestLoopU(clientX: number, clientY: number): number {
    const cRect = this.canvasHostEl.getBoundingClientRect();
    const clickNdcX = ((clientX - cRect.left) / Math.max(1, this.cssW)) * 2 - 1;
    const clickNdcY = 1 - ((clientY - cRect.top) / Math.max(1, this.cssH)) * 2;

    let bestU = 0;
    let bestDistSq = Infinity;
    const steps = 36;

    for (let i = 0; i < steps; i++) {
      const loopU = i / steps;
      const p = evaluateOrbitCenter(loopU * TWO_PI);
      const proj = projectPoint(this.lastMvp, p);
      const dx = proj[0] - clickNdcX;
      const dy = proj[1] - clickNdcY;
      const d2 = dx * dx + dy * dy;
      if (d2 < bestDistSq) {
        bestDistSq = d2;
        bestU = loopU;
      }
    }
    return bestU;
  }

  private triggerPulse(u0: number): void {
    const slot = this.pulses[this.pulseCursor];
    slot.u0 = u0;
    slot.age = 0;
    slot.active = true;
    this.pulseCursor = (this.pulseCursor + 1) % this.pulses.length;
  }

  private setEasterMode(mode: EasterMode): void {
    this.easterMode = mode;
    this.easterElapsed = 0;
    this.easterStartScrollY = window.scrollY;
    this.statusHost.dataset.orbitMode = mode;
    this.callbacks.onModeChange?.(mode);
  }

  private handleSculptureClick(clientX: number, clientY: number): void {
    const u0 = this.findClosestLoopU(clientX, clientY);
    this.triggerPulse(u0);

    if (this.reducedMotion) {
      this.renderFrame();
      return;
    }

    if (this.easterMode === "graph" && this.easterElapsed > 0.35 && this.clickCount === 0) {
      this.setEasterMode("none");
      return;
    }

    this.clickCount += 1;
    if (this.clickResetTimer) {
      window.clearTimeout(this.clickResetTimer);
    }

    if (this.clickCount === 2) {
      this.setEasterMode("graph");
    } else if (this.clickCount >= 3) {
      this.clickCount = 0;
      this.setEasterMode("logo");
      return;
    }

    this.clickResetTimer = window.setTimeout(() => {
      this.clickCount = 0;
      this.clickResetTimer = 0;
    }, 380);
  }

  private onKeyDown = (e: KeyboardEvent): void => {
    if (e.key === "Escape" && this.easterMode !== "none") {
      this.setEasterMode("none");
    }
  };

  private onVisibilityChange = (): void => {
    if (document.hidden) {
      this.stopLoop();
    } else if (!this.reducedMotion && !this.paused && this.heroVisible && !this.contextLost) {
      this.startLoop();
    }
  };

  private onReducedMotionChange = (): void => {
    this.reducedMotion = Boolean(this.mqReduced?.matches);
    if (this.reducedMotion) {
      this.stopLoop();
      this.appearElapsed = 1.0;
      this.easterMode = "none";
      this.dragYawRaw = 0;
      this.dragPitchRaw = 0;
      this.dragStretchCurX = 0;
      this.dragStretchCurY = 0;
      this.renderFrame();
    } else if (!this.paused && this.heroVisible && !document.hidden) {
      this.startLoop();
    }
  };

  private onFinePointerChange = (): void => {
    this.finePointer = Boolean(this.mqFine?.matches);
  };

  private onContextLost = (e: Event): void => {
    e.preventDefault();
    this.contextLost = true;
    this.stopLoop();
    this.callbacks.onFallback();
  };

  private onContextRestored = (): void => {
    const gl = this.gl;
    if (!gl || this.disposed) return;
    this.contextLost = false;
    if (this.initPrograms(gl) && this.uploadGeometry(gl, this.quality)) {
      this.measureLayout();
      this.renderFrame();
      this.callbacks.onReady(this.quality);
      if (!this.reducedMotion && !this.paused && this.heroVisible) {
        this.startLoop();
      }
    } else {
      this.callbacks.onFallback();
    }
  };

  private bindEvents(): void {
    window.addEventListener("scroll", this.onScroll, { passive: true });
    window.addEventListener("resize", this.measureLayout, { passive: true });
    window.addEventListener("pointermove", this.onGlobalPointerMove, { passive: true });
    window.addEventListener("blur", this.onWindowBlur);
    window.addEventListener("keydown", this.onKeyDown);
    document.addEventListener("mouseleave", this.onPointerLeaveWindow);
    document.addEventListener("visibilitychange", this.onVisibilityChange);

    this.hitEl.addEventListener("pointerdown", this.onHitPointerDown);
    this.hitEl.addEventListener("pointermove", this.onHitPointerMove);
    this.hitEl.addEventListener("pointerup", this.onHitPointerUp);
    this.hitEl.addEventListener("pointercancel", this.onHitPointerCancel);

    this.canvas.addEventListener("webglcontextlost", this.onContextLost, false);
    this.canvas.addEventListener("webglcontextrestored", this.onContextRestored, false);

    this.mqReduced?.addEventListener("change", this.onReducedMotionChange);
    this.mqFine?.addEventListener("change", this.onFinePointerChange);

    this.resizeObs = new ResizeObserver(() => {
      this.measureLayout();
    });
    this.resizeObs.observe(this.canvasHostEl);
    this.resizeObs.observe(this.hitEl);

    this.interObs = new IntersectionObserver(
      (entries) => {
        this.heroVisible = entries.some((entry) => entry.isIntersecting);
        if (this.heroVisible && !this.reducedMotion && !this.paused && !document.hidden && !this.contextLost) {
          this.startLoop();
        } else if (!this.heroVisible) {
          this.stopLoop();
        }
      },
      { threshold: 0.01 }
    );
    this.interObs.observe(this.scrollHeroEl);
  }

  private unbindEvents(): void {
    window.removeEventListener("scroll", this.onScroll);
    window.removeEventListener("resize", this.measureLayout);
    window.removeEventListener("pointermove", this.onGlobalPointerMove);
    window.removeEventListener("blur", this.onWindowBlur);
    window.removeEventListener("keydown", this.onKeyDown);
    document.removeEventListener("mouseleave", this.onPointerLeaveWindow);
    document.removeEventListener("visibilitychange", this.onVisibilityChange);

    this.hitEl.removeEventListener("pointerdown", this.onHitPointerDown);
    this.hitEl.removeEventListener("pointermove", this.onHitPointerMove);
    this.hitEl.removeEventListener("pointerup", this.onHitPointerUp);
    this.hitEl.removeEventListener("pointercancel", this.onHitPointerCancel);

    this.canvas.removeEventListener("webglcontextlost", this.onContextLost);
    this.canvas.removeEventListener("webglcontextrestored", this.onContextRestored);

    this.mqReduced?.removeEventListener("change", this.onReducedMotionChange);
    this.mqFine?.removeEventListener("change", this.onFinePointerChange);

    this.resizeObs?.disconnect();
    this.interObs?.disconnect();
  }

  private startLoop(): void {
    if (this.running || this.disposed || this.contextLost) return;
    this.running = true;
    this.prevNow = performance.now();
    this.rafId = window.requestAnimationFrame(this.tick);
  }

  private stopLoop(): void {
    if (!this.running) return;
    this.running = false;
    window.cancelAnimationFrame(this.rafId);
    this.rafId = 0;
  }

  private tick = (now: number): void => {
    if (!this.running || this.disposed || this.contextLost || document.hidden) {
      this.running = false;
      this.rafId = 0;
      return;
    }

    const rawDtMs = now - this.prevNow;
    const dt = clamp(rawDtMs * 0.001, 0.001, 0.05);
    this.prevNow = now;

    this.fpsAccumMs += Math.min(rawDtMs, 66);
    this.fpsSamples += 1;
    if (this.fpsSamples >= 30) {
      const avgMs = this.fpsAccumMs / this.fpsSamples;
      this.statusHost.dataset.orbitFps = String(Math.round(1000 / Math.max(1, avgMs)));
      if (avgMs > 34 && this.quality !== "low" && this.gl) {
        this.slowFrameCount += 1;
        if (this.slowFrameCount >= 3) {
          this.slowFrameCount = 0;
          this.quality = this.quality === "high" ? "medium" : "low";
          this.uploadGeometry(this.gl, this.quality);
          this.measureLayout();
          this.statusHost.dataset.orbitQuality = this.quality;
        }
      } else {
        this.slowFrameCount = 0;
      }
      this.fpsAccumMs = 0;
      this.fpsSamples = 0;
    }

    this.stepState(dt);
    this.renderFrame();
    this.rafId = window.requestAnimationFrame(this.tick);
  };

  private stepState(dt: number): void {
    this.elapsed += dt;
    this.appearElapsed = Math.min(1.0, this.appearElapsed + dt);

    const scrollAlpha = 1 - Math.exp(-12.0 * dt);
    this.scrollCur += (this.scrollTarget - this.scrollCur) * scrollAlpha;

    const ptrOmega = this.ptrStrengthTarget > 0.01 ? 14.0 : 7.5;
    [this.ptrCurX, this.ptrVelX] = stepCriticallyDamped(this.ptrCurX, this.ptrVelX, this.ptrTargetX, ptrOmega, dt);
    [this.ptrCurY, this.ptrVelY] = stepCriticallyDamped(this.ptrCurY, this.ptrVelY, this.ptrTargetY, ptrOmega, dt);

    const swellOmega = this.ptrStrengthTarget > this.ptrStrengthCur ? 22.0 : 7.2;
    [this.ptrStrengthCur, this.ptrStrengthVel] = stepCriticallyDamped(
      this.ptrStrengthCur,
      this.ptrStrengthVel,
      this.ptrStrengthTarget,
      swellOmega,
      dt
    );
    this.ptrStrengthCur = clamp(this.ptrStrengthCur, 0, 1.0);

    const pxAlpha = 1 - Math.exp(-16.0 * dt);
    this.ptrPxCurX += (this.ptrPxTargetX - this.ptrPxCurX) * pxAlpha;
    this.ptrPxCurY += (this.ptrPxTargetY - this.ptrPxCurY) * pxAlpha;

    const dirAlpha = 1 - Math.exp(-10.0 * dt);
    this.hoverDirCurX += (this.hoverDirTargetX - this.hoverDirCurX) * dirAlpha;
    this.hoverDirCurY += (this.hoverDirTargetY - this.hoverDirCurY) * dirAlpha;
    const dirLen = Math.hypot(this.hoverDirCurX, this.hoverDirCurY) || 1;
    this.hoverDirCurX /= dirLen;
    this.hoverDirCurY /= dirLen;

    this.centerHoverCur += (this.centerHoverTarget - this.centerHoverCur) * (1 - Math.exp(-8.5 * dt));

    if (!this.dragging) {
      [this.dragYawRaw, this.dragYawVel] = stepCriticallyDamped(this.dragYawRaw, this.dragYawVel, 0, 5.2, dt);
      [this.dragPitchRaw, this.dragPitchVel] = stepCriticallyDamped(this.dragPitchRaw, this.dragPitchVel, 0, 5.2, dt);
    }

    const stretchOmega = this.dragging ? 16.0 : 6.8;
    [this.dragStretchCurX, this.dragStretchVelX] = stepCriticallyDamped(
      this.dragStretchCurX,
      this.dragStretchVelX,
      this.dragStretchTargetX,
      stretchOmega,
      dt
    );
    [this.dragStretchCurY, this.dragStretchVelY] = stepCriticallyDamped(
      this.dragStretchCurY,
      this.dragStretchVelY,
      this.dragStretchTargetY,
      stretchOmega,
      dt
    );

    const scrollOpen = smoothstep(0.0, 0.48, this.scrollCur);
    let signalSpeed = (1 / 8.8) * (1 + scrollOpen * 0.45 + this.centerHoverCur * 0.65);
    if (this.easterMode === "logo" && this.easterElapsed < 0.24) {
      signalSpeed = 0;
    }
    this.signalU = (this.signalU + signalSpeed * dt) % 1;

    for (let i = 0; i < this.pulses.length; i++) {
      const p = this.pulses[i];
      if (!p.active) continue;
      p.age += dt;
      if (p.age >= 0.68) {
        p.active = false;
      }
    }

    if (this.easterMode === "graph") {
      this.easterElapsed += dt;
      if (this.easterElapsed >= 2.25) {
        this.setEasterMode("none");
      }
    } else if (this.easterMode === "logo") {
      this.easterElapsed += dt;
      if (this.easterElapsed >= 2.05) {
        this.setEasterMode("none");
      }
    }
  }

  private renderFrame(): void {
    const gl = this.gl;
    if (!gl || !this.shellProg || !this.filamentProg || !this.flareProg || !this.beaconProg) {
      return;
    }

    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);

    const s = this.reducedMotion ? 0 : this.scrollCur;
    this.statusHost.dataset.orbitScroll = s.toFixed(2);

    const scrollOpen = smoothstep(0.0, 0.48, s);
    const flowWeight = this.reducedMotion ? 0 : 1;

    let graphMorph = 0;
    let graphReveal = 0;
    let graphHighlight = 0;
    if (this.easterMode === "graph") {
      const t = this.easterElapsed;
      const enter = easeOutCubic(t / 0.34);
      const exit = 1 - smoothstep(1.82, 2.25, t);
      graphMorph = enter * exit;
      graphReveal = smoothstep(0.18, 0.50, t) * exit;
      graphHighlight = smoothstep(0.32, 0.66, t) * exit;
    }

    let logoMorph = 0;
    let logoWave = 0;
    let logoPulse = -1;
    if (this.easterMode === "logo") {
      const t = this.easterElapsed;
      if (t < 0.28) {
        logoWave = clamp(t / 0.26, 0.001, 0.999);
      }
      const enter = easeOutCubic((t - 0.14) / 0.42);
      const exit = 1 - smoothstep(1.62, 2.05, t);
      logoMorph = enter * exit;
      if (t >= 0.58 && t <= 1.62) {
        logoPulse = clamp((t - 0.58) / 0.96, 0, 1);
      }
    }

    const appearShell = this.reducedMotion ? 1 : easeOutCubic(this.appearElapsed / 0.16);
    const appearFibers = this.reducedMotion ? 1 : easeOutCubic((this.appearElapsed - 0.08) / 0.38);
    const appearTwist = this.reducedMotion ? 0 : 1 - easeOutCubic((this.appearElapsed - 0.14) / 0.5);
    const appearSignal = this.reducedMotion ? 1 : smoothstep(0.56, 0.78, this.appearElapsed);

    const idleYaw = this.reducedMotion ? 0 : Math.sin((this.elapsed * TWO_PI) / 17.5) * 0.052;
    const idlePitch = this.reducedMotion ? 0 : Math.cos((this.elapsed * TWO_PI) / 14.6) * 0.036;
    const idleFloatPx = this.reducedMotion ? 0 : Math.sin((this.elapsed * TWO_PI) / 8.4) * 3.8;

    const ptrYaw = this.ptrCurX * 0.135;
    const ptrPitch = this.ptrCurY * 0.095;
    const ptrShiftPxX = this.ptrCurX * 7.5;
    const ptrShiftPxY = this.ptrCurY * 5.5;

    const scrollYaw = scrollOpen * 0.14;
    const scrollPitch = -scrollOpen * 0.08 + this.centerHoverCur * 0.045;

    const dragYaw = softLimit(this.dragYawRaw, MAX_DRAG_YAW);
    const dragPitch = softLimit(this.dragPitchRaw, MAX_DRAG_PITCH);

    const morphMax = Math.max(graphMorph, logoMorph);
    const activeYaw = softLimit(idleYaw + ptrYaw + scrollYaw + dragYaw, 0.62) * (1 - morphMax);
    const activePitch = softLimit(idlePitch + ptrPitch + scrollPitch + dragPitch, 0.48) * (1 - morphMax);

    const dynamicQuat = quatNormalize(
      quatMultiply(quatFromAxisAngle(0, 1, 0, activeYaw), quatFromAxisAngle(1, 0, 0, activePitch))
    );

    const restBlended = quatSlerp(quatIdentity(), RESTING_QUAT, 1 - morphMax * 0.88);
    const finalQuat = quatNormalize(quatMultiply(dynamicQuat, restBlended));

    const aspect = this.cssW / Math.max(1, this.cssH);
    const halfViewH = CAM_DIST * Math.tan(FOV_RAD * 0.5);
    const worldPerPx = (2 * halfViewH) / Math.max(1, this.cssH);

    const scrollParallaxPx = s * 22.0;
    const cx = this.anchorCx + ptrShiftPxX;
    const cy = this.anchorCy + idleFloatPx + ptrShiftPxY + scrollParallaxPx;

    const tx = (cx - this.cssW * 0.5) * worldPerPx;
    const ty = (this.cssH * 0.5 - cy) * worldPerPx;
    const scale = this.anchorSize * 0.342 * worldPerPx * (1 + appearTwist * 0.03);

    const proj = mat4Perspective(FOV_RAD, aspect, 0.5, 24.0);
    const model = mat4FromQuatScaleTranslate(finalQuat, scale, scale, scale, tx, ty, -CAM_DIST);
    this.lastMvp = mat4Multiply(proj, model);

    const shellOpacity = appearShell * (1 - smoothstep(0.0, 0.3, morphMax));
    const signalAlpha = appearSignal * (1 - graphMorph) * (1 - logoMorph);
    const ptrEff = this.ptrStrengthCur * (1 - morphMax);
    const stretchX = this.dragStretchCurX * (1 - morphMax);
    const stretchY = this.dragStretchCurY * (1 - morphMax);

    for (let i = 0; i < 3; i++) {
      const p = this.pulses[i];
      const base = i * 4;
      if (p.active) {
        const life = clamp(p.age / 0.68, 0, 1);
        const env = Math.sin(life * Math.PI) * (1 - life * 0.28);
        this.pulseUniformBuf[base] = p.u0;
        this.pulseUniformBuf[base + 1] = life;
        this.pulseUniformBuf[base + 2] = env;
        this.pulseUniformBuf[base + 3] = 0;
      } else {
        this.pulseUniformBuf[base] = 0;
        this.pulseUniformBuf[base + 1] = 0;
        this.pulseUniformBuf[base + 2] = 0;
        this.pulseUniformBuf[base + 3] = 0;
      }
    }

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

    const drawShellPass = (pass: number) => {
      if (shellOpacity < 0.01) return;
      gl.useProgram(this.shellProg);
      gl.bindVertexArray(this.shellVao);
      gl.uniformMatrix4fv(this.shellLoc.uModel, false, model);
      gl.uniformMatrix4fv(this.shellLoc.uProj, false, proj);
      gl.uniform2f(this.shellLoc.uViewport, this.cssW, this.cssH);
      gl.uniform1f(this.shellLoc.uTime, this.elapsed);
      gl.uniform1f(this.shellLoc.uFlow, flowWeight);
      gl.uniform1f(this.shellLoc.uScrollOpen, scrollOpen);
      gl.uniform2f(this.shellLoc.uPointerPx, this.ptrPxCurX, this.ptrPxCurY);
      gl.uniform1f(this.shellLoc.uPointerStrength, ptrEff);
      gl.uniform2f(this.shellLoc.uHoverDir, this.hoverDirCurX, this.hoverDirCurY);
      gl.uniform2f(this.shellLoc.uDragStretch, stretchX, stretchY);
      gl.uniform4fv(this.shellLoc.uPulses, this.pulseUniformBuf);
      gl.uniform1f(this.shellLoc.uAppearTwist, appearTwist);
      gl.uniform1f(this.shellLoc.uCenterZ, -CAM_DIST);
      gl.uniform1f(this.shellLoc.uOpacity, shellOpacity);
      gl.uniform1f(this.shellLoc.uDepthPass, pass);
      gl.drawElements(gl.TRIANGLES, this.shellIndexCount, gl.UNSIGNED_SHORT, 0);
    };

    const drawFilamentPass = (pass: number) => {
      if (appearFibers < 0.01) return;
      gl.useProgram(this.filamentProg);
      gl.bindVertexArray(this.filamentVao);
      gl.uniformMatrix4fv(this.filLoc.uModel, false, model);
      gl.uniformMatrix4fv(this.filLoc.uProj, false, proj);
      gl.uniform2f(this.filLoc.uViewport, this.cssW, this.cssH);
      gl.uniform1f(this.filLoc.uTime, this.elapsed);
      gl.uniform1f(this.filLoc.uFlow, flowWeight * (1 - morphMax));
      gl.uniform1f(this.filLoc.uScrollOpen, scrollOpen * (1 - morphMax));
      gl.uniform2f(this.filLoc.uPointerPx, this.ptrPxCurX, this.ptrPxCurY);
      gl.uniform1f(this.filLoc.uPointerStrength, ptrEff);
      gl.uniform2f(this.filLoc.uHoverDir, this.hoverDirCurX, this.hoverDirCurY);
      gl.uniform2f(this.filLoc.uDragStretch, stretchX, stretchY);
      gl.uniform4fv(this.filLoc.uPulses, this.pulseUniformBuf);
      gl.uniform1f(this.filLoc.uGraphMorph, graphMorph);
      gl.uniform1f(this.filLoc.uGraphHighlight, graphHighlight);
      gl.uniform1f(this.filLoc.uLogoMorph, logoMorph);
      gl.uniform1f(this.filLoc.uLogoWave, logoWave);
      gl.uniform1f(this.filLoc.uCenterHover, this.centerHoverCur * (1 - morphMax));
      gl.uniform1f(this.filLoc.uAppearFibers, appearFibers);
      gl.uniform1f(this.filLoc.uAppearTwist, appearTwist);
      gl.uniform1f(this.filLoc.uSignalU, this.signalU);
      gl.uniform1f(this.filLoc.uSignalAlpha, signalAlpha);
      gl.uniform1f(this.filLoc.uLineScale, this.cssW < 640 ? 0.92 : 1.0);
      gl.uniform1f(this.filLoc.uCenterZ, -CAM_DIST);
      gl.uniform1f(this.filLoc.uOpacity, 1.0);
      gl.uniform1f(this.filLoc.uDepthPass, pass);
      gl.drawElements(gl.TRIANGLES, this.filamentIndexCount, gl.UNSIGNED_INT, 0);
    };

    drawShellPass(-1.0);
    drawFilamentPass(-1.0);
    drawShellPass(1.0);
    drawFilamentPass(1.0);

    gl.blendFunc(gl.ONE, gl.ONE);

    if (graphReveal > 0.01 || logoMorph > 0.4) {
      gl.useProgram(this.beaconProg);
      gl.bindVertexArray(this.beaconVao);
      gl.uniformMatrix4fv(this.beaconLoc.uModel, false, model);
      gl.uniformMatrix4fv(this.beaconLoc.uProj, false, proj);
      gl.uniform1f(this.beaconLoc.uDpr, this.dpr);
      gl.uniform1f(this.beaconLoc.uGraphReveal, graphReveal);
      gl.uniform1f(this.beaconLoc.uGraphHighlight, graphHighlight);
      gl.uniform1f(this.beaconLoc.uLogoMorph, logoMorph);
      gl.drawArrays(gl.POINTS, 0, this.beaconCount);
    }

    let flarePos: Vec3;
    let flareTan: Vec3;
    let flareIntensity = 0;
    let flareSize = Math.max(24, Math.min(38, this.anchorSize * 0.088));

    if (logoPulse >= 0) {
      flarePos = evaluateLogoPulsePoint(logoPulse);
      const nextP = evaluateLogoPulsePoint(Math.min(1, logoPulse + 0.02));
      flareTan = [nextP[0] - flarePos[0], nextP[1] - flarePos[1], 0.01];
      flareIntensity = 0.82;
    } else if (graphHighlight > 0.05) {
      flarePos = SECRET_GRAPH_NODES[12].pos;
      flareTan = [1, 0, 0];
      flareIntensity = graphHighlight * 0.78;
    } else {
      const uSig = this.signalU * FOUR_PI;
      const sf = evaluateTubeFrame(uSig, SIGNAL_PHI);
      const cPt: Vec3 = [sf.pos[0] - sf.off[0], sf.pos[1] - sf.off[1], sf.pos[2] - sf.off[2]];
      const cProj = projectPoint(this.lastMvp, cPt);
      const cPxX = (cProj[0] * 0.5 + 0.5) * this.cssW;
      const cPxY = (cProj[1] * 0.5 + 0.5) * this.cssH;
      const dPtr = Math.hypot(cPxX - this.ptrPxCurX, cPxY - this.ptrPxCurY);
      const gHover = Math.exp(-Math.pow(dPtr / 128.0, 2.0)) * ptrEff;
      const phase = SIGNAL_PHI / Math.PI;
      const hWave = Math.sin(dPtr * 0.042 - this.elapsed * 3.8 + phase * 0.9) * Math.exp(-dPtr / 185.0) * ptrEff;

      const rLen = Math.hypot(cPt[0], cPt[1]) || 1;
      const r2x = cPt[0] / rLen;
      const r2y = cPt[1] / rLen;
      const align = r2x * this.hoverDirCurX + r2y * this.hoverDirCurY;
      const opp = smoothstep(-0.1, -0.92, align) * ptrEff;
      const flank = (1 - Math.abs(align)) * ptrEff;

      const loopT = ((uSig / TWO_PI) % 1 + 1) % 1;
      let clickDisp = 0;
      for (let i = 0; i < 3; i++) {
        const pl = this.pulses[i];
        if (!pl.active) continue;
        const life = clamp(pl.age / 0.68, 0, 1);
        const env0 = Math.sin(life * Math.PI) * (1 - life * 0.28);
        const travel = life * 0.46;
        const dF = wrapDist(loopT, (pl.u0 + travel) % 1);
        const dB = wrapDist(loopT, ((pl.u0 - travel) % 1 + 1) % 1);
        const env = Math.exp(-Math.pow(dF / 0.068, 2.0)) + Math.exp(-Math.pow(dB / 0.068, 2.0));
        const osc = Math.cos(Math.min(dF, dB) * 22.0 - life * 8.2);
        clickDisp += env * osc * env0;
      }

      const scrollWaveBoost = 1 + scrollOpen * 0.45;
      const breathe =
        1 +
        flowWeight *
          scrollWaveBoost *
          (0.052 * Math.sin(uSig * 2.0 - this.elapsed * 0.72) +
            0.032 * Math.sin(uSig * 3.0 + this.elapsed * 0.54 + phase * 1.45) +
            0.018 * Math.cos(uSig * 5.0 - this.elapsed * 0.46 + phase * 1.2));

      const radialShift =
        flowWeight * 0.02 * Math.sin(uSig * 3.0 - this.elapsed * 0.82 + phase * 0.8) +
        gHover * 0.165 -
        opp * 0.072 +
        flank * 0.032 +
        clickDisp * 0.064;

      const localSpread =
        breathe *
        (1 + scrollOpen * 0.24) *
        (1 + gHover * 0.48 - opp * 0.16 + clickDisp * 0.22);

      const surfWave =
        flowWeight * 0.018 * Math.cos(uSig * 2.0 - this.elapsed * 0.64 - phase * 1.35) +
        hWave * 0.026 +
        clickDisp * 0.018;

      const stretchProj = r2x * stretchX + r2y * stretchY;
      const stretchScale = 0.048 + 0.065 * Math.abs(stretchProj);
      const xyScale = 1 + scrollOpen * 0.055 + ptrEff * 0.032;

      flarePos = [
        (cPt[0] + sf.off[0] * localSpread + sf.radial[0] * radialShift + sf.norm[0] * surfWave + stretchX * stretchScale) * xyScale,
        (cPt[1] + sf.off[1] * localSpread + sf.radial[1] * radialShift + sf.norm[1] * surfWave + stretchY * stretchScale) * xyScale,
        cPt[2] + sf.off[2] * localSpread + sf.radial[2] * radialShift + sf.norm[2] * surfWave,
      ];
      flareTan = sf.tan;
      flareIntensity = signalAlpha * 0.82;
    }

    if (flareIntensity > 0.01) {
      gl.useProgram(this.flareProg);
      gl.bindVertexArray(this.flareVao);
      gl.uniformMatrix4fv(this.flareLoc.uModel, false, model);
      gl.uniformMatrix4fv(this.flareLoc.uProj, false, proj);
      gl.uniform3f(this.flareLoc.uWorldPos, flarePos[0], flarePos[1], flarePos[2]);
      gl.uniform3f(this.flareLoc.uWorldTan, flareTan[0], flareTan[1], flareTan[2]);
      gl.uniform2f(this.flareLoc.uViewport, this.cssW, this.cssH);
      gl.uniform1f(this.flareLoc.uSizePx, flareSize);
      gl.uniform1f(this.flareLoc.uIntensity, flareIntensity);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }

    gl.bindVertexArray(null);
  }
}
