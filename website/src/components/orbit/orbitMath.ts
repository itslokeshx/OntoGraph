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
  const ox = ex * 1.09;
  const oy = ey * 0.91;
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
    1.03 +
    0.095 * Math.cos(u - 0.78) +
    0.058 * Math.cos(2.0 * (u - 0.62)) -
    0.045 * (1.0 - open);

  const hw = 0.22 + 0.27 * open;
  const th = 0.175 + 0.36 * hw;
  const twist = 0.5 * rel + Math.PI * 0.5;
  const cosT = Math.cos(twist);
  const sinT = Math.sin(twist);
  const cu = Math.cos(u);
  const su = Math.sin(u);
  const zc = 0.14 * Math.sin(rel) + 0.055 * Math.cos(2.0 * u - 0.8);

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

export const SIGNAL_PHI = 0.5;

export const RESTING_QUAT: Quat = quatNormalize(
  quatMultiply(
    quatFromAxisAngle(0, 1, 0, 0.16),
    quatMultiply(quatFromAxisAngle(1, 0, 0, 0.18), quatFromAxisAngle(0, 0, 1, 0.06))
  )
);
