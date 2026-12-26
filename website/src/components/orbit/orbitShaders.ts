const FLUID_CHUNK = `
uniform mat4 uModel;
uniform mat4 uProj;
uniform vec2 uViewport;
uniform float uTime;
uniform float uFlow;
uniform float uScrollOpen;
uniform vec2 uPointerPx;
uniform float uPointerStrength;

vec2 toScreenPx(vec3 p) {
  vec4 c = uProj * uModel * vec4(p, 1.0);
  vec2 ndc = c.xy / max(0.0001, c.w);
  return (ndc * 0.5 + 0.5) * uViewport;
}

vec3 fluidDisplace(vec3 pos, vec3 off, vec3 radial, vec3 nrm, float u, float phase, out float hover) {
  vec3 center = pos - off;
  float breathe = 1.0 + uFlow * (0.07 * sin(u * 2.0 - uTime * 0.8) + 0.035 * sin(u * 5.0 + uTime * 0.65 + phase));
  vec2 cPx = toScreenPx(center);
  float d = length(cPx - uPointerPx);
  float g = exp(-pow(d / 120.0, 2.0)) * uPointerStrength;
  float ripple = sin(d * 0.07 - uTime * 5.0) * exp(-d / 160.0) * uPointerStrength;
  float swell = breathe * (1.0 + uScrollOpen * 0.38) * (1.0 + g * 0.9);
  float wave = uFlow * 0.011 * sin(u * 3.0 - uTime * 1.05 + phase * 6.2831);
  hover = g;
  vec3 p = center + off * swell + radial * (g * 0.11) + nrm * (wave + ripple * 0.02);
  p.xy *= 1.0 + uScrollOpen * 0.05;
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
  vec3 pos = fluidDisplace(aPos, aOff, aRadial, aNorm, u, 0.0, hover);
  pos.z += sin(u + uAppearTwist) * uAppearTwist * 0.12;

  vec4 mv = uModel * vec4(pos, 1.0);
  gl_Position = uProj * mv;

  vWorldNorm = normalize(mat3(uModel) * aNorm);
  vViewDir = normalize(-mv.xyz);
  vUv = aUv;
  vRelZ = mv.z - uCenterZ;
  vDepth = clamp(0.5 - vRelZ * 0.42, 0.0, 1.0);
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
  float edge = smoothstep(0.8, 1.0, abs(vUv.y));

  vec3 deepIndigo = vec3(0.09, 0.075, 0.22);
  vec3 shadowViolet = vec3(0.19, 0.15, 0.37);
  vec3 periwinkle = vec3(0.44, 0.5, 0.9);

  vec3 col = mix(deepIndigo, shadowViolet, 0.5 + (1.0 - vDepth) * 0.3);
  col = mix(col, periwinkle, fresnel * 0.35 + edge * 0.2);
  col *= 1.0 + vHover * 0.12;
  col *= mix(1.0, 0.6, vDepth);

  float alpha = (0.05 + fresnel * 0.08 + edge * 0.05) * uOpacity * mix(1.0, 0.7, vDepth);
  outColor = vec4(col, clamp(alpha, 0.0, 0.2));
}
`;

export const FILAMENT_VERT_GL2 = `#version 300 es
precision highp float;

layout(location = 0) in vec3 aOrbitPos;
layout(location = 1) in vec3 aOrbitTan;
layout(location = 2) in vec3 aOrbitNorm;
layout(location = 3) in vec3 aOff;
layout(location = 4) in vec3 aRadial;
layout(location = 5) in vec3 aGraphPos;
layout(location = 6) in vec3 aGraphTan;
layout(location = 7) in vec3 aLogoPos;
layout(location = 8) in vec3 aLogoTan;
layout(location = 9) in vec3 aMeta;
${FLUID_CHUNK}
uniform float uGraphMorph;
uniform float uGraphHighlight;
uniform float uLogoMorph;
uniform float uLogoWave;
uniform float uCenterHover;
uniform float uAppearFibers;
uniform float uAppearTwist;
uniform float uSignalU;
uniform float uSignalAlpha;
uniform vec4 uPulses[3];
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
out float vRelevance;
out float vStrand;
out float vU;
out float vLogoFlash;
out float vCenterGlow;

float wrapDist(float a, float b) {
  return abs(fract(a - b + 0.5) - 0.5);
}

void main() {
  float t = aMeta.x;
  float vCoord = aMeta.y;
  float packedVal = aMeta.z;
  float side = packedVal >= 0.0 ? 1.0 : -1.0;
  float absPacked = abs(packedVal);
  float flags = floor(absPacked - 20.0 + 0.0001);
  float strandFrac = fract(absPacked) * 1000.0;

  float isGraphPath = mod(floor(flags * 0.5), 2.0);
  float isLogoSig = mod(floor(flags * 0.25), 2.0);
  float isPrimary = step(0.5, floor(flags * 0.125));

  float u = t * 12.5663706;
  float morphOut = 1.0 - max(uGraphMorph, uLogoMorph);
  float hover;
  vec3 orbitPos = fluidDisplace(aOrbitPos, aOff, aRadial, aOrbitNorm, u, strandFrac, hover);
  hover *= morphOut;
  orbitPos.z += sin(u + vCoord * 3.14159) * uAppearTwist * 0.15;

  vec3 pos = orbitPos;
  vec3 tanDir = aOrbitTan;
  if (uGraphMorph > 0.001) {
    pos = mix(pos, aGraphPos, uGraphMorph);
    tanDir = normalize(mix(tanDir, aGraphTan, uGraphMorph));
  }
  if (uLogoMorph > 0.001) {
    pos = mix(pos, aLogoPos, uLogoMorph);
    tanDir = normalize(mix(tanDir, aLogoTan, uLogoMorph));
  }

  vec4 mv = uModel * vec4(pos, 1.0);
  vec4 mvNext = uModel * vec4(pos + tanDir * 0.024, 1.0);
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
  float fresnel = pow(1.0 - abs(dot(N, V)), 1.8);
  float rim = smoothstep(0.7, 1.0, abs(vCoord));

  float sigDelta = fract(t - uSignalU);
  float headDist = sigDelta > 0.5 ? (1.0 - sigDelta) : sigDelta;
  float behind = fract(uSignalU - t);
  float headGlow = exp(-pow(headDist / 0.014, 2.0));
  float tailGlow = exp(-behind / 0.04) * smoothstep(0.0, 0.005, behind) * step(behind, 0.16);
  float sigSign = uSignalU < 0.5 ? 1.0 : -1.0;
  float vMatch = exp(-pow((vCoord * sigSign - 0.88) / 0.18, 2.0));
  float orbitGolden = (headGlow * 1.1 + tailGlow * 0.55) * vMatch * uSignalAlpha;

  float graphGolden = isGraphPath * uGraphHighlight * (0.58 + 0.42 * exp(-pow((t - fract(uTime * 0.46)) / 0.18, 2.0)));
  float logoGolden = isLogoSig * uLogoMorph * 0.85;
  float golden = max(orbitGolden, max(graphGolden, logoGolden));

  float loopT = fract(t * 2.0);
  float pulseSum = 0.0;
  for (int i = 0; i < 3; i++) {
    vec4 pl = uPulses[i];
    if (pl.z > 0.001) {
      float travel = pl.y * 0.5;
      float dF = wrapDist(loopT, fract(pl.x + travel));
      float dB = wrapDist(loopT, fract(pl.x - travel));
      pulseSum += (exp(-pow(dF / 0.03, 2.0)) + exp(-pow(dB / 0.03, 2.0))) * pl.z;
    }
  }

  float logoWaveFlash = 0.0;
  if (uLogoWave > 0.001) {
    logoWaveFlash = exp(-pow(wrapDist(t, uLogoWave) / 0.055, 2.0));
  }

  float rel = 1.0;
  if (uGraphHighlight > 0.001) {
    rel = mix(1.0, isGraphPath > 0.5 ? 1.2 : 0.16, uGraphHighlight);
  }

  float fiberReveal = smoothstep(strandFrac * 0.68, strandFrac * 0.68 + 0.32, uAppearFibers);
  float baseW = mix(0.42, 0.62, isPrimary) + rim * 0.18 + golden * 0.38 + pulseSum * 0.4 + hover * 0.22 + uLogoMorph * 0.3;
  float halfWidthPx = max(0.5, baseW * uLineScale * 0.85) * fiberReveal;

  vec2 offsetNdc = (perp2d * side * halfWidthPx / max(vec2(1.0), uViewport)) * 2.0;
  gl_Position = vec4((ndc + offsetNdc) * clip.w, clip.z, clip.w);

  vSide = side;
  vRelZ = mv.z - uCenterZ;
  vDepth = clamp(0.5 - vRelZ * 0.44, 0.0, 1.0);
  vFresnel = fresnel;
  vRim = rim;
  vPrimary = isPrimary;
  vHover = hover;
  vGolden = clamp(golden, 0.0, 1.2);
  vPulse = clamp(pulseSum, 0.0, 1.2);
  vRelevance = rel * fiberReveal;
  vStrand = strandFrac;
  vU = t;
  vLogoFlash = logoWaveFlash;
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
in float vRelevance;
in float vStrand;
in float vU;
in float vLogoFlash;
in float vCenterGlow;

uniform float uOpacity;
uniform float uTime;
uniform float uLogoMorph;
uniform float uDepthPass;

out vec4 outColor;

void main() {
  if (uDepthPass < -0.5 && vRelZ >= 0.0) discard;
  if (uDepthPass > 0.5 && vRelZ < 0.0) discard;

  float profile = exp(-pow(vSide * 2.4, 2.0));
  if (profile < 0.03 || vRelevance < 0.01) discard;

  vec3 deepViolet = vec3(0.2, 0.19, 0.46);
  vec3 periwinkle = vec3(0.47, 0.55, 0.96);
  vec3 lavender = vec3(0.66, 0.67, 0.98);
  vec3 silver = vec3(0.8, 0.83, 0.98);
  vec3 signalAmber = vec3(1.0, 0.741, 0.439);
  vec3 signalCore = vec3(1.0, 0.941, 0.78);

  float front = 1.0 - vDepth;
  float shimmer = 0.92 + 0.08 * sin(vStrand * 43.0 + vU * 18.85 + uTime * 0.4);

  vec3 col = mix(deepViolet, periwinkle, 0.3 + front * 0.45);
  col = mix(col, lavender, vPrimary * 0.3 + vRim * 0.3);
  col = mix(col, silver, vPrimary * vRim * 0.35 + uLogoMorph * 0.3);
  col *= shimmer;
  col += lavender * (vHover * 0.18 + vCenterGlow * 0.2);
  col += silver * vLogoFlash * 0.4;

  float warm = clamp(vGolden + vPulse * 0.9, 0.0, 1.2);
  col = mix(col, signalAmber, clamp(warm * 0.85, 0.0, 0.95));
  col += signalCore * smoothstep(0.6, 1.2, warm) * 0.4;

  float grazeDamp = 1.0 - vFresnel * 0.48;
  float alpha = mix(0.16, 0.54, vPrimary) * (0.44 + front * 0.5 + vRim * 0.24) * grazeDamp * profile;
  alpha += (warm * 0.44 + vHover * 0.14 + vCenterGlow * 0.14 + vLogoFlash * 0.34) * profile;
  alpha *= vRelevance * uOpacity;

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
uniform vec2 uViewport;
uniform float uSizePx;

out vec2 vUv;

void main() {
  vec4 mv = uModel * vec4(uWorldPos, 1.0);
  vec4 mvT = uModel * vec4(uWorldPos + uWorldTan * 0.05, 1.0);
  vec4 clip = uProj * mv;
  vec4 clipT = uProj * mvT;
  vec2 ndc = clip.xy / max(0.0001, clip.w);
  vec2 ndcT = clipT.xy / max(0.0001, clipT.w);
  vec2 dir = normalize((ndcT - ndc) * uViewport + vec2(0.0001, 0.0));
  vec2 perp = vec2(-dir.y, dir.x);
  vec2 pxOffset = dir * (aQuad.x * uSizePx * 1.7) + perp * (aQuad.y * uSizePx * 0.7);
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
  float core = exp(-r * r * 70.0);
  float inner = exp(-r * r * 16.0);
  float halo = exp(-r * r * 4.0) * (1.0 - r);
  float streak = exp(-abs(vUv.y) * 26.0) * exp(-abs(vUv.x) * 2.6) * 0.7;

  vec3 signalAmber = vec3(1.0, 0.741, 0.439);
  vec3 signalCore = vec3(1.0, 0.941, 0.78);
  vec3 col = signalAmber * (halo * 0.4 + inner * 0.75 + streak * 0.7) + signalCore * (core * 1.2 + streak * 0.3);
  float a = clamp((core + inner * 0.55 + halo * 0.25 + streak * 0.5) * uIntensity, 0.0, 1.0);
  outColor = vec4(col * a, a);
}
`;

export const BEACON_VERT_GL2 = `#version 300 es
precision highp float;

layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aInfo;

uniform mat4 uModel;
uniform mat4 uProj;
uniform float uDpr;
uniform float uGraphReveal;
uniform float uGraphHighlight;
uniform float uLogoMorph;

out float vIsTarget;
out float vAlpha;

void main() {
  float isTarget = aInfo.x;
  float onPath = aInfo.y;
  float modeTag = aInfo.z;
  float alpha;
  float ptSize;
  if (modeTag < 1.5) {
    alpha = uGraphReveal * mix(1.0, onPath > 0.5 ? 1.0 : 0.24, uGraphHighlight);
    ptSize = isTarget > 0.5 ? mix(11.0, 20.0, uGraphHighlight) : (onPath > 0.5 ? 10.0 : 7.0);
  } else {
    alpha = smoothstep(0.45, 0.9, uLogoMorph);
    ptSize = isTarget > 0.5 ? 16.0 : 11.0;
  }
  gl_Position = uProj * uModel * vec4(aPos, 1.0);
  gl_PointSize = ptSize * uDpr;
  vIsTarget = isTarget;
  vAlpha = alpha;
}
`;

export const BEACON_FRAG_GL2 = `#version 300 es
precision highp float;

in float vIsTarget;
in float vAlpha;

out vec4 outColor;

void main() {
  if (vAlpha < 0.01) discard;
  vec2 c = gl_PointCoord * 2.0 - 1.0;
  float r = length(c);
  if (r > 1.0) discard;
  float core = exp(-r * r * 18.0);
  float ring = exp(-pow((r - 0.52) / 0.14, 2.0)) * 0.4;
  float halo = exp(-r * r * 3.4) * (1.0 - r);
  vec3 cool = vec3(0.72, 0.77, 0.98);
  vec3 gold = vec3(1.0, 0.74, 0.44);
  vec3 col = mix(cool, gold, vIsTarget) * (halo * 0.7 + core * 0.8 + ring);
  float a = clamp((core + ring * 0.6 + halo * 0.5) * vAlpha, 0.0, 0.9);
  outColor = vec4(col * a, a);
}
`;
