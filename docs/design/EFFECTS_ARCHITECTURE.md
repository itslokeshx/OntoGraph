# Website Visual Effects & Motion Architecture (20-Library Efficiency Matrix)

The OntoGraph website targets an **editorial Anthropic/Claude-grade aesthetic** (`#F8F7F2` / `#191917`, `Newsreader`, `IBM Plex Sans`, `IBM Plex Mono`, restrained terracotta `#B94F32` / `#E58A68`) with rich mouse-move, scroll-linked, and WebGL 3D interactivity **without** bundling redundant multi-megabyte rendering engines that crash WebGL context limits or destroy mobile performance.

| # | Technology / Pattern | Status in `website/` | Engineering Rationale |
| ---: | --- | --- | --- |
| 1 | **Three.js** | **Installed & Active** (`ThreeHeroGraph.tsx`) | Powers the interactive 3D ontology constellation (orbital rings, raycast hover/click, flowing accent signal packets, arrow-key fallback). Code-split to the landing hero only. |
| 2 | **OGL** | Not bundled | Overlaps directly with raw WebGL (`AmbientShader.tsx`) + Three.js; omitted to avoid duplicate shader runtimes. |
| 3 | **GSAP (`ScrollTrigger`)** | **Installed & Active** (`SmoothScroll.tsx`, `ScrollChoreography.tsx`) | Drives calm staggered hero entrance and once-only scroll-triggered section reveals (zero scroll hijacking; disabled under `prefers-reduced-motion`). |
| 4 | **React Bits** | **Implemented natively** (`SpotlightCard.tsx`, `CopyButton.tsx`) | Clean cursor-tracking spotlight & icon-swap patterns implemented directly on CSS design tokens with zero extra dependency weight. |
| 5 | **Rive** | Not bundled | Best suited for designer-authored `.riv` character/state-machine files; no `.riv` assets exist yet. |
| 6 | **Aceternity UI** | **Implemented natively** (`SpotlightCard.tsx`) | Warm radial border/surface sheen tuned to editorial paper/charcoal rather than neon purple gradients. |
| 7 | **Motion (`motion/react`)** | **Installed & Active** (`ScrollProgress.tsx`, micro-interactions) | Powers the spring-smoothed `2px` scroll progress hairline and future `layoutId` shared-element swaps. |
| 8 | **Magic UI** | **Implemented natively** (`SpotlightCard.tsx`, flowing graph pulses) | Subtle cursor illumination and directional signal flow without flashy marquee/beam clutter. |
| 9 | **React Three Fiber** | Not bundled | Adds reconciler overhead over direct Three.js for a single 11-node hero graph; vanilla Three.js inside a clean React `useEffect` yields smaller bundles and strict lifecycle cleanup. |
| 10 | **shadcn/ui** | **Tokenized equivalent** (`og-btn`, `og-panel`, `DocsSearch`, native `<details>`) | Accessible Radix-style semantics built with native HTML elements (`button`, `role="tab"`, `details`, `aria-live`) matching `DESIGN_SYSTEM.md`. |
| 11 | **Lenis** | **Installed & Active** (`SmoothScroll.tsx`) | Silky inertial wheel scrolling synchronized with `GSAP ScrollTrigger`, skipping `<pre>`/`<code>` blocks and disabled automatically under `prefers-reduced-motion`. |
| 12 | **PixiJS** | Not bundled | Heavy 2D WebGL sprite engine; Canvas 2D (`HeroGraph.tsx` fallback) + SVG handle 2D graphics cleanly in `< 5 kB`. |
| 13 | **Lottie** | Not bundled | No exported `.json` After Effects animations exist; SVG/GLSL/Three.js cover every animation natively. |
| 14 | **p5.js** | Not bundled | Creative-coding runtime (`~300 kB+` min) redundant with our custom GLSL shader and Three.js scene. |
| 15 | **WebGL** | **Active** (`AmbientShader.tsx` + `ThreeHeroGraph.tsx`) | Two lightweight contexts total (well below browser caps), capped DPR, paused off-viewport / hidden tabs, graceful fallback to Canvas 2D / SVG. |
| 16 | **Babylon.js** | Not bundled | Massive full game engine (`> 1 MB+` gzip) wholly redundant with Three.js for a clean code-dependency graph. |
| 17 | **GLSL Shaders** | **Active** (`AmbientShader.tsx`) | Custom 4-octave FBM topographic contour fragment shader warping delicately toward pointer coordinates and scroll depth in both light and dark themes. |
| 18 | **Anime.js** | Not bundled | Overlaps directly with GSAP + Motion; keeping 2 animation libraries (GSAP scroll + Motion springs) prevents competing tickers. |
| 19 | **Theatre.js** | Not bundled | Studio timeline editor unnecessary for code-driven subtle landing motion; adds large runtime overhead. |
| 20 | **Spline** | Not bundled | Requires proprietary hosted/exported `.splinecode` assets; would slow LCP and violate zero-external-dependency static craft. |

## Performance & Accessibility Guarantees
- **Graceful fallback:** If WebGL is unavailable, `AmbientShader` silently skips and `ThreeHeroGraph` mounts our Canvas 2D `HeroGraph` (which includes a static inline `<svg>` fallback without JS).
- **Theme sync:** `MutationObserver` on `document.documentElement[data-theme]` updates both WebGL shaders and Three.js materials live with zero reload.
- **Battery & motion safety:** `AmbientShader` renders at `0.75×` capped DPR and pauses on `document.hidden`; `ThreeHeroGraph` pauses off-viewport via `IntersectionObserver` and exposes a visible **Pause / Resume** button (WCAG `2.2.2`) + keyboard arrow rotation (WCAG `2.5.7`). Both respect `prefers-reduced-motion: reduce`.
