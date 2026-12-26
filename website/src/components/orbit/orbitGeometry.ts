import {
  FOUR_PI,
  LOGO_NODE_CENTERS,
  SECRET_GRAPH_NODES,
  TWO_PI,
  evaluateOfficialLogoPoint,
  evaluateSecretGraphPoint,
  evaluateSheetFrame,
  evaluateTubeFrame,
} from "./orbitMath";

export type OrbitQuality = "high" | "medium" | "low";

export interface QualityProfile {
  strands: number;
  samplesPerLoop: number;
  shellU: number;
  shellV: number;
  maxDpr: number;
}

export const QUALITY_PROFILES: Record<OrbitQuality, QualityProfile> = {
  high: { strands: 72, samplesPerLoop: 220, shellU: 150, shellV: 14, maxDpr: 2.0 },
  medium: { strands: 54, samplesPerLoop: 180, shellU: 120, shellV: 12, maxDpr: 1.5 },
  low: { strands: 34, samplesPerLoop: 128, shellU: 88, shellV: 10, maxDpr: 1.25 },
};

export interface MeshData<I extends Uint16Array | Uint32Array> {
  vertices: Float32Array;
  indices: I;
  indexCount: number;
}

export interface BeaconData {
  vertices: Float32Array;
  count: number;
}

export const SHELL_STRIDE_FLOATS = 14;
export const FILAMENT_STRIDE_FLOATS = 30;
export const BEACON_STRIDE_FLOATS = 6;

export function buildShellGeometry(profile: QualityProfile): MeshData<Uint16Array> {
  const segU = profile.shellU;
  const segV = profile.shellV;
  const cols = segV + 1;
  const rows = segU + 1;

  const vertices = new Float32Array(rows * cols * SHELL_STRIDE_FLOATS);
  let ptr = 0;

  for (let iu = 0; iu <= segU; iu++) {
    const uNorm = iu / segU;
    const u = uNorm * TWO_PI;
    for (let iv = 0; iv <= segV; iv++) {
      const vNorm = (iv / segV) * 2.0 - 1.0;
      const f = evaluateSheetFrame(u, vNorm);
      vertices[ptr++] = f.pos[0];
      vertices[ptr++] = f.pos[1];
      vertices[ptr++] = f.pos[2];
      vertices[ptr++] = f.norm[0];
      vertices[ptr++] = f.norm[1];
      vertices[ptr++] = f.norm[2];
      vertices[ptr++] = uNorm;
      vertices[ptr++] = vNorm;
      vertices[ptr++] = f.off[0];
      vertices[ptr++] = f.off[1];
      vertices[ptr++] = f.off[2];
      vertices[ptr++] = f.radial[0];
      vertices[ptr++] = f.radial[1];
      vertices[ptr++] = f.radial[2];
    }
  }

  const indices = new Uint16Array(segU * segV * 6);
  let iPtr = 0;
  for (let iu = 0; iu < segU; iu++) {
    for (let iv = 0; iv < segV; iv++) {
      const a = iu * cols + iv;
      const b = (iu + 1) * cols + iv;
      const c = (iu + 1) * cols + (iv + 1);
      const d = iu * cols + (iv + 1);
      indices[iPtr++] = a;
      indices[iPtr++] = b;
      indices[iPtr++] = d;
      indices[iPtr++] = b;
      indices[iPtr++] = c;
      indices[iPtr++] = d;
    }
  }

  return { vertices, indices, indexCount: indices.length };
}

export function buildFilamentGeometry(profile: QualityProfile): MeshData<Uint32Array> {
  const strandCount = profile.strands;
  const samples = profile.samplesPerLoop;
  const vertsPerStrand = (samples + 1) * 2;
  const vertices = new Float32Array(strandCount * vertsPerStrand * FILAMENT_STRIDE_FLOATS);
  const indices = new Uint32Array(strandCount * samples * 6);

  let vPtr = 0;
  let iPtr = 0;

  for (let s = 0; s < strandCount; s++) {
    const strandFrac = (s + 0.5) / strandCount;
    const phi = strandFrac * Math.PI;
    const rimCoord = Math.cos(phi);
    const isPrimary = s % 2 === 0;
    const baseVertex = s * vertsPerStrand;

    for (let k = 0; k <= samples; k++) {
      const t = k / samples;
      const u = t * FOUR_PI;
      const f = evaluateTubeFrame(u, phi);
      const graph = evaluateSecretGraphPoint(t, s, strandCount);
      const logo = evaluateOfficialLogoPoint(t, strandFrac);

      const flags = (graph.onPath ? 2.0 : 0.0) + (logo.isSignalNode ? 4.0 : 0.0) + (isPrimary ? 8.0 : 0.0);
      const vCoord = rimCoord * (u > TWO_PI ? -1.0 : 1.0);

      for (let sideIdx = 0; sideIdx < 2; sideIdx++) {
        const side = sideIdx === 0 ? -1.0 : 1.0;
        vertices[vPtr++] = f.pos[0];
        vertices[vPtr++] = f.pos[1];
        vertices[vPtr++] = f.pos[2];
        vertices[vPtr++] = f.tan[0];
        vertices[vPtr++] = f.tan[1];
        vertices[vPtr++] = f.tan[2];
        vertices[vPtr++] = f.norm[0];
        vertices[vPtr++] = f.norm[1];
        vertices[vPtr++] = f.norm[2];
        vertices[vPtr++] = f.off[0];
        vertices[vPtr++] = f.off[1];
        vertices[vPtr++] = f.off[2];
        vertices[vPtr++] = f.radial[0];
        vertices[vPtr++] = f.radial[1];
        vertices[vPtr++] = f.radial[2];
        vertices[vPtr++] = graph.pos[0];
        vertices[vPtr++] = graph.pos[1];
        vertices[vPtr++] = graph.pos[2];
        vertices[vPtr++] = graph.tan[0];
        vertices[vPtr++] = graph.tan[1];
        vertices[vPtr++] = graph.tan[2];
        vertices[vPtr++] = logo.pos[0];
        vertices[vPtr++] = logo.pos[1];
        vertices[vPtr++] = logo.pos[2];
        vertices[vPtr++] = logo.tan[0];
        vertices[vPtr++] = logo.tan[1];
        vertices[vPtr++] = logo.tan[2];
        vertices[vPtr++] = t;
        vertices[vPtr++] = vCoord;
        vertices[vPtr++] = side * (20.0 + flags) + strandFrac * 0.001 * side;
      }

      if (k < samples) {
        const v00 = baseVertex + k * 2;
        indices[iPtr++] = v00;
        indices[iPtr++] = v00 + 2;
        indices[iPtr++] = v00 + 1;
        indices[iPtr++] = v00 + 2;
        indices[iPtr++] = v00 + 3;
        indices[iPtr++] = v00 + 1;
      }
    }
  }

  return { vertices, indices, indexCount: indices.length };
}

export function buildBeaconGeometry(): BeaconData {
  const total = SECRET_GRAPH_NODES.length + LOGO_NODE_CENTERS.length;
  const vertices = new Float32Array(total * BEACON_STRIDE_FLOATS);
  let ptr = 0;

  for (const n of SECRET_GRAPH_NODES) {
    vertices[ptr++] = n.pos[0];
    vertices[ptr++] = n.pos[1];
    vertices[ptr++] = n.pos[2];
    vertices[ptr++] = n.isTarget ? 1.0 : 0.0;
    vertices[ptr++] = n.onPath ? 1.0 : 0.0;
    vertices[ptr++] = 1.0;
  }

  for (const ln of LOGO_NODE_CENTERS) {
    vertices[ptr++] = ln.pos[0];
    vertices[ptr++] = ln.pos[1];
    vertices[ptr++] = ln.pos[2];
    vertices[ptr++] = ln.isSignal ? 1.0 : 0.0;
    vertices[ptr++] = 1.0;
    vertices[ptr++] = 3.0;
  }

  return { vertices, count: total };
}
