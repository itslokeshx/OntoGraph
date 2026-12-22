import { useEffect, useRef } from "react";

const VERT = `
attribute vec2 a_pos;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
}
`;

// Calm Anthropic-editorial topographic contour lines & subtle terracotta field.
const FRAG = `
precision mediump float;
uniform vec2 u_res;
uniform float u_time;
uniform vec2 u_mouse;
uniform float u_scroll;
uniform float u_dark;

float hash(vec2 p) {
  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash(i + vec2(0.0, 0.0)), hash(i + vec2(1.0, 0.0)), u.x),
    mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
    u.y
  );
}

float fbm(vec2 p) {
  float v = 0.0;
  float a = 0.5;
  for (int i = 0; i < 4; i++) {
    v += a * noise(p);
    p *= 2.03;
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
  float pull = exp(-dist * 3.1) * 0.14;
  p += normalize(p - m + vec2(0.0001)) * pull;

  float t = u_time * 0.055;
  vec2 q = p * 2.1 + vec2(t * 0.45, -u_scroll * 0.65);
  float field = fbm(q + fbm(q * 1.15 - vec2(0.0, t * 0.35)));

  // Delicate cartographic contour lines
  float contour = abs(fract(field * 10.5) - 0.5);
  float line = 1.0 - smoothstep(0.0, 0.032, contour);

  // Very soft terracotta warmth near pointer & upper-right graph quadrant
  float glow = exp(-dist * 2.4) * 0.055 + exp(-length(p - vec2(0.38 * aspect, 0.22)) * 1.9) * 0.038;

  vec3 bgLight = vec3(0.9725, 0.9686, 0.9490);    // #F8F7F2
  vec3 lineLight = vec3(0.86, 0.84, 0.79);
  vec3 accentLight = vec3(0.7255, 0.3098, 0.1961); // #B94F32

  vec3 bgDark = vec3(0.0980, 0.0980, 0.0902);      // #191917
  vec3 lineDark = vec3(0.24, 0.23, 0.21);
  vec3 accentDark = vec3(0.8980, 0.5412, 0.4078);  // #E58A68

  vec3 col = mix(bgLight, bgDark, u_dark);
  vec3 lCol = mix(lineLight, lineDark, u_dark);
  vec3 aCol = mix(accentLight, accentDark, u_dark);

  col = mix(col, lCol, line * (u_dark > 0.5 ? 0.52 : 0.48));
  col = mix(col, aCol, glow + line * exp(-dist * 2.6) * 0.14);

  // Subtle paper grain
  float grain = (hash(gl_FragCoord.xy + fract(u_time)) - 0.5) * 0.012;
  gl_FragColor = vec4(clamp(col + grain, 0.0, 1.0), 1.0);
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
    let isDark = document.documentElement.getAttribute("data-theme") === "dark" ? 1 : 0;
    let raf = 0;
    let running = !document.hidden;

    const resize = () => {
      // Render at capped resolution for whisper-quiet GPU/battery draw.
      const dpr = Math.min(window.devicePixelRatio || 1, 1.25);
      const w = Math.max(1, Math.floor(window.innerWidth * dpr * 0.75));
      const h = Math.max(1, Math.floor(window.innerHeight * dpr * 0.75));
      canvas.width = w;
      canvas.height = h;
      gl.viewport(0, 0, w, h);
    };

    const onMove = (e: PointerEvent) => {
      targetMouse.x = e.clientX / Math.max(1, window.innerWidth);
      targetMouse.y = e.clientY / Math.max(1, window.innerHeight);
    };
    const onScroll = () => {
      const max = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
      scrollNorm = Math.min(1, window.scrollY / max);
    };
    const onVis = () => {
      running = !document.hidden;
    };

    const themeObs = new MutationObserver(() => {
      isDark = document.documentElement.getAttribute("data-theme") === "dark" ? 1 : 0;
    });
    themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    window.addEventListener("resize", resize);
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("scroll", onScroll, { passive: true });
    document.addEventListener("visibilitychange", onVis);
    resize();
    onScroll();

    const t0 = performance.now();
    const render = (now: number) => {
      if (running) {
        mouse.x += (targetMouse.x - mouse.x) * 0.05;
        mouse.y += (targetMouse.y - mouse.y) * 0.05;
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
      window.removeEventListener("resize", resize);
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
      }}
    />
  );
}
