import {
  FOUR_PI,
  PINCH_ANGLE,
  RESTING_QUAT,
  SIGNAL_PHI,
  evaluateOrbitTube,
  mat4FromQuatScaleTranslate,
  mat4Multiply,
  mat4Perspective,
  projectPoint,
} from "./orbitMath";

interface PosterStrand {
  d: string;
  stroke: string;
  opacity: number;
  width: number;
}

function buildPosterGeometry(): {
  strands: PosterStrand[];
  signalX: number;
  signalY: number;
} {
  const size = 500;
  const camDist = 4.65;
  const fov = (34 * Math.PI) / 180;
  const halfH = camDist * Math.tan(fov * 0.5);
  const worldPerPx = (2 * halfH) / size;
  const scale = size * 0.342 * worldPerPx;

  const proj = mat4Perspective(fov, 1, 0.5, 24);
  const model = mat4FromQuatScaleTranslate(RESTING_QUAT, scale, scale, scale, 0, 0, -camDist);
  const mvp = mat4Multiply(proj, model);

  const toScreen = (p: [number, number, number]): [number, number, number] => {
    const [nx, ny, nz] = projectPoint(mvp, p);
    return [(nx * 0.5 + 0.5) * size, (0.5 - ny * 0.5) * size, nz];
  };

  const strandCount = 26;
  const samples = 96;
  const strands: PosterStrand[] = [];

  for (let s = 0; s < strandCount; s++) {
    const frac = (s + 0.5) / strandCount;
    const phi = frac * Math.PI;
    const rim = Math.abs(Math.cos(phi));
    let d = "";
    for (let k = 0; k <= samples; k++) {
      const u = (k / samples) * FOUR_PI;
      const [sx, sy] = toScreen(evaluateOrbitTube(u, phi));
      d += `${k === 0 ? "M" : "L"}${sx.toFixed(1)},${sy.toFixed(1)}`;
    }
    strands.push({
      d,
      stroke: rim > 0.72 ? "#ccd2f8" : rim > 0.35 ? "#9ea4ec" : "#6f80de",
      opacity: Number((0.18 + rim * 0.34).toFixed(2)),
      width: Number((0.68 + rim * 0.32).toFixed(2)),
    });
  }

  const sigPt = toScreen(evaluateOrbitTube(PINCH_ANGLE + Math.PI * 2, SIGNAL_PHI));
  return { strands, signalX: sigPt[0], signalY: sigPt[1] };
}

const POSTER_DATA = buildPosterGeometry();

export default function OrbitPosterSvg({ visible }: { visible: boolean }) {
  return (
    <svg
      viewBox="0 0 500 500"
      aria-hidden="true"
      style={{
        width: "100%",
        height: "100%",
        display: "block",
        opacity: visible ? 1 : 0,
        transition: "opacity 240ms cubic-bezier(0.22, 1, 0.36, 1)",
        pointerEvents: "none",
      }}
    >
      <defs>
        <radialGradient id="og-orbit-sig" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#fff0c7" stopOpacity="0.95" />
          <stop offset="32%" stopColor="#ffbd70" stopOpacity="0.72" />
          <stop offset="100%" stopColor="#ffbd70" stopOpacity="0" />
        </radialGradient>
      </defs>
      <g fill="none" strokeLinecap="round" strokeLinejoin="round">
        {POSTER_DATA.strands.map((st, idx) => (
          <path
            key={idx}
            d={st.d}
            stroke={st.stroke}
            strokeOpacity={st.opacity}
            strokeWidth={st.width}
          />
        ))}
      </g>
      <ellipse
        cx={POSTER_DATA.signalX}
        cy={POSTER_DATA.signalY}
        rx="22"
        ry="9"
        transform={`rotate(-18 ${POSTER_DATA.signalX.toFixed(1)} ${POSTER_DATA.signalY.toFixed(1)})`}
        fill="url(#og-orbit-sig)"
      />
      <circle cx={POSTER_DATA.signalX} cy={POSTER_DATA.signalY} r="2.8" fill="#fff0c7" />
    </svg>
  );
}
