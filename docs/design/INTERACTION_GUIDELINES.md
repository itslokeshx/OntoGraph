# OntoGraph Interaction, Motion & Accessibility Guidelines

Derived from `jakubkrehel/skills` (`better-motion`, `better-accessibility`), `Nutlope/hallmark`, `oso95/scroll-world`, and `JCodesMore/ai-website-cloner-template`.

---

## 1. Core Motion Philosophy

- **Ask "should it move?" first.** Keystrokes, table row hovers, and documentation swaps change **instantly** (or `<= 150ms` opacity/color).
- **Transitions & springs, never fixed keyframes for interactive state.** Users can interrupt or reverse mid-flight cleanly.
- **Never animate** `width`, `height`, `top`, `left`, or `transition: all`. Use `transform`, `opacity`, and (sparingly) `clip-path` / `filter: blur`.
- **Every motion change has a static cue** (color, icon, label, or underline). Motion is never the only signal.

---

## 2. Exact Timing, Easing & Spring Tokens

| Interaction | Duration / Spring | Easing | Scale / Distance |
| --- | --- | --- | --- |
| Button press feedback | `150ms` | `ease-out` | `scale(0.96)` (disabled buttons never scale) |
| Hover color / border | `150ms` | `ease-out` | opacity / background only |
| Tooltips / small popovers | `150ms` enter, `100ms` exit | `ease-out` | `scale(0.97→1)`, `translateY(4px)` |
| Copy → Copied icon swap | `duration: 0.3, bounce: 0` (CSS fallback `300ms cubic-bezier(0.2, 0, 0, 1)`) | spring | `scale 0.25→1`, `opacity 0→1`, `blur 4px→0px` |
| Active tab indicator (OS/editor/budget) | `duration: 0.4, bounce: 0` | spring (`layoutId` unique per strip!) | horizontal slide only |
| Dropdown / menu | `250ms` enter, `150ms` exit | `ease-out` | `scale(0.96→1)`, `transform-origin` toward trigger |
| Drawer / inspection panel | `duration: 0.45, bounce: 0` (CSS `350ms ease-out`) | spring | slide from owning edge |
| Section entrance (infrequent, once) | `300ms` + `100ms` stagger (max 3 chunks) | `ease-out` | `opacity 0→1`, `translateY(12px→0)`, `blur(4px→0)` |
| Text / state swap inside panels | `150ms` exit / `200ms` enter | `ease-out` | `initial={false}` on `AnimatePresence`, `4px` shift |
| Theme toggle | `200ms` | `ease-out` | color/background variables only (no flash via inline `<head>` script) |

---

## 3. Hero Interactive 3D Dependency Graph

Signature scientific-illustration visualization rendered on **Canvas 2D with custom 3D perspective projection** (zero Three.js bundle bloat, crisp HiDPI `devicePixelRatio` lines, instant paint, **zero WebGL requirement**), backed by a **static inline SVG fallback** for no-JS environments.

- **Visual craft:** Thin ink/border edges, warm terracotta (`--accent`) active/traversal edges, crisp circle nodes sized modestly by degree, clean mono node labels on hover/focus/select only. Zero glowing orbs or random particle fields.
- **Interactions:**
  - Drag (pointer/touch) to rotate smoothly with gentle velocity damping.
  - Hover to highlight connected 1-hop edges and node role.
  - Click / Enter to select a node and inspect its file kind, symbol, and incoming/outgoing edges in a quiet caption panel.
  - Subtle idle drift (`<= 0.08 rad/s`, pauses immediately on user interaction).
  - Visible **Pause / Resume** button (WCAG `2.2.2` for motion > 5s) + **Reset view** button.
  - **Keyboard-accessible alternative** (WCAG `2.5.7`): Arrow keys rotate, `Tab` cycles selectable nodes in a synchronized accessible node list, `Enter`/`Space` selects, `R` resets.
- **Performance & safety:**
  - `IntersectionObserver` **pauses** the `requestAnimationFrame` loop whenever the hero scrolls out of viewport.
  - Under `prefers-reduced-motion: reduce`, renders at an optimal static isometric angle with zero idle rotation; dragging/keyboard still updates frames instantaneously.
  - Capped DPR (`<= 2`) and clean resize throttling via `ResizeObserver`.

---

## 4. Accessibility Checklist (WCAG 2.2 AA)

- **Native HTML first:** `<button>` for actions, `<a href>` for links, semantic `<header>`, `<nav>`, `<main>`, `<section>`, `<footer>`, native `<dialog>` for modals/drawers.
- **Visible `:focus-visible`:** Instant `2px solid var(--focus-ring)` with `outline-offset: 2px`; never `outline: none` without replacement. Sticky header uses `scroll-padding-top` so focused targets never hide beneath it (`2.4.11`).
- **Hit areas:** Minimum `24×24px` AA; target `40×40px` desktop / `44×44px` touch on buttons, tabs, copy icons, and theme toggle (`2.5.8`).
- **Live announcements:** Copy confirmation uses `aria-live="polite"`; playground task switch announces selected task and result count.
- **Reduced motion:** All movement, scale transitions, and blur wraps inside `@media (prefers-reduced-motion: no-preference)`.
- **Theme persistence:** Respect `prefers-color-scheme` on first load, store manual toggle in `localStorage` inside an inline blocking `<head>` script to eliminate light/dark flash.
- **Zero dark patterns:** No cookie banners (zero analytics/tracking cookies by default), no autoplay audio/video, no scroll hijacking, no content hidden behind JS-only reveals.

---

## 5. Responsive Viewport QA Matrix

Every page verified visually and structurally across **both light and dark themes** in DX7:

| Width | Class | Key Layout Checks |
| ---: | --- | --- |
| `320px` | Small mobile | Zero horizontal overflow, readable hero, installer tabs wrap cleanly, copy command scrollable inside `<pre>`. |
| `375px` / `390px` | Standard mobile | Touch hit areas `>= 44px`, graph stacks below hero CTA cleanly. |
| `768px` | Tablet portrait | Two-column compatibility strip; readable 66ch docs column. |
| `1024px` | Tablet landscape | Desktop nav or clean collapsed trigger; side-by-side playground fits without clipping. |
| **`1366×768`** | **Priority laptop** | Headline, 1-sentence copy, CTA, install command, and graph focal core visible above the fold. |
| `1440px` | Standard desktop | Balanced negative space, crisp schematic density. |
| `1920px` / `2560px` | Wide / ultrawide | Container stays capped at `1200px`; gutters grow cleanly, never stretching prose or grids. |

Quality gates (DX7): Lighthouse `>= 95` (Performance, Accessibility, Best Practices, SEO), `CLS < 0.1`, `LCP < 2.5s`, zero console errors, zero broken links, visual screenshot compare/repair loop (`ai-website-cloner-template`).
