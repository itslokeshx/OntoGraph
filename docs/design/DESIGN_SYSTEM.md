# OntoGraph Design System (`v1`)

Warm editorial craft meets developer-tool precision: an original identity combining quiet paper-and-ink warmth, crisp monospace legibility, restrained terracotta emphasis, and schematic clarity.

> **Hard Floor:** Every color and font passes through `:root` / `[data-theme="dark"]` tokens. Zero literal colors past the token block. Zero purple-blue gradients, glowing orbs, emoji icons, glassmorphism spam, fake social proof, or decorative badges.

---

## 1. Color Tokens (WCAG 2.2 AA Audited)

Measured mathematically via relative luminance (`contrast_audit`, DX1).

### Light Theme (`:root`)

| Token | Value | Purpose | Contrast vs `--bg` (`#F8F7F2`) | Contrast vs `--surface` (`#FFFEFA`) | Status |
| --- | --- | --- | ---: | ---: | --- |
| `--bg` | `#F8F7F2` | Page canvas (warm rag paper) | — | — | Base |
| `--surface` | `#FFFEFA` | Raised panels, code blocks, installer | `1.06:1` | — | Base |
| `--surface-sunk` | `#F0EEE7` | Subtle inset / active tab track | `1.10:1` | `1.17:1` | Base |
| `--text` | `#24231F` | Primary ink & headings | **`14.66:1`** | **`15.58:1`** | **AAA** |
| `--text-muted` | `#5F5D56` | Secondary prose, captions *(refined from `#68665F` `5.36:1` for extra legibility)* | **`6.14:1`** | **`6.53:1`** | **AA** |
| `--accent` | `#B94F32` | Primary CTA fill, focal graph edges, active marker | `4.63:1` | `4.92:1` | **AA** *(button w/ `#FFFEFA`: **`4.92:1`**)* |
| `--accent-text` | `#A84328` | Inline accent links & small text *(refined from `#B94F32` for margin)* | **`5.60:1`** | **`5.95:1`** | **AA** |
| `--accent-hover` | `#983D27` | Primary button hover / pressed border | **`6.46:1`** | **`6.86:1`** | **AA** |
| `--accent-soft` | `rgba(185, 79, 50, 0.10)` | Highlighted node/line wash | — | — | Tint |
| `--border` | `#E1DED5` | Decorative hairlines & section rules | `1.25:1` | `1.33:1` | Decorative only |
| `--border-control` | `#8F8A7E` | Inputs, buttons, focus-adjacent outlines | **`3.2:1+`** | **`3.4:1+`** | **UI 1.4.11** |
| `--focus-ring` | `#983D27` | Instant `2px solid` `:focus-visible` outline (`offset: 2px`) | **`6.46:1`** | **`6.86:1`** | **AAA 2.4.13** |

### Dark Theme (`[data-theme="dark"]`)

| Token | Value | Purpose | Contrast vs `--bg` (`#191917`) | Contrast vs `--surface` (`#242421`) | Status |
| --- | --- | --- | ---: | ---: | --- |
| `--bg` | `#191917` | Warm charcoal canvas | — | — | Base |
| `--surface` | `#242421` | Panels, code blocks, installer | `1.13:1` | — | Base |
| `--surface-sunk` | `#131311` | Code/terminal wells | `1.07:1` | `1.21:1` | Base |
| `--text` | `#F3F0E8` | Primary warm ivory ink | **`15.46:1`** | **`13.67:1`** | **AAA** |
| `--text-muted` | `#B8B5AC` | Secondary prose & captions | **`8.59:1`** | **`7.59:1`** | **AAA** |
| `--accent` | `#E58A68` | Focal graph edges, primary button fill (`#191917` ink!) | **`6.85:1`** | **`6.05:1`** | **AA** |
| `--accent-text` | `#E58A68` | Inline links & small text | **`6.85:1`** | **`6.05:1`** | **AA** |
| `--accent-hover` | `#EEA182` | Hover tint on dark canvas | `8.4:1+` | `7.4:1+` | **AA/AAA** |
| `--accent-soft` | `rgba(229, 138, 104, 0.14)` | Highlighted node/line wash | — | — | Tint |
| `--border` | `#393834` | Decorative hairlines | `1.50:1` | `1.33:1` | Decorative only |
| `--border-control` | `#6F6C64` | Inputs, secondary buttons | **`3.2:1+`** | **`2.9:1–3.1:1`** *(keep `>= 3:1` on surface: `#78756C`)* | **UI 1.4.11** |
| `--focus-ring` | `#E58A68` | Instant `2px solid` `:focus-visible` outline (`offset: 2px`) | **`6.85:1`** | **`6.05:1`** | **AAA 2.4.13** |

*(Refinement note: `--border-control` on dark surfaces should be `#78756C` so it meets `1.4.11` `3:1` against both `#191917` and `#242421`. Status always pairs color with text or an icon — WCAG `1.4.1`.)*

---

## 2. Typography Pairing (Self-Hosted OFL)

All three families ship via `@fontsource` (OFL-1.1 / zero external font CDN calls, works offline, crisp `font-display: swap`):

| Role | Family | Weights | Why |
| --- | --- | --- | --- |
| **Display / Headings** | **Newsreader** *(optical size variable)* | `400`, `500`, italic `400` | Warm editorial serif with crisp ink-trap detailing; pairs naturally with paper `#F8F7F2` and scientific schematics. |
| **UI & Body Prose** | **IBM Plex Sans** | `400`, `500`, `600` | Neutral, open counters, engineered specifically for technical documentation and high-density tables without feeling sterile. |
| **Terminal & Code** | **IBM Plex Mono** | `400`, `500` | Matches IBM Plex Sans x-height and metrics; clear `0/O` and `1/l/I` disambiguation for paths and commands. |

### Fluid Type Scale

```css
--font-display: "Newsreader", Georgia, "Times New Roman", serif;
--font-sans: "IBM Plex Sans", ui-sans-serif, system-ui, sans-serif;
--font-mono: "IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, monospace;

--text-hero: clamp(2.75rem, 5.2vw, 4.5rem);      /* line-height: 1.04; tracking: -0.025em */
--text-h2:   clamp(1.875rem, 3.2vw, 2.75rem);    /* line-height: 1.12; tracking: -0.02em */
--text-h3:   clamp(1.25rem, 1.8vw, 1.5rem);      /* line-height: 1.24; tracking: -0.01em */
--text-lead: clamp(1.0625rem, 1.3vw, 1.2rem);    /* line-height: 1.55; max 56ch */
--text-body: 1rem;                               /* line-height: 1.6; max 66ch */
--text-sm:   0.875rem;                           /* line-height: 1.5 */
--text-xs:   0.8125rem;                          /* line-height: 1.4; sentence case, NO tracked caps */
```

- **Prohibited typographic clichés:** No tracked-uppercase eyebrows (`FEATURE`, `01`), no middle-dot metadata spam everywhere, no arrows glued inside link text, no italic-word mid-heading gimmick (hero uses roman `"Your codebase,"` + italic second line `"in context."`).

---

## 3. Spatial Grid, Radius & Elevation

- **Layout container:** `max-width: 1200px` centered (`margin-inline: auto; padding-inline: clamp(1rem, 4vw, 2.5rem)`). At `1920px` and `2560px`, gutters grow — measure and grids stay disciplined.
- **Horizontal safety:** `overflow-x: clip` on `html` and `body` (never `hidden`, never `100vw`). Grid tracks holding graphics/code use `minmax(0, 1fr)`.
- **Spacing scale (4px base):** `4, 8, 12, 16, 24, 32, 48, 64, 96, 128`. Section vertical rhythm: `clamp(4rem, 9vw, 7rem)`.
- **Radius scale:** crisp & quiet — `--radius-sm: 4px` (inline code, tags), `--radius-md: 8px` (buttons, inputs, compact panels), `--radius-lg: 12px` (installer shell, playground frame). Zero pill-spam everywhere.
- **Elevation:** Flat editorial hierarchy driven by tonal surface stepping (`--bg` → `--surface` → `--surface-sunk`) and `1px solid var(--border)` hairlines. Only sticky header gets subtle backdrop + hairline border on scroll.

---

## 4. Original Brand Mark (`OntoGraph`)

A geometric monoline **3-node directed graph inscribed in an open optical circle** (`24×24` viewBox, `1.5px` stroke):
- Outer thin ring / open arc + 2 ink nodes + **1 terracotta focal node** connected by fine directed edges.
- Renders cleanly in `16px` favicon, `24px` navbar, light mode, dark mode, and single-color monochrome print.
- Zero resemblance to Anthropic, Linear, Vercel, or Raycast marks.

---

## 5. Diagram & Schematic Rules (`diagram-design` + `archify`)

- **Target density:** `4/10`, max ~8–9 primary nodes per diagram; merge inseparable stages into one node.
- **Terracotta budget:** 1–2 focal nodes or edges per diagram — editorial emphasis, never noise.
- **Always show real guard & fallback paths:** e.g. `WorkspaceJail` boundary, `graph → fast → light` explicit degradation (`deg: true`), and `untrusted` data framing.
- **Role sublabels:** Short plain-English sublabel under every stage/node (`deterministic`, `optional ML`, `read-only`).
- **Real data only:** Every benchmark bar, byte count, and file path traces to committed repository reports (`reports/phase03/`, `reports/phase04/`). Precomputed playground outputs carry a subtle, clear `"Precomputed with OntoGraph 0.1.0rc1"` caption.

---

## 6. Component Inventory (DX4–DX6)

1. **Navbar** — Logo + wordmark left; `How it works`, `Playground`, `Docs`, `Benchmarks`, `GitHub`, theme switcher, `Get started` right. Mobile sheet drawer below `900px`.
2. **Hero** — Serif headline (`Your codebase,` / *`in context.`*), 1-sentence value prop, primary `Get started` + secondary `Explore the graph`, single copyable install snippet, and **interactive projected-3D dependency graph** (`Canvas 2D` + static SVG fallback).
3. **Editor Compatibility Strip** — Clean monochrome/licensed icons with honest status labels (`Verified`, `CLI Verified`, `Installed / Pending`, `Docs Verified`, `Remote Required`).
4. **Interactive Installer** — OS selector (`Linux`, `macOS`, `Windows / WSL`), editor selector, preference (`Recommended` / `Advanced`), prerequisites, exact command, copy confirmation, next steps, verification, troubleshooting, uninstall. Powered by shared `install-manifest.json`!
5. **Interactive Architecture Schematic** — 8-stage pipeline with clickable inspection drawer showing simple explanation + guard/fallback notes + bug-vs-general distinction.
6. **Interactive Playground** — Representative public demo repo (`CheckoutButton.tsx` → `payment.ts` → `paymentController.ts` → `paymentService.ts` → `Order.ts` + `payment.test.ts`), 5 clickable tasks, animated edge traversal, Readable / JSON toggle, expansion preview. **Built from real OntoGraph output during site build** and clearly labeled precomputed.
7. **Token Efficiency Comparison** — Measured Phase 4D side-by-side (`Raw` vs `ontograph-pack-v1`) switching `Minimal` / `Balanced` / `Deep`, explicit `est_utf8_div3` estimate label, zero Phase 5 claim inflation.
8. **Benchmarks Section** — Held-out `nDCG@10` (`n = 1,892`), CPU single-query latency (with scope footnote), `50,000`-file scaling chart, `32/32` MCP conformance scope, explicit limitations panel.
9. **Privacy, FAQ & Minimal Footer** — Straightforward plain-language disclosures.
