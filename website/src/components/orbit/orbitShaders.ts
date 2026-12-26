const FLUID_CHUNK = `
uniform mat4 uModel;
uniform mat4 uProj;
uniform vec2 uViewport;
uniform vec2 uCenterPx;
uniform float uTime;
uniform float uFlow;
uniform float uScrollOpen;
uniform vec2 uPointerPx;
uniform float uPointerStrength;
uniform vec2 uHoverDir;
uniform vec2 uDragStretch;
uniform vec4 uPulses[3];

float wrapDistFluid(float a, float b) {
  return abs(fract(a - b + 0.5) - 0.5);
}

vec2 toScreenPx(vec3 p) {
  vec4 c = uProj * uModel * vec4(p, 1.0);
  vec2 ndc = c.xy / max(0.0001, c.w);
  return (ndc * 0.5 + 0.5) * uViewport;
}

vec3 fluidDisplace(
  vec3 pos,
  vec3 off,
  vec3 radial,
  vec3 nrm,
  float u,
  float phase,
  out float hoverOut,
  out float pulseOut,
  out vec2 screenDirOut
) {
  vec3 center = pos - off;
  float scrollWaveBoost = 1.0 + uScrollOpen * 0.4;
  float breathe =
    1.0 +
    uFlow *
      scrollWaveBoost *
      (0.052 * sin(u * 2.0 - uTime * 0.72) +
        0.032 * sin(u * 3.0 + uTime * 0.54 + phase * 1.45) +
        0.018 * cos(u * 5.0 - uTime * 0.46 + phase * 1.2));

  vec2 cPx = toScreenPx(center);
  float d = length(cPx - uPointerPx);
  float g = exp(-pow(d / 132.0, 2.0)) * uPointerStrength;
  float hWave = sin(d * 0.042 - uTime * 3.8 + phase * 0.9) * exp(-d / 190.0) * uPointerStrength;

  vec2 sDir = normalize(cPx - uCenterPx + vec2(0.0001, 0.0));
  float align = dot(sDir, uHoverDir);
  float opp = smoothstep(-0.1, -0.92, align) * uPointerStrength;
  float flank = (1.0 - abs(align)) * uPointerStrength;

  float loopT = fract(u / 6.2831853);
  float clickDisp = 0.0;
  float clickLight = 0.0;
  for (int i = 0; i < 3; i++) {
    vec4 pl = uPulses[i];
    if (pl.z > 0.001) {
      float travel = pl.y * 0.46;
      float dF = wrapDistFluid(loopT, fract(pl.x + travel));
      float dB = wrapDistFluid(loopT, fract(pl.x - travel));
      float env = exp(-pow(dF / 0.068, 2.0)) + exp(-pow(dB / 0.068, 2.0));
      float osc = cos(min(dF, dB) * 22.0 - pl.y * 8.2);
      clickDisp += env * osc * pl.z;
      clickLight += env * pl.z;
    }
  }

  float radialShift =
    uFlow * 0.02 * sin(u * 3.0 - uTime * 0.82 + phase * 0.8) +
    g * 0.165 -
    opp * 0.072 +
    flank * 0.032 +
    clickDisp * 0.068;

  float localSpread =
    breathe *
    (1.0 + uScrollOpen * 0.18) *
    (1.0 + g * 0.46 - opp * 0.16 + clickDisp * 0.24);

  float surfWave =
    uFlow * 0.018 * cos(u * 2.0 - uTime * 0.64 - phase * 1.35) +
    hWave * 0.026 +
    clickDisp * 0.02;

  vec3 p = center + off * localSpread + radial * radialShift + nrm * surfWave;
  p *= 1.0 + uPointerStrength * 0.03;

  hoverOut = g;
  pulseOut = clickLight;
  screenDirOut = sDir;
  return p;
}
`;

export const SHELL_VERT_GL2 = `#version 300 es
precision highp float;

layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNorm;
layout(location = 2) in vec2 aUv;
layout(location = 3) in vec3 aOff;
layout(location = 4) in vec3 aRadial;
${FLUID_CHUNK}
uniform float uAppearTwist;
uniform float uCenterZ;

out vec3 vWorldNorm;
out vec3 vViewDir;
out vec2 vUv;
out float vDepth;
out float vRelZ;
out float vHover;

void main() {
  float u = aUv.x * 6.2831853;
  float hover;
  float pulse;
  vec2 sDir;
  vec3 pos = fluidDisplace(aPos, aOff, aRadial, aNorm, u, 0.0, hover, pulse, sDir);
  pos.z += sin(u + uAppearTwist) * uAppearTwist * 0.1;

  vec4 mv = uModel * vec4(pos, 1.0);
  float stretchProj = dot(sDir, uDragStretch);
  mv.xy += uDragStretch * (0.042 + 0.055 * abs(stretchProj));
  gl_Position = uProj * mv;

  vWorldNorm = normalize(mat3(uModel) * aNorm);
  vViewDir = normalize(-mv.xyz);
  vUv = aUv;
  vRelZ = mv.z - uCenterZ;
  vDepth = clamp(0.5 - vRelZ * 0.46, 0.0, 1.0);
  vHover = hover;
}
`;

export const SHELL_FRAG_GL2 = `#version 300 es
precision highp float;

in vec3 vWorldNorm;
in vec3 vViewDir;
in vec2 vUv;
in float vDepth;
in float vRelZ;
in float vHover;

uniform float uOpacity;
uniform float uDepthPass;

out vec4 outColor;

void main() {
  if (uDepthPass < -0.5 && vRelZ >= 0.0) discard;
  if (uDepthPass > 0.5 && vRelZ < 0.0) discard;

  vec3 N = normalize(vWorldNorm);
  if (!gl_FrontFacing) N = -N;
  vec3 V = normalize(vViewDir);
  float ndv = abs(dot(N, V));
  float fresnel = pow(1.0 - ndv, 2.4);
  float edge = smoothstep(0.76, 1.0, abs(vUv.y));

  vec3 deepIndigo = vec3(0.085, 0.098, 0.24);
  vec3 shadowSlate = vec3(0.17, 0.21, 0.42);
  vec3 mutedBlue = vec3(0.42, 0.50, 0.82);

  vec3 col = mix(deepIndigo, shadowSlate, 0.48 + (1.0 - vDepth) * 0.36);
  col = mix(col, mutedBlue, fresnel * 0.36 + edge * 0.2);
  col *= 1.0 + vHover * 0.16;
  col *= mix(0.98, 0.48, vDepth);

  float alpha = (0.08 + fresnel * 0.095 + edge * 0.048) * uOpacity * mix(1.0, 0.62, vDepth);
  outColor = vec4(col, clamp(alpha, 0.0, 0.22));
}
`;

export const FILAMENT_VERT_GL2 = `#version 300 es
precision highp float;

layout(location = 0) in vec3 aOrbitPos;
layout(location = 1) in vec3 aOrbitTan;
layout(location = 2) in vec3 aOrbitNorm;
layout(location = 3) in vec3 aOff;
layout(location = 4) in vec3 aRadial;
layout(location = 5) in vec3 aMeta;
${FLUID_CHUNK}
uniform float uCenterHover;
uniform float uAppearFibers;
uniform float uAppearTwist;
uniform float uSignalU;
uniform float uSignalAlpha;
uniform float uLineScale;
uniform float uCenterZ;

out float vSide;
out float vDepth;
out float vRelZ;
out float vFresnel;
out float vRim;
out float vPrimary;
out float vHover;
out float vGolden;
out float vPulse;
out float vReveal;
out float vStrand;
out float vU;
out float vCenterGlow;

void main() {
  float t = aMeta.x;
  float vCoord = aMeta.y;
  float packedVal = aMeta.z;
  float side = packedVal >= 0.0 ? 1.0 : -1.0;
  float absPacked = abs(packedVal);
  float flags = floor(absPacked - 20.0 + 0.0001);
  float strandFrac = fract(absPacked) * 1000.0;
  float isPrimary = step(0.5, floor(flags * 0.125));

  float u = t * 12.5663706;
  float hover;
  float clickWave;
  vec2 sDir;
  vec3 pos = fluidDisplace(aOrbitPos, aOff, aRadial, aOrbitNorm, u, strandFrac, hover, clickWave, sDir);
  pos.z += sin(u + vCoord * 3.14159) * uAppearTwist * 0.12;

  vec4 mv = uModel * vec4(pos, 1.0);
  float stretchProj = dot(sDir, uDragStretch);
  vec2 dragShift = uDragStretch * (0.042 + 0.055 * abs(stretchProj));
  mv.xy += dragShift;

  vec4 mvNext = uModel * vec4(pos + aOrbitTan * 0.024, 1.0);
  mvNext.xy += dragShift;

  vec4 clip = uProj * mv;
  vec4 clipNext = uProj * mvNext;
  vec2 ndc = clip.xy / max(0.0001, clip.w);
  vec2 ndcNext = clipNext.xy / max(0.0001, clipNext.w);
  vec2 seg = (ndcNext - ndc) * uViewport;
  float segLen = length(seg);
  vec2 dir2d = segLen > 0.0001 ? seg / segLen : vec2(1.0, 0.0);
  vec2 perp2d = vec2(-dir2d.y, dir2d.x);

  vec3 N = normalize(mat3(uModel) * aOrbitNorm);
  vec3 V = normalize(-mv.xyz);
  float fresnel = pow(1.0 - abs(dot(N, V)), 1.85);
  float rim = smoothstep(0.62, 1.0, abs(vCoord));

  float sigDelta = fract(t - uSignalU);
  float headDist = sigDelta > 0.5 ? (1.0 - sigDelta) : sigDelta;
  float behind = fract(uSignalU - t);
  float headGlow = exp(-pow(headDist / 0.020, 2.0));
  float tailGlow = exp(-behind / 0.058) * smoothstep(0.0, 0.006, behind) * step(behind, 0.20);
  float sigSign = uSignalU < 0.5 ? 1.0 : -1.0;
  float vMatch = exp(-pow((vCoord * sigSign - 0.88) / 0.18, 2.0));
  float golden = (headGlow * 0.92 + tailGlow * 0.46) * vMatch * uSignalAlpha;

  float fiberReveal = smoothstep(strandFrac * 0.68, strandFrac * 0.68 + 0.32, uAppearFibers);
  float baseW = mix(0.95, 1.42, isPrimary) + rim * 0.28 + golden * 0.36 + clickWave * 0.32 + hover * 0.26;
  float halfWidthPx = max(1.02, baseW * uLineScale) * fiberReveal;

  vec2 offsetNdc = (perp2d * side * halfWidthPx / max(vec2(1.0), uViewport)) * 2.0;
  gl_Position = vec4((ndc + offsetNdc) * clip.w, clip.z, clip.w);

  vSide = side;
  vRelZ = mv.z - uCenterZ;
  vDepth = clamp(0.5 - vRelZ * 0.46, 0.0, 1.0);
  vFresnel = fresnel;
  vRim = rim;
  vPrimary = isPrimary;
  vHover = hover;
  vGolden = clamp(golden, 0.0, 0.95);
  vPulse = clamp(clickWave, 0.0, 0.95);
  vReveal = fiberReveal;
  vStrand = strandFrac;
  vU = t;
  vCenterGlow = uCenterHover * (1.0 - rim);
}
`;

export const FILAMENT_FRAG_GL2 = `#version 300 es
precision highp float;

in float vSide;
in float vDepth;
in float vRelZ;
in float vFresnel;
in float vRim;
in float vPrimary;
in float vHover;
in float vGolden;
in float vPulse;
in float vReveal;
in float vStrand;
in float vU;
in float vCenterGlow;

uniform float uOpacity;
uniform float uTime;
uniform float uDepthPass;

out vec4 outColor;

void main() {
  if (uDepthPass < -0.5 && vRelZ >= 0.0) discard;
  if (uDepthPass > 0.5 && vRelZ < 0.0) discard;

  float profile = exp(-pow(vSide * 1.65, 2.0));
  if (profile < 0.04 || vReveal < 0.01) discard;

  vec3 rearBlue = vec3(0.20, 0.25, 0.48);
  vec3 mutedBlue = vec3(0.45, 0.54, 0.85);
  vec3 mutedLavender = vec3(0.69, 0.73, 0.94);
  vec3 mutedSilver = vec3(0.85, 0.88, 0.97);
  vec3 restrainedAmber = vec3(0.96, 0.70, 0.36);
  vec3 amberCenter = vec3(0.99, 0.91, 0.74);

  float front = 1.0 - vDepth;
  float depthContrast = mix(0.42, 1.0, smoothstep(0.06, 0.94, front));
  float shimmer = 0.95 + 0.05 * sin(vStrand * 37.0 + vU * 12.566 + uTime * 0.35);

  vec3 col = mix(rearBlue, mutedBlue, 0.32 + front * 0.54);
  col = mix(col, mutedLavender, vPrimary * 0.38 + vRim * 0.26);
  col = mix(col, mutedSilver, vPrimary * front * (0.34 + vRim * 0.34));
  col *= depthContrast * shimmer;

  col += mutedSilver * (vHover * 0.22 + vCenterGlow * 0.16);

  float warm = clamp(vGolden + vPulse * 0.72, 0.0, 0.95);
  col = mix(col, restrainedAmber, clamp(warm * 0.86, 0.0, 0.92));
  col += amberCenter * smoothstep(0.50, 1.0, warm) * 0.26;

  float grazeDamp = 1.0 - vFresnel * 0.24;
  float depthAlpha = mix(0.50, 1.0, front);
  float alpha = mix(0.28, 0.66, vPrimary) * (0.58 + front * 0.38 + vRim * 0.22) * depthAlpha * grazeDamp * profile;
  alpha += (warm * 0.42 + vHover * 0.16 + vCenterGlow * 0.12) * profile;
  alpha *= vReveal * uOpacity;

  outColor = vec4(col, clamp(alpha, 0.0, 0.86));
}
`;

export const FLARE_VERT_GL2 = `#version 300 es
precision highp float;

layout(location = 0) in vec2 aQuad;

uniform mat4 uModel;
uniform mat4 uProj;
uniform vec3 uWorldPos;
uniform vec3 uWorldTan;
uniform vec2 uDragShift;
uniform vec2 uViewport;
uniform float uSizePx;

out vec2 vUv;

void main() {
  vec4 mv = uModel * vec4(uWorldPos, 1.0);
  mv.xy += uDragShift;
  vec4 mvT = uModel * vec4(uWorldPos + uWorldTan * 0.05, 1.0);
  mvT.xy += uDragShift;
  vec4 clip = uProj * mv;
  vec4 clipT = uProj * mvT;
  vec2 ndc = clip.xy / max(0.0001, clip.w);
  vec2 ndcT = clipT.xy / max(0.0001, clipT.w);
  vec2 dir = normalize((ndcT - ndc) * uViewport + vec2(0.0001, 0.0));
  vec2 perp = vec2(-dir.y, dir.x);
  vec2 pxOffset = dir * (aQuad.x * uSizePx * 1.65) + perp * (aQuad.y * uSizePx * 0.46);
  vec2 ndcOffset = (pxOffset / max(vec2(1.0), uViewport)) * 2.0;
  gl_Position = vec4((ndc + ndcOffset) * clip.w, clip.z - 0.002 * clip.w, clip.w);
  vUv = aQuad;
}
`;

export const FLARE_FRAG_GL2 = `#version 300 es
precision highp float;

in vec2 vUv;
uniform float uIntensity;

out vec4 outColor;

void main() {
  float r = length(vUv);
  if (r > 1.0) discard;
  float core = exp(-r * r * 52.0);
  float inner = exp(-r * r * 14.0);
  float halo = exp(-r * r * 4.4) * (1.0 - r);
  float streak = exp(-abs(vUv.y) * 18.0) * exp(-abs(vUv.x) * 2.4) * 0.52;

  vec3 amber = vec3(0.96, 0.70, 0.36);
  vec3 warmCore = vec3(0.99, 0.91, 0.74);
  vec3 col = amber * (halo * 0.22 + inner * 0.52 + streak * 0.62) + warmCore * (core * 0.88 + streak * 0.24);
  float a = clamp((core * 0.88 + inner * 0.40 + halo * 0.16 + streak * 0.44) * uIntensity, 0.0, 0.86);
  outColor = vec4(col * a, a);
}
`;
