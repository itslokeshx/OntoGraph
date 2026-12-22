# OntoGraph Developer Experience — DX7 Acceptance & Release Readiness Report

- **Date:** 2026-12-22
- **Branch:** `main` (per owner directive: all work committed directly on `main`; separate commits for DX1–DX7)
- **Version:** `0.1.0rc1` (pre-publication preview — **NOT** published to PyPI, npm, GitHub Releases, or public hosting)
- **Local Preview Command:** `cd website && npm run build && npm run preview`

---

## 1. Delivered Phases (`main` Commit History)

- **DX1 (`6b1c74c`):** Design research across all 10 reference GitHub repos, WCAG 2.2 AA/AAA design system, interaction guidelines, PyPI `ontograph` collision finding, and DX implementation plan (`docs/design/`).
- **DX2 (`00b591d`):** Single-source-of-truth `src/ontograph/data/install_manifest.json`, hardened `src/ontograph/setup_ux.py` (interactive & non-interactive, safe JSON/TOML merge, JSONC refusal, external backups, `--repair`, `--disconnect`, live STDIO MCP handshake checking `7` tools + `get_index_status`), anchored `/data/` in `.gitignore`, and `tests/phase04/test_setup_ux.py`.
- **DX3 (`da0d4df`):** Verified `agy 1.6.1` writes **`~/.gemini/config/mcp_config.json`** (`mode 0600`, `"disabled": false`) in an isolated temp `HOME`; fixed `client_configs.py`, added official `vscode:mcp/install` & `cursor://anysphere.cursor-deeplink/mcp/install` URI helpers, and updated compatibility docs.
- **DX4 (`63a22fa`):** Isolated Astro 5 + React 19 + Tailwind CSS v4 website (`website/`) with self-hosted OFL fonts (**Newsreader**, **IBM Plex Sans**, **IBM Plex Mono**), light/dark tokens, original monoline 3-node brand mark, sticky nav, and Canvas 2D perspective-projected 3D hero graph (drag, arrow-key rotation, Pause/Resume, off-viewport `IntersectionObserver` pause, `prefers-reduced-motion`, static SVG fallback).
- **DX5 (`577f6a6`):** `scripts/export_website_demo_data.py` generating **real OntoGraph 0.1.0rc1 MCP outputs** (5 playground tasks + expansion handles + honest `NO_MATCH` for Google auth), Interactive Installer (synced to `install_manifest.json`), 8-stage Architecture Diagram, Phase 4D Token Efficiency Comparison, verified Held-Out Benchmarks & Scaling table, Privacy disclosures, and FAQ.
- **DX6 (`2f0b719`):** Full `/install`, `/benchmarks`, `/research`, and searchable `/docs/*` routes (`15` static pages, `333` internal links checked, `0` broken) plus synced minimal `README.md` with manifest-sync test.
- **DX7 (this commit):** Visual screenshot QA fixes (mobile HeroGraph basename clamping + surface halo strokes on labels + balanced `7 + 6` Editor Compatibility rows + 2-line hero command box), dark-theme screenshot inspection, full regression/ML/wheel/digest verification, and this report.

---

## 2. Verification Results (Executed Checks Only)

| Check | Result |
| --- | --- |
| Ruff (`src tests eval benchmarks scripts`) | `All checks passed!` |
| `mypy src/ontograph` (Linux) | `Success: no issues found in 106 source files` |
| `mypy --platform win32 src/ontograph` (Windows) | `Success: no issues found in 106 source files` |
| Core regression suite (`pytest -q`) | **`182 passed, 9 skipped`** (`29.57s`) |
| Offline ML regression suite (`tests/phase04 tests/phase03`) | **`61 passed`** (`19.27s`) |
| `ontograph setup` end-to-end test (`café project app`) | Real STDIO handshake (`7` tools, `OK`), idempotent re-run, multi-workspace isolation, `--repair`, `--disconnect`, JSONC refusal, symlink rejection, external backups — **PASS** (`< 120s` target: sub-second on small fixture) |
| Astro static build (`npm run build`) | **`15 page(s) built in 2.47s`**, `333` internal links verified, `0` broken |
| JS bundle sizes (gzipped) | `HeroGraph`: `4.49 kB` · `ArchitectureDiagram`: `2.83 kB` · `Playground`: `4.75 kB` · `Installer`: `5.28 kB` · `TokenComparison`: `2.32 kB` · `DocsSearch`: `1.61 kB` |
| Headless Chrome screenshots (`reports/dx/screenshots/`) | Visually inspected `1366×768` light, `1366×768` dark, `1366×5600` full light, `390×844` mobile, `320×640` mobile, `1920×1080` wide, and `/docs/` — fixed HeroGraph label overlap & mobile edge clipping |
| Wheel packaging check (`uv build --offline`) | Verified `install_manifest.json`, `setup_ux.py`, and `LICENSE` ship in `ontograph-0.1.0rc1-py3-none-any.whl` |
| Frozen Phase 1–3 SHA-256 digests | Unchanged (`94cc6ef1...`, `91fd7a46...`, `ff299b79...`) |

---

## 3. Honest Disclosures & Remaining Limitations

- **Lighthouse CLI not installed locally:** Lighthouse numeric scores (`Performance/Accessibility/Best Practices/SEO >= 95`), `CLS`, and `LCP` were **not** executed and are **not** claimed as passed. Run `npx lighthouse` against `npm run preview` when ready.
- **PyPI package name collision:** Bare name `ontograph` is already occupied on PyPI (`0.4.0`, Kai Maurin-Jones). Choose a distinct name (available candidates checked: `ontograph-mcp`, `ontograph-code`, `ontograph-intel`) before publishing.
- **Live GUI / paid LLM agent turns:** OpenCode `v2.6.6` is live-connection verified (`stdio` + `streamable-http` + reconnect); `agy 1.6.1` and `codex-cli 0.179.0` are config-CLI verified in isolated temp homes; VS Code `1.151.1` is installed. No paid LLM turns or edits to user IDE configs were performed without approval.
- **Platform parity:** Linux is locally verified. macOS and native Windows NTFS reparse-point/TOCTOU parity await green execution on GitHub Actions `mcp-compat.yml` (`main` commit `1415617+`).
- **Scientific caveats preserved:** Single-seed (`seed=42`) Phase 3 models (Gate G3 pending); homogenized GNN ablation skipped; end-to-end LLM token savings require Phase 5.
- **Public release checklist:** Owner approval required before pushing `main`, tagging `v0.1.0rc1`, deploying `website/dist/` publicly, or publishing to PyPI.
