import {
  FILAMENT_STRIDE_FLOATS,
  QUALITY_PROFILES,
  SHELL_STRIDE_FLOATS,
  buildFilamentGeometry,
  buildShellGeometry,
  type OrbitQuality,
} from "./orbitGeometry";
import {
  FOUR_PI,
  PINCH_ANGLE,
  RESTING_QUAT,
  SIGNAL_PHI,
  TWO_PI,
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
  type Quat,
  type Vec3,
} from "./orbitMath";
import {
  FILAMENT_FRAG_GL2,
  FILAMENT_VERT_GL2,
  FLARE_FRAG_GL2,
  FLARE_VERT_GL2,
  SHELL_FRAG_GL2,
  SHELL_VERT_GL2,
} from "./orbitShaders";

interface PulseSlot {
  u0: number;
  age: number;
  active: boolean;
}

export interface OrbitControllerCallbacks {
  onReady: (quality: OrbitQuality) => void;
  onFallback: () => void;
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

  private shellLoc: Record<string, WebGLUniformLocation | null> = {};
  private filLoc: Record<string, WebGLUniformLocation | null> = {};
  private flareLoc: Record<string, WebGLUniformLocation | null> = {};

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

  private dragQuat: Quat = quatIdentity();
  private dragAngVelYaw = 0;
  private dragAngVelPitch = 0;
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
    this.unbindEvents();
    this.destroyGpuResources();
  }

  private initPrograms(gl: WebGL2RenderingContext): boolean {
    this.shellProg = createProgram(gl, SHELL_VERT_GL2, SHELL_FRAG_GL2);
    this.filamentProg = createProgram(gl, FILAMENT_VERT_GL2, FILAMENT_FRAG_GL2);
    this.flareProg = createProgram(gl, FLARE_VERT_GL2, FLARE_FRAG_GL2);

    if (!this.shellProg || !this.filamentProg || !this.flareProg) {
      return false;
    }

    this.shellLoc = {
      uModel: gl.getUniformLocation(this.shellProg, "uModel"),
      uProj: gl.getUniformLocation(this.shellProg, "uProj"),
      uViewport: gl.getUniformLocation(this.shellProg, "uViewport"),
      uCenterPx: gl.getUniformLocation(this.shellProg, "uCenterPx"),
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
      uCenterPx: gl.getUniformLocation(this.filamentProg, "uCenterPx"),
      uTime: gl.getUniformLocation(this.filamentProg, "uTime"),
      uFlow: gl.getUniformLocation(this.filamentProg, "uFlow"),
      uScrollOpen: gl.getUniformLocation(this.filamentProg, "uScrollOpen"),
      uPointerPx: gl.getUniformLocation(this.filamentProg, "uPointerPx"),
      uPointerStrength: gl.getUniformLocation(this.filamentProg, "uPointerStrength"),
      uHoverDir: gl.getUniformLocation(this.filamentProg, "uHoverDir"),
      uDragStretch: gl.getUniformLocation(this.filamentProg, "uDragStretch"),
      uPulses: gl.getUniformLocation(this.filamentProg, "uPulses"),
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
      uDragShift: gl.getUniformLocation(this.flareProg, "uDragShift"),
      uViewport: gl.getUniformLocation(this.flareProg, "uViewport"),
      uSizePx: gl.getUniformLocation(this.flareProg, "uSizePx"),
      uIntensity: gl.getUniformLocation(this.flareProg, "uIntensity"),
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
    for (let loc = 0; loc <= 5; loc++) {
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
    this.shellVao = null;
    this.shellVbo = null;
    this.shellIbo = null;
    this.filamentVao = null;
    this.filamentVbo = null;
    this.filamentIbo = null;
    this.flareVao = null;
    this.flareVbo = null;
  }

  private destroyGpuResources(): void {
    const gl = this.gl;
    if (!gl) return;
    this.freeGeometry(gl);
    if (this.shellProg) gl.deleteProgram(this.shellProg);
    if (this.filamentProg) gl.deleteProgram(this.filamentProg);
    if (this.flareProg) gl.deleteProgram(this.flareProg);
    this.shellProg = null;
    this.filamentProg = null;
    this.flareProg = null;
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
    this.scrollTarget = this.computeScrollTarget();
    if (this.reducedMotion && !this.contextLost) {
      this.scrollCur = this.scrollTarget;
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
    this.dragAngVelYaw = 0;
    this.dragAngVelPitch = 0;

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

      const yawStep = dx * 0.0092;
      const pitchStep = dy * 0.0092;
      const qYaw = quatFromAxisAngle(0, 1, 0, yawStep);
      const qPitch = quatFromAxisAngle(1, 0, 0, pitchStep);
      this.dragQuat = quatNormalize(quatMultiply(quatMultiply(qYaw, qPitch), this.dragQuat));

      this.dragAngVelYaw = clamp(yawStep * 48.0, -5.8, 5.8);
      this.dragAngVelPitch = clamp(pitchStep * 48.0, -5.8, 5.8);
      this.dragStretchTargetX = clamp(dx / 38, -0.55, 0.55);
      this.dragStretchTargetY = clamp(-dy / 38, -0.55, 0.55);
    }
  };

  private onHitPointerUp = (e: PointerEvent): void => {
    if (!this.dragging || e.pointerId !== this.dragPointerId) return;
    const wasClick = !this.dragMoved;
    this.endDrag(e.pointerId);

    if (wasClick) {
      const u0 = this.findClosestLoopU(e.clientX, e.clientY);
      this.triggerPulse(u0);
      if (this.reducedMotion) {
        this.renderFrame();
      }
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
      this.dragAngVelYaw = 0;
      this.dragAngVelPitch = 0;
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

    const scrollAlpha = 1 - Math.exp(-11.0 * dt);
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
      if (Math.abs(this.dragAngVelYaw) > 0.001 || Math.abs(this.dragAngVelPitch) > 0.001) {
        const qYaw = quatFromAxisAngle(0, 1, 0, this.dragAngVelYaw * dt);
        const qPitch = quatFromAxisAngle(1, 0, 0, this.dragAngVelPitch * dt);
        this.dragQuat = quatNormalize(quatMultiply(quatMultiply(qYaw, qPitch), this.dragQuat));
        const damp = Math.exp(-3.4 * dt);
        this.dragAngVelYaw *= damp;
        this.dragAngVelPitch *= damp;
      } else {
        this.dragAngVelYaw = 0;
        this.dragAngVelPitch = 0;
      }
    } else {
      const targetDecay = Math.exp(-10.0 * dt);
      this.dragStretchTargetX *= targetDecay;
      this.dragStretchTargetY *= targetDecay;
    }

    const stretchOmega = this.dragging ? 15.0 : 7.5;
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

    const scrollExit = smoothstep(0.06, 0.54, this.scrollCur);
    const signalSpeed = (1 / 8.8) * (1 + scrollExit * 0.4 + this.centerHoverCur * 0.65);
    this.signalU = (this.signalU + signalSpeed * dt) % 1;

    for (let i = 0; i < this.pulses.length; i++) {
      const p = this.pulses[i];
      if (!p.active) continue;
      p.age += dt;
      if (p.age >= 0.68) {
        p.active = false;
      }
    }
  }

  private renderFrame(): void {
    const gl = this.gl;
    if (!gl || !this.shellProg || !this.filamentProg || !this.flareProg) {
      return;
    }

    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);

    const s = this.scrollCur;
    this.statusHost.dataset.orbitScroll = s.toFixed(2);

    const scrollOpacity = 1.0 - smoothstep(0.14, 0.54, s);
    this.statusHost.dataset.orbitOpacity = scrollOpacity.toFixed(2);
    if (scrollOpacity < 0.005) {
      return;
    }

    const scrollExit = this.reducedMotion ? 0 : smoothstep(0.06, 0.54, s);
    const flowWeight = this.reducedMotion ? 0 : 1;

    const appearShell = this.reducedMotion ? 1 : easeOutCubic(this.appearElapsed / 0.16);
    const appearFibers = this.reducedMotion ? 1 : easeOutCubic((this.appearElapsed - 0.08) / 0.38);
    const appearTwist = this.reducedMotion ? 0 : 1 - easeOutCubic((this.appearElapsed - 0.14) / 0.5);
    const appearSignal = this.reducedMotion ? 1 : smoothstep(0.56, 0.78, this.appearElapsed);

    const idleYaw = this.reducedMotion ? 0 : Math.sin((this.elapsed * TWO_PI) / 17.5) * 0.048;
    const idlePitch = this.reducedMotion ? 0 : Math.cos((this.elapsed * TWO_PI) / 14.6) * 0.034;
    const idleFloatPx = this.reducedMotion ? 0 : Math.sin((this.elapsed * TWO_PI) / 8.4) * 3.8;

    const ptrYaw = this.ptrCurX * 0.125;
    const ptrPitch = this.ptrCurY * 0.09;
    const ptrShiftPxX = this.ptrCurX * 7.5;
    const ptrShiftPxY = this.ptrCurY * 5.5;

    const scrollYaw = scrollExit * 0.18;
    const scrollPitch = -scrollExit * 0.24 + this.centerHoverCur * 0.045;

    const ambientQuat = quatNormalize(
      quatMultiply(
        quatFromAxisAngle(0, 1, 0, idleYaw + ptrYaw + scrollYaw),
        quatFromAxisAngle(1, 0, 0, idlePitch + ptrPitch + scrollPitch)
      )
    );

    const baseQuat = quatNormalize(quatMultiply(this.dragQuat, RESTING_QUAT));
    const finalQuat = quatNormalize(quatMultiply(ambientQuat, baseQuat));

    const aspect = this.cssW / Math.max(1, this.cssH);
    const halfViewH = CAM_DIST * Math.tan(FOV_RAD * 0.5);
    const worldPerPx = (2 * halfViewH) / Math.max(1, this.cssH);

    const scrollLiftPx = -scrollExit * 36.0;
    const cx = this.anchorCx + ptrShiftPxX;
    const cy = this.anchorCy + idleFloatPx + ptrShiftPxY + scrollLiftPx;
    const centerPxX = cx;
    const centerPxY = this.cssH - cy;

    const tx = (cx - this.cssW * 0.5) * worldPerPx;
    const ty = (this.cssH * 0.5 - cy) * worldPerPx;
    const exitScale = 1.0 - scrollExit * 0.2;
    const scale = this.anchorSize * 0.336 * worldPerPx * (1 + appearTwist * 0.03) * exitScale;

    const proj = mat4Perspective(FOV_RAD, aspect, 0.5, 24.0);
    const model = mat4FromQuatScaleTranslate(finalQuat, scale, scale, scale, tx, ty, -CAM_DIST);
    this.lastMvp = mat4Multiply(proj, model);

    const shellOpacity = appearShell * scrollOpacity;
    const fiberOpacity = scrollOpacity;
    const signalAlpha = appearSignal * scrollOpacity;
    const ptrEff = this.ptrStrengthCur * scrollOpacity;
    const stretchX = this.dragStretchCurX * scrollOpacity;
    const stretchY = this.dragStretchCurY * scrollOpacity;
    const scrollOpen = scrollExit * 0.65;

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
      gl.uniform2f(this.shellLoc.uCenterPx, centerPxX, centerPxY);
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
      if (appearFibers < 0.01 || fiberOpacity < 0.01) return;
      gl.useProgram(this.filamentProg);
      gl.bindVertexArray(this.filamentVao);
      gl.uniformMatrix4fv(this.filLoc.uModel, false, model);
      gl.uniformMatrix4fv(this.filLoc.uProj, false, proj);
      gl.uniform2f(this.filLoc.uViewport, this.cssW, this.cssH);
      gl.uniform2f(this.filLoc.uCenterPx, centerPxX, centerPxY);
      gl.uniform1f(this.filLoc.uTime, this.elapsed);
      gl.uniform1f(this.filLoc.uFlow, flowWeight);
      gl.uniform1f(this.filLoc.uScrollOpen, scrollOpen);
      gl.uniform2f(this.filLoc.uPointerPx, this.ptrPxCurX, this.ptrPxCurY);
      gl.uniform1f(this.filLoc.uPointerStrength, ptrEff);
      gl.uniform2f(this.filLoc.uHoverDir, this.hoverDirCurX, this.hoverDirCurY);
      gl.uniform2f(this.filLoc.uDragStretch, stretchX, stretchY);
      gl.uniform4fv(this.filLoc.uPulses, this.pulseUniformBuf);
      gl.uniform1f(this.filLoc.uCenterHover, this.centerHoverCur * scrollOpacity);
      gl.uniform1f(this.filLoc.uAppearFibers, appearFibers);
      gl.uniform1f(this.filLoc.uAppearTwist, appearTwist);
      gl.uniform1f(this.filLoc.uSignalU, this.signalU);
      gl.uniform1f(this.filLoc.uSignalAlpha, signalAlpha);
      gl.uniform1f(this.filLoc.uLineScale, this.cssW < 640 ? 0.92 : 1.0);
      gl.uniform1f(this.filLoc.uCenterZ, -CAM_DIST);
      gl.uniform1f(this.filLoc.uOpacity, fiberOpacity);
      gl.uniform1f(this.filLoc.uDepthPass, pass);
      gl.drawElements(gl.TRIANGLES, this.filamentIndexCount, gl.UNSIGNED_INT, 0);
    };

    drawShellPass(-1.0);
    drawFilamentPass(-1.0);
    drawShellPass(1.0);
    drawFilamentPass(1.0);

    gl.blendFunc(gl.ONE, gl.ONE);

    const flareIntensity = signalAlpha * 0.82;
    if (flareIntensity > 0.01) {
      const flareSize = Math.max(24, Math.min(38, this.anchorSize * 0.088)) * exitScale;
      const uSig = this.signalU * FOUR_PI;
      const sf = evaluateTubeFrame(uSig, SIGNAL_PHI);
      const cPt: Vec3 = [sf.pos[0] - sf.off[0], sf.pos[1] - sf.off[1], sf.pos[2] - sf.off[2]];
      const cProj = projectPoint(this.lastMvp, cPt);
      const cPxX = (cProj[0] * 0.5 + 0.5) * this.cssW;
      const cPxY = (cProj[1] * 0.5 + 0.5) * this.cssH;
      const dPtr = Math.hypot(cPxX - this.ptrPxCurX, cPxY - this.ptrPxCurY);
      const gHover = Math.exp(-Math.pow(dPtr / 132.0, 2.0)) * ptrEff;
      const phase = SIGNAL_PHI / Math.PI;
      const hWave = Math.sin(dPtr * 0.042 - this.elapsed * 3.8 + phase * 0.9) * Math.exp(-dPtr / 190.0) * ptrEff;

      const sdx = cPxX - centerPxX;
      const sdy = cPxY - centerPxY;
      const sLen = Math.hypot(sdx, sdy) || 1;
      const sDirX = sdx / sLen;
      const sDirY = sdy / sLen;
      const align = sDirX * this.hoverDirCurX + sDirY * this.hoverDirCurY;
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

      const scrollWaveBoost = 1 + scrollOpen * 0.4;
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
        clickDisp * 0.068;

      const localSpread =
        breathe *
        (1 + scrollOpen * 0.18) *
        (1 + gHover * 0.46 - opp * 0.16 + clickDisp * 0.24);

      const surfWave =
        flowWeight * 0.018 * Math.cos(uSig * 2.0 - this.elapsed * 0.64 - phase * 1.35) +
        hWave * 0.026 +
        clickDisp * 0.02;

      const pScale = 1 + ptrEff * 0.03;
      const flarePos: Vec3 = [
        (cPt[0] + sf.off[0] * localSpread + sf.radial[0] * radialShift + sf.norm[0] * surfWave) * pScale,
        (cPt[1] + sf.off[1] * localSpread + sf.radial[1] * radialShift + sf.norm[1] * surfWave) * pScale,
        (cPt[2] + sf.off[2] * localSpread + sf.radial[2] * radialShift + sf.norm[2] * surfWave) * pScale,
      ];

      const stretchProj = sDirX * stretchX + sDirY * stretchY;
      const dragShiftScale = 0.042 + 0.055 * Math.abs(stretchProj);

      gl.useProgram(this.flareProg);
      gl.bindVertexArray(this.flareVao);
      gl.uniformMatrix4fv(this.flareLoc.uModel, false, model);
      gl.uniformMatrix4fv(this.flareLoc.uProj, false, proj);
      gl.uniform3f(this.flareLoc.uWorldPos, flarePos[0], flarePos[1], flarePos[2]);
      gl.uniform3f(this.flareLoc.uWorldTan, sf.tan[0], sf.tan[1], sf.tan[2]);
      gl.uniform2f(this.flareLoc.uDragShift, stretchX * dragShiftScale, stretchY * dragShiftScale);
      gl.uniform2f(this.flareLoc.uViewport, this.cssW, this.cssH);
      gl.uniform1f(this.flareLoc.uSizePx, flareSize);
      gl.uniform1f(this.flareLoc.uIntensity, flareIntensity);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }

    gl.bindVertexArray(null);
  }
}
