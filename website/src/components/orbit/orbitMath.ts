export type Vec3 = [number, number, number];
export type Quat = [number, number, number, number];

export const TWO_PI = Math.PI * 2;
export const FOUR_PI = Math.PI * 4;
export const PINCH_ANGLE = -1.04;

export function quatIdentity(): Quat {
  return [0, 0, 0, 1];
}

export function quatNormalize(q: Quat): Quat {
  const len = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
  return [q[0] / len, q[1] / len, q[2] / len, q[3] / len];
}

export function quatFromAxisAngle(ax: number, ay: number, az: number, rad: number): Quat {
  const half = rad * 0.5;
  const s = Math.sin(half);
  const len = Math.hypot(ax, ay, az) || 1;
  return [(ax / len) * s, (ay / len) * s, (az / len) * s, Math.cos(half)];
}

export function quatMultiply(a: Quat, b: Quat): Quat {
  const ax = a[0], ay = a[1], az = a[2], aw = a[3];
  const bx = b[0], by = b[1], bz = b[2], bw = b[3];
  return [
    aw * bx + ax * bw + ay * bz - az * by,
    aw * by - ax * bz + ay * bw + az * bx,
    aw * bz + ax * by - ay * bx + az * bw,
    aw * bw - ax * bx - ay * by - az * bz,
  ];
}

export function quatSlerp(a: Quat, b: Quat, t: number): Quat {
  let bx = b[0], by = b[1], bz = b[2], bw = b[3];
  let dot = a[0] * bx + a[1] * by + a[2] * bz + a[3] * bw;
  if (dot < 0) {
    dot = -dot;
    bx = -bx;
    by = -by;
    bz = -bz;
    bw = -bw;
  }
  if (dot > 0.9995) {
    return quatNormalize([
      a[0] + t * (bx - a[0]),
      a[1] + t * (by - a[1]),
      a[2] + t * (bz - a[2]),
      a[3] + t * (bw - a[3]),
    ]);
  }
  const theta0 = Math.acos(Math.min(1, Math.max(-1, dot)));
  const theta = theta0 * t;
  const sinTheta = Math.sin(theta);
  const sinTheta0 = Math.sin(theta0);
  const s0 = Math.cos(theta) - (dot * sinTheta) / sinTheta0;
  const s1 = sinTheta / sinTheta0;
  return [
    s0 * a[0] + s1 * bx,
    s0 * a[1] + s1 * by,
    s0 * a[2] + s1 * bz,
    s0 * a[3] + s1 * bw,
  ];
}

export function mat4FromQuatScaleTranslate(
  q: Quat,
  sx: number,
  sy: number,
  sz: number,
  tx: number,
  ty: number,
  tz: number
): Float32Array {
  const x = q[0], y = q[1], z = q[2], w = q[3];
  const x2 = x + x, y2 = y + y, z2 = z + z;
  const xx = x * x2, xy = x * y2, xz = x * z2;
  const yy = y * y2, yz = y * z2, zz = z * z2;
  const wx = w * x2, wy = w * y2, wz = w * z2;

  return new Float32Array([
    (1 - (yy + zz)) * sx, (xy + wz) * sx, (xz - wy) * sx, 0,
    (xy - wz) * sy, (1 - (xx + zz)) * sy, (yz + wx) * sy, 0,
    (xz + wy) * sz, (yz - wx) * sz, (1 - (xx + yy)) * sz, 0,
    tx, ty, tz, 1,
  ]);
}

export function mat4Perspective(fovRad: number, aspect: number, near: number, far: number): Float32Array {
  const f = 1.0 / Math.tan(fovRad * 0.5);
  const nf = 1.0 / (near - far);
  return new Float32Array([
    f / aspect, 0, 0, 0,
    0, f, 0, 0,
    0, 0, (far + near) * nf, -1,
    0, 0, 2 * far * near * nf, 0,
  ]);
}

export function mat4Multiply(a: Float32Array, b: Float32Array): Float32Array {
  const out = new Float32Array(16);
  for (let col = 0; col < 4; col++) {
    const b0 = b[col * 4];
    const b1 = b[col * 4 + 1];
    const b2 = b[col * 4 + 2];
    const b3 = b[col * 4 + 3];
    out[col * 4] = a[0] * b0 + a[4] * b1 + a[8] * b2 + a[12] * b3;
    out[col * 4 + 1] = a[1] * b0 + a[5] * b1 + a[9] * b2 + a[13] * b3;
    out[col * 4 + 2] = a[2] * b0 + a[6] * b1 + a[10] * b2 + a[14] * b3;
    out[col * 4 + 3] = a[3] * b0 + a[7] * b1 + a[11] * b2 + a[15] * b3;
  }
  return out;
}

export function projectPoint(m: Float32Array, p: Vec3): [number, number, number] {
  const x = m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12];
  const y = m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13];
  const z = m[2] * p[0] + m[6] * p[1] + m[10] * p[2] + m[14];
  const w = m[3] * p[0] + m[7] * p[1] + m[11] * p[2] + m[15] || 1;
  return [x / w, y / w, z / w];
}

export function normalize3(v: Vec3): Vec3 {
  const len = Math.hypot(v[0], v[1], v[2]) || 1;
  return [v[0] / len, v[1] / len, v[2] / len];
}

export function cross3(a: Vec3, b: Vec3): Vec3 {
  return [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
}

const DIAG = 0.64;
const DIAG_C = Math.cos(DIAG);
const DIAG_S = Math.sin(DIAG);

function shapeTransform(x: number, y: number, z: number): Vec3 {
  const ex = x * DIAG_C + y * DIAG_S;
  const ey = -x * DIAG_S + y * DIAG_C;
  const ox = ex * 1.1;
  const oy = ey * 0.9;
  return [ox * DIAG_C - oy * DIAG_S, ox * DIAG_S + oy * DIAG_C, z];
}

interface OrbitBasis {
  c: Vec3;
  w: Vec3;
  n: Vec3;
  r: Vec3;
  hw: number;
  th: number;
}

function orbitBasis(u: number): OrbitBasis {
  const rel = u - PINCH_ANGLE;
  const sinHalf = Math.sin(rel * 0.5);
  const open = sinHalf * sinHalf;

  const rBase =
    0.98 +
    0.1 * Math.cos(u - 0.78) +
    0.062 * Math.cos(2.0 * (u - 0.62)) -
    0.055 * (1.0 - open);

  const hw = 0.135 + 0.235 * open;
  const th = 0.072 + 0.20 * hw;
  const twist = 0.5 * rel + Math.PI * 0.5;
  const cosT = Math.cos(twist);
  const sinT = Math.sin(twist);
  const cu = Math.cos(u);
  const su = Math.sin(u);
  const zc = 0.13 * Math.sin(rel) + 0.05 * Math.cos(2.0 * u - 0.8);

  return {
    c: [rBase * cu, rBase * su, zc],
    w: [cosT * cu, cosT * su, sinT],
    n: [-sinT * cu, -sinT * su, cosT],
    r: [cu, su, 0],
    hw,
    th,
  };
}

export function evaluateOrbitTube(u: number, phi: number): Vec3 {
  const b = orbitBasis(u);
  const a = b.hw * Math.cos(phi);
  const d = b.th * Math.sin(phi);
  return shapeTransform(
    b.c[0] + a * b.w[0] + d * b.n[0],
    b.c[1] + a * b.w[1] + d * b.n[1],
    b.c[2] + a * b.w[2] + d * b.n[2]
  );
}

export function evaluateOrbitPoint(u: number, v: number): Vec3 {
  const b = orbitBasis(u);
  const a = b.hw * v;
  return shapeTransform(b.c[0] + a * b.w[0], b.c[1] + a * b.w[1], b.c[2] + a * b.w[2]);
}

export function evaluateOrbitCenter(u: number): Vec3 {
  const b = orbitBasis(u);
  return shapeTransform(b.c[0], b.c[1], b.c[2]);
}

export function evaluateRadialDir(u: number): Vec3 {
  const b = orbitBasis(u);
  return normalize3(shapeTransform(b.r[0], b.r[1], b.r[2]));
}

export interface SurfaceFrame {
  pos: Vec3;
  tan: Vec3;
  norm: Vec3;
  off: Vec3;
  radial: Vec3;
}

export function evaluateTubeFrame(u: number, phi: number): SurfaceFrame {
  const eu = 0.004;
  const ep = 0.01;
  const p = evaluateOrbitTube(u, phi);
  const pu1 = evaluateOrbitTube(u + eu, phi);
  const pu0 = evaluateOrbitTube(u - eu, phi);
  const pp1 = evaluateOrbitTube(u, phi + ep);
  const pp0 = evaluateOrbitTube(u, phi - ep);
  const du: Vec3 = [pu1[0] - pu0[0], pu1[1] - pu0[1], pu1[2] - pu0[2]];
  const dp: Vec3 = [pp1[0] - pp0[0], pp1[1] - pp0[1], pp1[2] - pp0[2]];
  const c = evaluateOrbitCenter(u);
  return {
    pos: p,
    tan: normalize3(du),
    norm: normalize3(cross3(du, dp)),
    off: [p[0] - c[0], p[1] - c[1], p[2] - c[2]],
    radial: evaluateRadialDir(u),
  };
}

export function evaluateSheetFrame(u: number, v: number): SurfaceFrame {
  const eu = 0.004;
  const ev = 0.008;
  const p = evaluateOrbitPoint(u, v);
  const pu1 = evaluateOrbitPoint(u + eu, v);
  const pu0 = evaluateOrbitPoint(u - eu, v);
  const pv1 = evaluateOrbitPoint(u, v + ev);
  const pv0 = evaluateOrbitPoint(u, v - ev);
  const du: Vec3 = [pu1[0] - pu0[0], pu1[1] - pu0[1], pu1[2] - pu0[2]];
  const dv: Vec3 = [pv1[0] - pv0[0], pv1[1] - pv0[1], pv1[2] - pv0[2]];
  const c = evaluateOrbitCenter(u);
  return {
    pos: p,
    tan: normalize3(du),
    norm: normalize3(cross3(du, dv)),
    off: [p[0] - c[0], p[1] - c[1], p[2] - c[2]],
    radial: evaluateRadialDir(u),
  };
}

export const SIGNAL_PHI = 0.5;

export const RESTING_QUAT: Quat = quatNormalize(
  quatMultiply(
    quatFromAxisAngle(0, 1, 0, 0.16),
    quatMultiply(quatFromAxisAngle(1, 0, 0, 0.18), quatFromAxisAngle(0, 0, 1, 0.06))
  )
);

export interface GraphNodeDef {
  pos: Vec3;
  isTarget: boolean;
  onPath: boolean;
}

export const SECRET_GRAPH_NODES: GraphNodeDef[] = [
  { pos: [-1.18, 0.64, 0.08], isTarget: false, onPath: true },
  { pos: [-1.14, 0.06, -0.14], isTarget: false, onPath: false },
  { pos: [-1.06, -0.58, 0.06], isTarget: false, onPath: true },
  { pos: [-0.6, 0.88, -0.1], isTarget: false, onPath: false },
  { pos: [-0.52, 0.36, 0.22], isTarget: false, onPath: true },
  { pos: [-0.48, -0.24, 0.18], isTarget: false, onPath: true },
  { pos: [-0.44, -0.82, -0.14], isTarget: false, onPath: false },
  { pos: [-0.02, 0.72, 0.1], isTarget: false, onPath: false },
  { pos: [0.06, 0.18, 0.28], isTarget: false, onPath: true },
  { pos: [0.08, -0.4, 0.18], isTarget: false, onPath: true },
  { pos: [0.46, 0.82, -0.12], isTarget: false, onPath: false },
  { pos: [0.56, 0.34, 0.18], isTarget: false, onPath: true },
  { pos: [0.68, -0.16, 0.32], isTarget: true, onPath: true },
  { pos: [0.54, -0.72, -0.06], isTarget: false, onPath: false },
  { pos: [1.08, 0.56, -0.14], isTarget: false, onPath: false },
  { pos: [1.16, 0.06, 0.1], isTarget: false, onPath: true },
  { pos: [1.04, -0.52, 0.04], isTarget: false, onPath: false },
  { pos: [-0.06, -0.9, -0.18], isTarget: false, onPath: false },
];

export const SECRET_GRAPH_EDGES: Array<[number, number, boolean]> = [
  [0, 4, true],
  [4, 8, true],
  [8, 12, true],
  [2, 5, true],
  [5, 9, true],
  [9, 12, true],
  [4, 11, true],
  [11, 12, true],
  [12, 15, true],
  [0, 3, false],
  [3, 7, false],
  [7, 10, false],
  [10, 14, false],
  [1, 4, false],
  [1, 5, false],
  [2, 6, false],
  [6, 17, false],
  [17, 13, false],
  [13, 16, false],
  [7, 11, false],
  [11, 14, false],
  [9, 13, false],
  [13, 12, false],
  [15, 16, false],
];

export function evaluateSecretGraphPoint(
  t: number,
  strandIdx: number,
  totalStrands: number
): { pos: Vec3; tan: Vec3; onPath: boolean } {
  const edgeIdx = strandIdx % SECRET_GRAPH_EDGES.length;
  const copyIdx = Math.floor(strandIdx / SECRET_GRAPH_EDGES.length);
  const copies = Math.max(1, Math.ceil(totalStrands / SECRET_GRAPH_EDGES.length));
  const jitter = (copyIdx / Math.max(1, copies - 1) - 0.5) * 0.012;

  const [aIdx, bIdx, onPath] = SECRET_GRAPH_EDGES[edgeIdx];
  const a = SECRET_GRAPH_NODES[aIdx].pos;
  const b = SECRET_GRAPH_NODES[bIdx].pos;

  const bow = (edgeIdx % 2 === 0 ? 0.032 : -0.028) + jitter;
  const mid: Vec3 = [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5 + bow, (a[2] + b[2]) * 0.5 + 0.04];

  const evalQ = (s: number): Vec3 => {
    const k = 1 - s;
    return [
      k * k * a[0] + 2 * k * s * mid[0] + s * s * b[0],
      k * k * a[1] + 2 * k * s * mid[1] + s * s * b[1],
      k * k * a[2] + 2 * k * s * mid[2] + s * s * b[2],
    ];
  };

  const pos = evalQ(t);
  const p1 = evalQ(Math.min(1, t + 0.01));
  const p0 = evalQ(Math.max(0, t - 0.01));
  const tan = normalize3([p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]]);
  return { pos, tan, onPath };
}

function svgToOrbit(sx: number, sy: number, sz = 0): Vec3 {
  return [(sx - 14.0) * 0.115, (14.0 - sy) * 0.115, sz];
}

export const LOGO_NODE_CENTERS: Array<{ pos: Vec3; isSignal: boolean }> = [
  { pos: svgToOrbit(9.6, 17.6, 0.08), isSignal: false },
  { pos: svgToOrbit(13.8, 10.2, 0.1), isSignal: false },
  { pos: svgToOrbit(18.8, 16.4, 0.12), isSignal: true },
];

export function evaluateOfficialLogoPoint(
  t: number,
  strandFrac: number
): { pos: Vec3; tan: Vec3; isSignalNode: boolean } {
  const evalPart = (s: number): { pos: Vec3; isSignalNode: boolean } => {
    if (strandFrac < 0.62) {
      const f = strandFrac / 0.62;
      const radialOff = (f - 0.5) * 0.072;
      const zOff = (f - 0.5) * 0.03;
      const startAng = Math.atan2(14.0 - 9.2, 21.4 - 14.0);
      const endAng = Math.atan2(14.0 - 16.3, 22.8 - 14.0) + TWO_PI;
      const ang = startAng + (endAng - startAng) * s;
      const rad = 9.2 * 0.115 + radialOff;
      return { pos: [Math.cos(ang) * rad, Math.sin(ang) * rad, zOff], isSignalNode: false };
    }

    if (strandFrac < 0.74) {
      const f = (strandFrac - 0.62) / 0.12;
      const off = (f - 0.5) * 0.032;
      const pA = svgToOrbit(9.6, 17.6, 0.06);
      const pB = svgToOrbit(13.8, 10.2, 0.08);
      return {
        pos: [
          pA[0] + (pB[0] - pA[0]) * s + off * 0.85,
          pA[1] + (pB[1] - pA[1]) * s - off * 0.48,
          pA[2] + (pB[2] - pA[2]) * s,
        ],
        isSignalNode: false,
      };
    }

    if (strandFrac < 0.86) {
      const f = (strandFrac - 0.74) / 0.12;
      const off = (f - 0.5) * 0.032;
      const pB = svgToOrbit(13.8, 10.2, 0.08);
      const pC = svgToOrbit(18.8, 16.4, 0.1);
      return {
        pos: [
          pB[0] + (pC[0] - pB[0]) * s + off * 0.75,
          pB[1] + (pC[1] - pB[1]) * s + off * 0.62,
          pB[2] + (pC[2] - pB[2]) * s,
        ],
        isSignalNode: s > 0.76,
      };
    }

    if (strandFrac < 0.92) {
      const f = (strandFrac - 0.86) / 0.06;
      const off = (f - 0.5) * 0.022;
      const pA = svgToOrbit(9.6, 17.6, 0.02);
      const pC = svgToOrbit(18.8, 16.4, 0.06);
      return {
        pos: [pA[0] + (pC[0] - pA[0]) * s, pA[1] + (pC[1] - pA[1]) * s + off, pA[2] + (pC[2] - pA[2]) * s],
        isSignalNode: false,
      };
    }

    const nodeSel = (strandFrac - 0.92) / 0.08;
    const idx = nodeSel < 0.32 ? 0 : nodeSel < 0.64 ? 1 : 2;
    const node = LOGO_NODE_CENTERS[idx];
    const r = node.isSignal ? 0.18 : 0.135;
    const ringScale = 0.5 + 0.5 * ((nodeSel * 3) % 1);
    const ang = s * TWO_PI;
    return {
      pos: [node.pos[0] + Math.cos(ang) * r * ringScale, node.pos[1] + Math.sin(ang) * r * ringScale, node.pos[2]],
      isSignalNode: node.isSignal,
    };
  };

  const cur = evalPart(t);
  const nxt = evalPart(Math.min(1, t + 0.008));
  const prv = evalPart(Math.max(0, t - 0.008));
  const tan = normalize3([nxt.pos[0] - prv.pos[0], nxt.pos[1] - prv.pos[1], nxt.pos[2] - prv.pos[2]]);
  return { pos: cur.pos, tan, isSignalNode: cur.isSignalNode };
}

export function evaluateLogoPulsePoint(progress: number): Vec3 {
  const startAng = Math.atan2(14.0 - 9.2, 21.4 - 14.0);
  const endAng = Math.atan2(14.0 - 16.3, 22.8 - 14.0) + TWO_PI;
  const ang = startAng + (endAng - startAng) * Math.min(1, Math.max(0, progress));
  const rad = 9.2 * 0.115;
  return [Math.cos(ang) * rad, Math.sin(ang) * rad, 0.08];
}
