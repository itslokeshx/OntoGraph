# OntoGraph Developer Experience — Implementation Plan (DX1 → DX7)

Status: **DX1 Complete — Awaiting Owner Approval Before DX2.**
Branch: `developer-experience` (branched from `main` `9567b4a`, incorporating `origin/setup-ux` `43873fe` at merge `5347e8f`). `main` remains untouched.

---

## 1. Key DX1 Findings That Shape the Architecture

1. **PyPI Name Collision:** `ontograph` is **already registered on PyPI** (`0.4.0`, Kai Maurin-Jones). Available alternatives checked (`HTTP 404`): **`ontograph-mcp`**, **`ontograph-code`**, **`ontograph-intel`**. `EMMOntoPy` also ships an `ontograph` CLI utility. Pre-publication installs must use verified Git URL / local wheel instructions — never fake PyPI commands.
2. **Antigravity Config Path Mismatch:** `origin/setup-ux` wrote `(".agents", "mcp_config.json")`, while official Antigravity docs specify `~/.gemini/config/mcp_config.json` and `agy 1.6.1` exposes `agy mcp add`. DX2/DX3 will verify the exact path `agy 1.6.1` reads before auto-writing anything.
3. **Node / npm Ready:** `node v26.15.1` and `npm 11.21.3` are installed locally — Astro + React + Tailwind + self-hosted fonts will build cleanly offline once installed in `website/` (isolated from Python core!).
4. **Canvas 2D Projected 3D Graph vs Three.js:** Choosing a custom `Canvas 2D` perspective-projected 3D graph (with static SVG fallback) delivers silky HiDPI dragging, warm scientific-illustration aesthetics, zero WebGL failure mode, and keeps hero JS `< 15 KB` (versus `~600 KB` Three.js) so Lighthouse `>= 95` and `LCP < 2.5s` are realistic.

---

## 2. Single Source of Truth for Installation Metadata

To eliminate drift between the Python CLI, GitHub `README.md`, and the Astro website:

- Add `src/ontograph/data/install_manifest.json` (or `docs/install/install_manifest.json` copied/imported during website build — zero new Python deps!) containing:
  - Release channel mode: `"private_preview"` vs `"public_release"` (currently `"private_preview"`, `version: "0.1.0rc1"`).
  - Pre-publication install commands per OS (`linux`, `macos`, `windows_wsl`) and preference (`recommended`, `advanced`).
  - Supported editor metadata: ID, display name, config path, format (`json`/`jsonc`/`toml`), root key, transport support, deep link template (only official verified schemes: `vscode:mcp/install`, `cursor://anysphere.cursor-deeplink/mcp/install`), verification badge (`VERIFIED` / `PARTIALLY VERIFIED` / `UNVERIFIED` / `UNSUPPORTED`), reload instructions, and troubleshooting tips.
  - Python CLI (`setup_ux.py`), `website/` installer component, and a small README-sync test consume this exact manifest.

---

## 3. Simplified Installation Architecture (DX2–DX3)

Extend the merged `src/ontograph/setup_ux.py` without adding third-party Python dependencies (pure stdlib):

- **`ontograph setup`** (interactive & non-interactive):
  - Flags: `--client <id>`, `--workspace <path>`, `--mode light|fast|graph` (default `light` for lightweight zero-ML onboarding), `--scope project|global`, `--dry-run`, `--yes` (explicit non-interactive consent flag), `--skip-handshake`, `--repair`, `--disconnect`.
  - **17-step safety flow:** environment check (Python `3.11+`, OS/WSL note, optional `uv`) → absolute executable resolution (`shutil.which` + `sys.executable` fallback handling `.exe` on Windows) → optional dependency check → workspace canonicalization & refusal of `$HOME`/`/`/`C:\` → plain-language summary of what will be indexed → `index`/`sync` → readiness check → editor-specific config generation → **safe non-destructive merge** (JSON & TOML; JSONC falls back cleanly to manual snippet + backup outside the repo under `~/.cache/ontograph/backups/`) → preview diff + explicit consent → atomic write (`0o600` temp + `os.replace`, POSIX `dir_fd`+`O_NOFOLLOW`, Windows `lstat`+reparse guard) → parse-back validation → **live temporary STDIO MCP handshake** (`initialize` → `tools/list` → `get_index_status` → clean process termination) → exact remaining editor-specific reload/trust steps (never claiming the editor itself is connected until tested in the editor).
- **Idempotency & Multi-Project:** Install once globally (`uv tool install` / `pipx`). Run `ontograph setup --workspace <repo>` per project; each repo gets an isolated index under `~/.cache/ontograph/<workspace_id>/`.
- **`ontograph setup --repair` / `--disconnect`:** Repair re-indexes & re-verifies handshake; disconnect safely removes only the `"ontograph"` entry (preserving every other MCP server, leaving a backup outside the repo).
- **Tests (`tests/phase04/test_setup_ux.py`):** Cover all 15 acceptance scenarios (missing `uv`, spaces/Unicode paths, existing JSON/invalid JSON/JSONC/TOML configs, symlink rejection, permission errors, interrupted `EOF`/`KeyboardInterrupt`, repeated idempotent setup, multiple workspaces, missing optional models, offline operation, `--repair`, `--disconnect`, live STDIO handshake check, Windows `mypy --platform win32`).

---

## 4. Website Architecture (`website/`, DX4–DX6)

Isolated Node workspace inside `website/` (`package.json`, `package-lock.json`, `website/.gitignore` for `node_modules/` & `dist/`). Zero Python core contamination.

- **Stack:** Astro (`output: "static"`), TypeScript (`strict`), React islands (`@astrojs/react`), Tailwind CSS v4 (wired to `DESIGN_SYSTEM.md` CSS custom properties), `motion`, `lucide-react`, self-hosted `@fontsource/newsreader`, `@fontsource/ibm-plex-sans`, `@fontsource/ibm-plex-mono`.
- **No backend, zero analytics, zero tracking cookies.**
- **Precomputed real-engine playground data:** Add a small build helper `scripts/export_website_demo_data.py` that indexes a clean public sample checkout app (`CheckoutButton.tsx`, `payment.ts`, `paymentController.ts`, `paymentService.ts`, `Order.ts`, `payment.test.ts`), runs the **real** OntoGraph engine for all 5 playground tasks + `expand_context`, and writes static JSON consumed by the playground island (labeled clearly: *"Precomputed using OntoGraph 0.1.0rc1 — runs locally in your editor"*).
- **Real Phase 4D & Phase 3 JSON imports:** Copy verified measured metrics from `reports/phase04/phase04d_benchmarks.json`, `reports/phase03/test_final_evaluation.json`, and `reports/phase04/phase04f_scalability.json` into `website/src/data/` via reproducible export script (zero hardcoded invented numbers!).
- **Routes:**
  - `/` — Editorial landing page (Nav, Hero + 3D projected graph, Editor compatibility strip, Interactive installer, Interactive 8-stage architecture schematic, Interactive playground, Phase 4D token efficiency comparison, Held-out benchmarks, Privacy, FAQ, Footer).
  - `/install` — Dedicated interactive installer + prerequisites + uninstall + offline wheel guide.
  - `/docs` (+ client-side search index via Pagefind or lightweight JSON index), `/docs/quickstart`, `/docs/editors`, `/docs/editors/{vscode,cursor,antigravity,opencode}`, `/docs/tools`, `/docs/models`, `/docs/security`, `/docs/troubleshooting`.
  - `/benchmarks` — Full held-out `n=1,892` tables, bootstrap CIs, slices, CPU latency, `50K`-file scaling, MCP conformance scope, limitations.
  - `/research` — Ontology, `OGCSR v1`, frozen 40-slot schema, dataset provenance, `G1`–`G5`, Phase 5 roadmap.

---

## 5. Phase-by-Phase Execution Plan

| Phase | Deliverables | Verification Gate |
| --- | --- | --- |
| **DX1** *(done)* | `DESIGN_RESEARCH.md`, `DESIGN_SYSTEM.md`, `INTERACTION_GUIDELINES.md`, `DX_IMPLEMENTATION_PLAN.md`, `developer-experience` branch + `setup-ux` merged. | Docs links verified, committed on `developer-experience`. |
| **DX2** | `install_manifest.json`, hardened `setup_ux.py` (interactive + non-interactive, safe JSON/TOML merge, backups, `repair`, `disconnect`, real STDIO handshake), `tests/phase04/test_setup_ux.py`. | Ruff, Linux+Win32 `mypy`, core+ML+new setup tests, real timing of 1st MCP interaction (`<= 2 min` target). |
| **DX3** | Verified editor path audit (`agy 1.6.1`, VS Code, OpenCode, Codex), deep-link helpers (only official schemes), updated `client_configs.py` + `phase04g_client_compatibility.json`. | Isolated real config round-trip tests; honest status labels. |
| **DX4** | `website/` Astro scaffold, self-hosted fonts, tokens, theme toggle, sticky nav, Hero + Canvas 2D 3D-projected graph + static SVG fallback + keyboard/pause controls. | Clean `astro build`, no WebGL requirement, zero console errors, `1366×768` check. |
| **DX5** | Interactive Installer, Architecture schematic, real-engine precomputed Playground (`Readable`/`JSON` + expansion), Phase 4D Token Comparison, Benchmark charts, Privacy & FAQ. | Build-time data provenance script verified; every number matches reports. |
| **DX6** | Complete `/install`, `/docs/*` (searchable), `/benchmarks`, `/research` routes; synced `README.md` (with 1-command UX messaging & updated post-Phase-4 status). | All internal links pass; manifest-sync test prevents README/site/CLI drift. |
| **DX7** | Fresh-env install tests, responsive screenshots (`320`–`2560px`, light & dark, `1366×768`), visual QA repair loop, Lighthouse (`>= 95` targets), WCAG 2.2 AA audit, regression suites, release readiness report. | Report exact measured results & remaining limitations; **stop before merge/publish/deploy**. |

---

## 6. Decisions Requested Before Starting DX2

1. **PyPI distribution name:** `ontograph` is already taken (`v0.4.0`). Do you prefer **`ontograph-mcp`**, **`ontograph-code`**, **`ontograph-intel`**, or deferring PyPI naming until later (staying on Git URL / wheel for now)?
2. **Hero graph tech:** Approve **Canvas 2D perspective-projected 3D graph + static SVG fallback** (lightweight, crisp, zero WebGL failures) over Three.js?
3. **Antigravity auto-config path:** Approve testing `agy 1.6.1` (`agy mcp add` vs `~/.gemini/config/mcp_config.json` vs `.agents/mcp_config.json`) in an isolated temp `HOME` before writing Antigravity configs in DX2?
4. **Proceed to DX2?** Confirm if you'd like me to start DX2 on `developer-experience` (all phases committed separately; `main` untouched).
