import { FOUR_PI, TWO_PI, evaluateTubeFrame } from "./orbitMath";

export type OrbitQuality = "high" | "medium" | "low";

export interface QualityProfile {
  strands: number;
  samplesPerLoop: number;
  shellU: number;
  shellV: number;
  maxDpr: number;
}

export const QUALITY_PROFILES: Record<OrbitQuality, QualityProfile> = {
  high: { strands: 64, samplesPerLoop: 210, shellU: 136, shellV: 20, maxDpr: 2.0 },
  medium: { strands: 52, samplesPerLoop: 176, shellU: 112, shellV: 16, maxDpr: 1.5 },
  low: { strands: 36, samplesPerLoop: 132, shellU: 84, shellV: 12, maxDpr: 1.25 },
};

export interface MeshData<I extends Uint16Array | Uint32Array> {
  vertices: Float32Array;
  indices: I;
  indexCount: number;
}

export const SHELL_STRIDE_FLOATS = 14;
export const FILAMENT_STRIDE_FLOATS = 18;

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
      const vFrac = iv / segV;
      const phi = vFrac * TWO_PI;
      const f = evaluateTubeFrame(u, phi);
      vertices[ptr++] = f.pos[0];
      vertices[ptr++] = f.pos[1];
      vertices[ptr++] = f.pos[2];
      vertices[ptr++] = f.norm[0];
      vertices[ptr++] = f.norm[1];
      vertices[ptr++] = f.norm[2];
      vertices[ptr++] = uNorm;
      vertices[ptr++] = Math.cos(phi);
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
      const flags = isPrimary ? 8.0 : 0.0;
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
