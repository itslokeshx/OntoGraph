import { useEffect, useRef } from "react";

const VERT = `
attribute vec2 a_pos;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
}
`;

// Fast single-pass 3-octave FBM topographic shader (zero nested double-FBM for locked 60fps scroll).
const FRAG = `
precision mediump float;
uniform vec2 u_res;
uniform float u_time;
uniform vec2 u_mouse;
uniform float u_scroll;
uniform float u_dark;

float hash(vec2 p) {
  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
    mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
    u.y
  );
}

float fbm(vec2 p) {
  float v = 0.0;
  float a = 0.5;
  for (int i = 0; i < 3; i++) {
    v += a * noise(p);
    p *= 2.02;
    a *= 0.5;
  }
  return v;
}

void main() {
  vec2 uv = gl_FragCoord.xy / max(u_res, vec2(1.0));
  float aspect = u_res.x / max(u_res.y, 1.0);
  vec2 p = vec2((uv.x - 0.5) * aspect, uv.y - 0.5);

  vec2 m = vec2((u_mouse.x - 0.5) * aspect, (1.0 - u_mouse.y) - 0.5);
  float dist = length(p - m);
  p += normalize(p - m + vec2(0.0001)) * (exp(-dist * 3.0) * 0.11);

  float t = u_time * 0.038;
  float field = fbm(p * 2.15 + vec2(t * 0.5, -u_scroll * 0.55));
  float contour = abs(fract(field * 9.0) - 0.5);
  float line = 1.0 - smoothstep(0.0, 0.034, contour);

  float warmth = exp(-dist * 2.2) * 0.042 + exp(-length(p - vec2(0.36 * aspect, 0.22)) * 1.9) * 0.028;

  // Formal Anthropic Ivory (#FAF9F5) & Obsidian (#141413) with subtle Clay (#D97757)
  vec3 bgLight = vec3(0.9804, 0.9765, 0.9608);    // #FAF9F5
  vec3 lineLight = vec3(0.9098, 0.9059, 0.8863);  // #E8E7E2
  vec3 clay = vec3(0.8510, 0.4667, 0.3412);       // #D97757

  vec3 bgDark = vec3(0.0784, 0.0784, 0.0745);     // #141413
  vec3 lineDark = vec3(0.2000, 0.2000, 0.1882);   // #333330

  vec3 col = mix(bgLight, bgDark, u_dark);
  vec3 lCol = mix(lineLight, lineDark, u_dark);
  col = mix(col, lCol, line * (u_dark > 0.5 ? 0.55 : 0.46));
  col = mix(col, clay, warmth + line * exp(-dist * 2.5) * 0.09);

  gl_FragColor = vec4(col, 1.0);
}
`;

export default function AmbientShader() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (mq.matches) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const gl = canvas.getContext("webgl", { alpha: false, antialias: false, powerPreference: "low-power" });
    if (!gl) return;

    const compile = (type: number, src: string) => {
      const sh = gl.createShader(type);
      if (!sh) return null;
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      return gl.getShaderParameter(sh, gl.COMPILE_STATUS) ? sh : null;
    };

    const vs = compile(gl.VERTEX_SHADER, VERT);
    const fs = compile(gl.FRAGMENT_SHADER, FRAG);
    if (!vs || !fs) return;
    const prog = gl.createProgram();
    if (!prog) return;
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;
    gl.useProgram(prog);

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const aPos = gl.getAttribLocation(prog, "a_pos");
    gl.enableVertexAttribArray(aPos);
    gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0);

    const uRes = gl.getUniformLocation(prog, "u_res");
    const uTime = gl.getUniformLocation(prog, "u_time");
    const uMouse = gl.getUniformLocation(prog, "u_mouse");
    const uScroll = gl.getUniformLocation(prog, "u_scroll");
    const uDark = gl.getUniformLocation(prog, "u_dark");

    let targetMouse = { x: 0.65, y: 0.35 };
    let mouse = { x: 0.65, y: 0.35 };
    let scrollNorm = 0;
    let targetScroll = 0;
    let maxScroll = 1;
    let isDark = document.documentElement.getAttribute("data-theme") === "dark" ? 1 : 0;
    let raf = 0;
    let running = !document.hidden;

    const updateBounds = () => {
      maxScroll = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
      // 0.5x bilinear resolution gives velvety smooth lines with ~4x less GPU load.
      const w = Math.max(1, Math.floor(window.innerWidth * 0.5));
      const h = Math.max(1, Math.floor(window.innerHeight * 0.5));
      canvas.width = w;
      canvas.height = h;
      gl.viewport(0, 0, w, h);
    };

    const onMove = (e: PointerEvent) => {
      targetMouse.x = e.clientX / Math.max(1, window.innerWidth);
      targetMouse.y = e.clientY / Math.max(1, window.innerHeight);
    };
    const onScroll = () => {
      targetScroll = Math.min(1, window.scrollY / maxScroll);
    };
    const onVis = () => {
      running = !document.hidden;
    };

    const ro = new ResizeObserver(updateBounds);
    ro.observe(document.documentElement);
    const themeObs = new MutationObserver(() => {
      isDark = document.documentElement.getAttribute("data-theme") === "dark" ? 1 : 0;
    });
    themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true });
    document.addEventListener("visibilitychange", onVis);
    updateBounds();
    onScroll();

    const t0 = performance.now();
    const render = (now: number) => {
      if (running) {
        mouse.x += (targetMouse.x - mouse.x) * 0.045;
        mouse.y += (targetMouse.y - mouse.y) * 0.045;
        scrollNorm += (targetScroll - scrollNorm) * 0.08;
        gl.uniform2f(uRes, canvas.width, canvas.height);
        gl.uniform1f(uTime, (now - t0) * 0.001);
        gl.uniform2f(uMouse, mouse.x, mouse.y);
        gl.uniform1f(uScroll, scrollNorm);
        gl.uniform1f(uDark, isDark);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      }
      raf = window.requestAnimationFrame(render);
    };
    raf = window.requestAnimationFrame(render);

    return () => {
      window.cancelAnimationFrame(raf);
      ro.disconnect();
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("scroll", onScroll);
      document.removeEventListener("visibilitychange", onVis);
      themeObs.disconnect();
      gl.deleteProgram(prog);
      gl.deleteShader(vs);
      gl.deleteShader(fs);
      gl.deleteBuffer(buf);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      style={{
        position: "fixed",
        inset: 0,
        width: "100%",
        height: "100%",
        zIndex: 0,
        pointerEvents: "none",
        transform: "translateZ(0)",
        willChange: "transform",
        contain: "strict",
      }}
    />
  );
}
