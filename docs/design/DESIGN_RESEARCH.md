# OntoGraph DX1 — Design, Packaging & Editor Research

- **Date:** 2026-12-22
- **Branch:** `developer-experience` (branched from `main` at `9567b4a`, incorporating `origin/setup-ux` at `43873fe`)
- **Safety:** All 10 reference repositories were inspected read-only into an isolated scratch directory outside the repo. Zero external installation scripts or hooks were executed.

---

## 1. Ten Design Reference Repositories

All 10 listed GitHub repositories were reachable and use permissive OSI licenses (`8 × MIT`, `2 × Apache-2.0`).

| # | Repository | Stars | Branch | License | Primary Files Inspected | Principles Adopted for OntoGraph | Intentionally Excluded |
| --- | --- | ---: | --- | --- | --- | --- | --- |
| 1 | [`Nutlope/hallmark`](https://github.com/Nutlope/hallmark) | 72,010 | `main` | MIT | `skills/hallmark/SKILL.md`, `references/redesign.md`, `README.md` | Hard floor: token-only colors/fonts, no `transition: all`, no animating layout props, `overflow-x: clip` (never `hidden`/`100vw`), `minmax(0, 1fr)`, instant `:focus-visible`, `prefers-reduced-motion`, no invented metrics/testimonials/logos, no purple-blue gradients/orbs/emoji icons, capped container at `1920px`, hero fits `1280×800`. | Rule `38i` forbids a single italic word mid-heading; OntoGraph applies italic to the full second display line (`<em>in context.</em>`) to honor editorial warmth cleanly. |
| 2 | [`nextlevelbuilder/ui-ux-pro-max-skill`](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | 166,794 | `main` | MIT | `.claude/skills/{design-system,design,brand,banner-design}/SKILL.md` | Three-layer token architecture (primitive → semantic → component), component spec tables, consistent iconography sizing, contrast-checked palettes. | Banner/AI-logo generator workflows; generic SaaS style presets. |
| 3 | [`Leonxlnx/taste-skill`](https://github.com/Leonxlnx/taste-skill) | 132,292 | `main` | MIT | `skills/taste-skill/SKILL.md`, `taste-copywriting`, `subskills/brand-mark` | 3-second clear opening, plain language copywriting, max 1 short intro paragraph, working example before abstraction, preview real differences on labeled buttons, sample/proposal labeling. | Skill Stop-hooks; generic "no serif" rule (brief explicitly requests editorial serif). |
| 4 | [`oso95/scroll-world`](https://github.com/oso95/scroll-world) | 11,972 | `main` | MIT | `skills/scroll-world/SKILL.md`, `README.md` | Restrained atmospheric depth, calm pacing, keeping camera/movement purposeful around one focal object (the dependency graph) instead of decorative background motion. | Generative video chains, Monid backend, scroll-hijacked full-bleed WebGL camera sequences (conflicts with fast LCP, accessibility, and zero scroll-hijacking). |
| 5 | [`jakubkrehel/skills`](https://github.com/jakubkrehel/skills) | 14,467 | `main` | MIT | `skills/{better-motion,better-accessibility,better-layout,better-colors,better-interface}/SKILL.md` | Exact durations (`150ms` / `250ms` / `350–450ms`), springs with `bounce: 0`, press scale `0.96`, icon cross-fade (`scale 0.25→1`, `blur 4px→0`), `initial={false}` on state swaps, native semantics, WCAG 2.2 AA (`1.4.3`, `1.4.11`, `2.2.2`, `2.4.11`, `2.5.7`, `2.5.8`), keyboard alternative to drag, visible pause control for motion > 5s. | Heavy layout-ID choreography on high-frequency tab content. |
| 6 | [`zarazhangrui/frontend-slides`](https://github.com/zarazhangrui/frontend-slides) | 34,944 | `main` | MIT | `SKILL.md`, `README.md`, `8-bit-orbit/design.md` | Progressive storytelling density: one core idea per viewport section, escalating evidence (problem → interactive graph → install → live playground → packed response → verified benchmarks). | Fixed-stage slide deck locking and neon/8-bit templates. |
| 7 | [`cathrynlavery/diagram-design`](https://github.com/cathrynlavery/diagram-design) | 83,517 | `main` | MIT | `skills/diagram-design/SKILL.md`, `polar-chart-design.md` | "Deletion is the highest-quality move," density target `4/10`, coral/terracotta strictly **editorial** (1–2 focal nodes per diagram, never flooding 5+), max ~9 nodes per schematic, paper/ink/terracotta schematic discipline. | Generating 54 unrelated diagram types or static HTML-only exports. |
| 8 | [`tt-a1i/archify`](https://github.com/tt-a1i/archify) | 113,233 | `main` | Apache-2.0 | `archify/SKILL.md`, `archify-review`, `simplify-codebase`, `test-value` | Show decisive guard/failure paths on canvas (e.g. `WorkspaceJail`, fallback `graph→fast→light`, `deg: true`), semantic role `sublabel`s, 1–3 concise reader `cards` explaining real constraints, evidence-backed nodes. | Generating video walkthroughs or auto-writing agent global rules files. |
| 9 | [`JCodesMore/ai-website-cloner-template`](https://github.com/JCodesMore/ai-website-cloner-template) | 41,404 | `master` | MIT | `.agents/skills/clone-website/SKILL.md`, `README.md` | Systematic visual QA loop: **Observe → Build → Compare → Repair → Repeat** across desktop/mobile/wide viewports, real pointer/keyboard checks, initial/active/settled animation states, honest gap disclosure. | Cloning any third-party company's branding or layout. |
| 10 | [`google-labs-code/stitch-skills`](https://github.com/google-labs-code/stitch-skills) | 18,700 | `main` | Apache-2.0 | `react-components`, `react-vite-dashboard`, `extract-design-md/examples/DESIGN.md` | Clean `DESIGN.md` contract separating Brand/Colors/Typography/Spacing/Shapes/Components; mapping design tokens cleanly into reusable typed React islands. | Stitch MCP networking, Web3 conventions, React Native/Remotion code paths. |

---

## 2. PyPI & Naming Collision Audit (Critical Finding)

Checked live against the PyPI JSON API (`https://pypi.org/pypi/<name>/json`):

| Package Name | HTTP Status | Result |
| --- | ---: | --- |
| `ontograph` | **`200`** | **TAKEN** — `ontograph 0.4.0` by Kai Maurin-Jones (*"LLM-powered knowledge graph engine with ontological entity resolution..."*). **Cannot publish OntoGraph under this name on PyPI.** |
| `ontograph-mcp` | `404` | **Available** (recommended candidate for PyPI distribution name, keeping Python import `ontograph` or explicit CLI alias). |
| `ontograph-code` | `404` | **Available** |
| `ontograph-intel` | `404` | **Available** |

**Additional CLI note:** `EMMOntoPy` on PyPI also ships a console utility named `ontograph`. Until public PyPI publication is approved:
- Keep all docs and the website installer honest: **never** present `uv tool install "ontograph[mcp]"` as a working PyPI command today.
- Recommend verified pre-publication commands (local built wheel or `git+https://github.com/itslokeshx/OntoGraph.git[mcp]`).
- Let the repository owner choose the final PyPI distribution name (e.g., `ontograph-mcp`) before DX7/publication.

---

## 3. Official MCP Editor Documentation Verification

| Client | Official Config Paths | Root Key / Format | Transports | Official Deep Link / CLI | Current OntoGraph Status |
| --- | --- | --- | --- | --- | --- |
| **VS Code / GitHub Copilot** | `.vscode/mcp.json` (workspace), `~/.copilot/mcp-config.json` / `.mcp.json` (portable) | `servers` (`.vscode/mcp.json`), `mcpServers` (portable) | `stdio`, `http` | `vscode:mcp/install?<URL-encoded JSON>` (prompts user trust/review); `code --add-mcp '...'` | `PARTIALLY VERIFIED` (binary installed `1.151.1`; GUI/LLM turn untested) |
| **Cursor** | `.cursor/mcp.json` (project), `~/.cursor/mcp.json` (global) | `mcpServers` (JSON) | `stdio`, HTTP | `cursor://anysphere.cursor-deeplink/mcp/install?name=<name>&config=<encoded>` | `UNVERIFIED` (not installed here; schema docs-verified) |
| **Google Antigravity** | `~/.gemini/config/mcp_config.json` *(official docs)*; CLI `agy mcp add` | `mcpServers` (`command`/`args`/`env` or `serverUrl`) | `stdio`, Streamable HTTP *(no legacy SSE)* | `agy mcp add <name> <cmd> <args...>` *(note: `.antigravitycli/mcp_config.json` ignored; verify `.agents/mcp_config.json` vs `agy mcp add` before writing in DX2!)* | `PARTIALLY VERIFIED` (`agy 1.6.1` installed; `mcp add` confirmed; user config untouched) |
| **OpenCode `v2.6.6`** | `opencode.json` / `.opencode/opencode.json` (project), `~/.config/opencode/opencode.json` (global) | `mcp.servers.<name>` (`type: "local"`, `command: [...]` array / `type: "remote"`) | `stdio`, `streamable-http` | `opencode mcp add` *(note: connects async ~1–3s after boot)* | `VERIFIED` (live `stdio` + `streamable-http` + reconnect `204` + `✓ ontograph connected`; LLM turn untested) |
| **Claude Code** | `.mcp.json` (project), `~/.claude.json` (global) | `mcpServers` (JSON) | `stdio`, `http` (accepts `streamable-http`) | `claude mcp add --transport stdio <name> -- <cmd> [args...]` | `UNVERIFIED` (not installed here; docs-verified) |
| **OpenAI Codex** | `~/.codex/config.toml` (global), `.codex/config.toml` (trusted project) | `[mcp_servers.<name>]` (TOML) | `stdio`, HTTP | `codex mcp add <name> -- <cmd> [args...]` | `PARTIALLY VERIFIED` (`codex-cli 0.179.0` bundled in VS Code ext: exact TOML match, `enabled`; LLM turn untested) |
| **Gemini CLI** | `~/.gemini/settings.json` (global), `.gemini/settings.json` (project) | `mcpServers` (JSON) | `stdio`, HTTP | `/mcp list`, `/mcp desc` in CLI | `UNVERIFIED` (not installed here; docs-verified) |
| **Windsurf / Cline / Roo / JetBrains / Devin / Generic** | Per [`../mcp/clients.md`](../mcp/clients.md) | `mcpServers` (JSON) | `stdio`, HTTP *(Devin cloud cannot reach `127.0.0.1`)* | Manual merge | `UNVERIFIED` (docs-verified only) |

> **Important DX2 finding on `origin/setup-ux`:** `src/ontograph/setup_ux.py` maps `"antigravity"` to `(".agents", "mcp_config.json")`. Official Antigravity docs point to `~/.gemini/config/mcp_config.json` and the installed `agy 1.6.1` CLI provides `agy mcp add`. DX2/DX3 must test/verify which path `agy 1.6.1` actually reads rather than silently writing an ignored file.

---

## 4. Audit of Existing `origin/setup-ux` (`43873fe`)

Merged cleanly onto `developer-experience` (`5347e8f`). Good foundations to preserve:
- Clean lazy registration in `src/ontograph/cli.py` (`ontograph setup`).
- Refuses home directory or filesystem root as workspace.
- `--dry-run`, interactive confirmation (`[y/N]`), `O_CREAT | O_EXCL | O_NOFOLLOW` non-overwriting file creation (`0o600`), and calls `index` + `doctor --mcp`.

Gaps to address in DX2:
1. Missing `from __future__ import annotations` and strict typing (`client` vs `ClientId`, `mypy --platform win32` guard around `os.O_DIRECTORY` / `dir_fd`).
2. Only creates **brand-new** files on Linux; cannot safely merge into existing JSON/TOML or offer macOS/WSL flows, backups outside repo, `repair`, or `disconnect`.
3. Does **not** run a real temporary STDIO MCP handshake (`tools/list` + `get_index_status`) and clean shutdown before reporting success.
4. `exe = Path(sys.executable).with_name("ontograph")` breaks on Windows (`ontograph.exe`) or when invoked from a symlinked/editable wrapper — use `shutil.which` + `sys.executable` resolution checks.
5. `TARGETS["antigravity"] = (".agents", "mcp_config.json")` needs verification against `agy 1.6.1`.
6. Zero unit/integration tests yet.
7. Hardcodes `bug_mode="light"` (good lightweight default — make explicit in output and keep optional `--mode`).

---

## 5. Verified Repo Facts for Website Content (Zero Fabrication)

- **Held-out bug localization (`E2E n = 1,892`, single seed `seed=42`, [`test_final_evaluation.md`](../../reports/phase03/test_final_evaluation.md)):**
  - `light` (`graph_assisted_c1`): `nDCG@10 = 0.5490`, `Hit@10 = 0.8462`
  - `fast` (`lgb_tuned`, provisional default): `nDCG@10 = 0.6051`, `Hit@10 = 0.8774`, single-query CPU p95 `1.31 ms`, `976.5 KB`
  - `graph` (`compact_gnn`, optional): `nDCG@10 = 0.6116`, `Hit@10 = 0.8916`, single-query CPU p95 `8.20 ms`, `511.6 KB` `.npz`, `126,151` params *(native 95% CI vs `lgb_tuned`: `+0.0065 [-0.0001, +0.0129]`, crosses `0` by `0.0001`)*
- **Generated graphs:** `17,068 / 17,124` (`99.67%`) across `OntoGraph-20K v1.1` (`13,227` train, `1,951` val, `1,890` held-out test; `0` cross-split overlap).
- **Phase 4D packed examples (`ontograph-pack-v1`, [`phase04d_acceptance.md`](../../reports/phase04/phase04d_acceptance.md)):**
  - `100.0%` budget compliance (`est_utf8_div3` `x=false` + hard byte cap); `1.7461 ms` max warm packing p95.
  - Real `ontograph_400f` `dependency_trace`: `144,339 B` (`48,113` est. tokens) → `1,313 B` (`min`, `99.09%`), `2,463 B` (`bal`, `98.29%`), `4,987 B` (`deep`, `96.54%`).
  - Real `full_stack_web_13f` `bug_locate_50000_lines` (`2,161,592 B` raw log): `6,484 B` Phase 4B dataclass → `1,589 B` (`min`) / `1,591 B` (`bal`) / `1,587 B` (`deep`), error & stack frame retained.
  - **Disclosure:** Byte reductions reflect OntoGraph payload shrinkage only, **not** end-to-end LLM token savings (pending Phase 5).
- **Phase 4F MCP hardening & scale:** `32/32` applicable `@modelcontextprotocol/conformance@0.2.0` checks (`2026-07-28` + `2025-11-25`); `50,000`-file synthetic stress test (`task_context` p95 `520.35 ms` post-4G opt, `VmRSS = 300.8 MiB`, `VmHWM = 706.5 MiB`); `400f` `find_symbol` `n=8` concurrent wall `51.21 ms` (`52×` speedup).
- **Release state:** `0.1.0rc1`, MIT License (source code only; datasets private, weights outside wheel), local Linux verified (`node v26.15.1` / `npm 11.21.3` installed locally for `website/`).
