# Phase 5D Acceptance Report — Premium Local Setup & Runtime Management UI

- **Branch:** `phase5a` (built on Phase 5C commit `8c220c8`, verdict `PASS_WITH_WARNINGS`; `main` untouched at `b9109d1`, no push, no merge)
- **Contract:** [phase05d_local_ui.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05d_local_ui.md)
- **Verdict:** **`PASS_WITH_WARNINGS`**

## 1. Existing Implementation Inspected

- Existing website & palette tokens: [tokens.css](file:///home/loki/Code/OntoGraph/website/src/styles/tokens.css), [package.json](file:///home/loki/Code/OntoGraph/website/package.json), [install.astro](file:///home/loki/Code/OntoGraph/website/src/pages/install.astro).
- Existing Python/MCP stack reused directly: `starlette` + `uvicorn` (already in `[mcp]`), [runtime_manager.py](file:///home/loki/Code/OntoGraph/src/ontograph/runtime_manager.py), [setup_ux.py](file:///home/loki/Code/OntoGraph/src/ontograph/setup_ux.py), [client_configs.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/client_configs.py), [jsonc.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/jsonc.py), [lifecycle.py](file:///home/loki/Code/OntoGraph/src/ontograph/index/lifecycle.py), [api.py](file:///home/loki/Code/OntoGraph/src/ontograph/api.py), [quotas.py](file:///home/loki/Code/OntoGraph/src/ontograph/storage/quotas.py).
- **Architecture decision:** Self-contained static HTML/CSS/vanilla JS served by loopback `starlette` + `uvicorn` via `ontograph ui` — zero Electron, zero Tauri, zero new frontend framework, zero cloud backend, zero external CDNs/fonts/LLM calls/telemetry, zero new dependencies (`pyproject.toml` and `uv.lock` unchanged).

## 2. Problems Reproduced & Fixed During Verification

1. **First-index SQLite schema race (`src/ontograph/api.py`):** Polling `get_index_status()` / `get_index_ready_meta()` immediately after starting background indexing hit `sqlite3.OperationalError: no such table: workspaces` before schema creation finished. Fixed by catching `"no such table"` cleanly and returning `ready: false, reason: "initializing"`.
2. **Nested event loop in `/api/handshake` (`src/ontograph/ui_server.py`):** Calling `verify_stdio_handshake()` (which uses `asyncio.run()`) directly inside Starlette's `async def` route failed with `RuntimeWarning: coroutine 'wait_for' was never awaited`. Fixed via `anyio.to_thread.run_sync(...)`.
3. **CSP inline-style violation (caught in live browser audit):** `progress-fill` used inline `style="width:..."`, violating `style-src 'self'`. Replaced with a native semantic `<progress class="progress-bar">` element (`0` console errors after reload).
4. **Mobile `390x844` horizontal overflow (caught in live browser audit):** `Ranking runtime` table overflowed by ~`12.5px` due to missing `min-width: 0` on `.two-col > *` and mobile cell padding. Fixed (`343px <= 375px`, zero horizontal overflow).
5. **Copy & a11y polish (caught in live browser audit):** Replaced literal markdown backticks in Step 5 with `<code>` tags; added `aria-controls` on all 3 tabs, `aria-labelledby` on both `<dialog>` elements, and `.form-row .input` width/ellipsis styling.

## 3. Files Changed & Why

- **New:**
  - [phase05d_local_ui.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05d_local_ui.md) — architecture & security contract.
  - [ui_server.py](file:///home/loki/Code/OntoGraph/src/ontograph/ui_server.py) — loopback-only Starlette UI server (`Host`/`Origin`/`Sec-Fetch-Site` guards, URL-fragment token → `HttpOnly; SameSite=Strict` cookie + `X-OntoGraph-CSRF`, strict CSP, private `ui_authorized_repos.json` (`0600`), real backend endpoints for overview, add/remove repo, start/reindex/force/pause/resume/cancel, client preview/apply/disconnect, live STDIO handshake, diagnostics, plain-English troubleshooting).
  - [index.html](file:///home/loki/Code/OntoGraph/src/ontograph/ui_assets/index.html), [styles.css](file:///home/loki/Code/OntoGraph/src/ontograph/ui_assets/styles.css), [app.js](file:///home/loki/Code/OntoGraph/src/ontograph/ui_assets/app.js) — editorial warm-ivory (`#F7F7F2`/`#FFFFFF`/`#191918`/`#666661`/`#E3E2DB`) and obsidian dark (`#151514`/`#1D1D1B`/`#F3F2ED`/`#A5A49C`/`#33332F`) interface with 5-step guided onboarding, Overview dashboard, Repository management, Troubleshooting disclosures, confirmation dialogs, and XSS-safe DOM creation (`textContent` / `createElement` only).
  - [test_phase5d_ui.py](file:///home/loki/Code/OntoGraph/tests/phase05/test_phase5d_ui.py) — security header, DNS-rebinding, CSRF, auth, zero-external-URL, permission-denial, indexing, IDE connect/disconnect, handshake, and non-destructive remove tests.
- **Modified:**
  - [api.py](file:///home/loki/Code/OntoGraph/src/ontograph/api.py) — schema-init `"no such table"` race guard in `get_index_status()` and `get_index_ready_meta()`.
  - [cli.py](file:///home/loki/Code/OntoGraph/src/ontograph/cli.py) — added `ontograph ui` (`--host`, `--port`, `--workspace`, `--allowed-root`, `--model-dir`, `--open`).

## 4. Commands Actually Executed

- `.venv/bin/ruff check && .venv/bin/mypy && .venv/bin/pytest -q -rs` (final green run `task-622`)
- Isolated demo server (`ONTOGRAPH_CACHE_DIR=<artifact>/scratch/ui_demo_cache .venv/bin/ontograph ui --host 127.0.0.1 --port 8766 --workspace <artifact>/scratch/ui_demo_repo`) verified live via `browser` subagent (`07887d8c-9749-4589-9c58-58203e0307a4`), then cleanly stopped.
- `git diff --name-only main -- pyproject.toml uv.lock reports/phase03/ docs/contracts/phase03* artifacts/` and `sha256sum` checks.

## 5. Actual Test, Screenshot & Accessibility Results

- **`ruff check`:** `All checks passed!`
- **`mypy`:** `Success: no issues found in 113 source files`
- **`pytest -q -rs`:** **`214 passed, 10 skipped, 0 warnings in 55.23s`** (all 10 skips require `torch`/`lightgbm`/`safetensors`).
- **API & Security Tests (`test_phase5d_ui.py`):**
  - Refuses non-loopback `0.0.0.0` bind.
  - Enforces CSP (`default-src 'self'`, `style-src 'self'`, `frame-ancestors 'none'`), `nosniff`, `DENY`, `no-referrer`, `no-store`.
  - Zero `http://` / `https://` URLs inside served `/`, `/styles.css`, `/app.js`.
  - Rejects `Host: evil.example:8766` (`400`), `Origin: https://evil.example` (`403`), `Sec-Fetch-Site: cross-site` (`403`), unauthenticated `/api/overview` (`401`), wrong token (`401`), missing/wrong CSRF (`403`).
  - Rejects `$HOME`, `/`, outside `--allowed-root`, and unauthorized `/api/diagnostics` (`403`).
  - End-to-end authorized repo add → background index → `READY` → VS Code config preview (`${workspaceFolder}`) → merge preserving unrelated server → `overview` reports `connected` → disconnect → live STDIO handshake (`7` tools) → remove authorized repo leaving source files intact.
- **Live Browser Audit (`http://127.0.0.1:8766` — host-verified origin):**
  - `#token=...` URL fragment cleared automatically after session cookie exchange; `0` failed network requests; **`0` console errors** after CSP `<progress>` fix.
  - Light (`#F7F7F2` / `#FFFFFF`) and dark (`#151514` / `#1D1D1B`) themes verified; zero purple-blue gradients; live handshake output: `Ready: verified 7 tools (50.65 ms).`
  - **Mobile `390x844`:** `table` width `343px <= 375px` content width; zero horizontal overflow.
  - **Accessibility:** Semantic landmarks (`header`, `nav`, `main`, `footer`), skip-link, `role="tablist"`/`role="tab"` with `aria-selected` + `aria-controls`, `role="tabpanel"`, `dialog` elements with `aria-labelledby`, labeled inputs/buttons, native `<progress>` bar (`aria-label="Index progress 100%"`). Computed contrast passes WCAG AA/AAA in both modes (light primary `16.4:1`–`17.6:1`, muted `5.00:1`–`5.77:1`; dark primary `15.1:1`–`16.3:1`, muted `6.74:1`–`7.30:1`).
  - **Host-verified screenshot:** `/home/loki/.gemini/antigravity/brain/d77e7f00-dc09-40f0-b33c-21443794ace1/browser_evidence/07887d8c-9749-4589-9c58-58203e0307a4/final_step_51.png` (visually inspected: clean warm-ivory editorial desktop Overview, `Healthy · Local only`, `light_c1 (zero-ML auto)`, `READY`, native green `<progress>` bar, crisp borders and whitespace).

## 6. Before / After Comparison

- **Setup & management UX:** CLI-only (`ontograph setup` / `doctor` / `runtime` / `lifecycle`) → optional loopback-only `ontograph ui` with 5-step guided onboarding, live dashboard, repository lifecycle controls, and plain-English troubleshooting.
- **No regressions:** All CLI commands and MCP tools keep working identically without launching the UI; zero extra dependencies.

## 7. Security & Compatibility Findings

- `pyproject.toml`, `uv.lock`, `reports/phase03/`, `docs/contracts/phase03*`, and `artifacts/` unchanged vs `main` (`94cc6ef1...`, `b7287896...`, `7a4c266e...`).
- Loopback-only binding, DNS-rebinding `Host`/`Origin`/`Sec-Fetch-Site` guards, URL-fragment token exchange into `HttpOnly; SameSite=Strict` cookie + `X-OntoGraph-CSRF`, strict CSP (`0` inline styles/scripts, `0` violations), zero arbitrary FS browsing, zero source/secret exposure, zero external network calls/telemetry.
- IDE config edits require explicit confirmation modal, preserve unrelated entries/JSONC comments, and save backups outside the repository.

## 8. Remaining Limitations & Warnings

1. **Minor Step 2 `<select>` wrapping on Linux Chromium:** Long unbroken filesystem paths still wrap vertically inside the native `<select>` box (`height: ~77px` vs `56px` siblings), although the dropdown arrow collision is fixed.
2. **Dark/mobile/Step 2/Step 5 screenshots:** The host-verified `BROWSER_HOST_FACTS` artifact confirms `final_step_51.png` (desktop light Overview); intermediate sandbox screenshots from the browser subagent were not separately host-pinned in `BROWSER_HOST_FACTS`.
3. **Interactive testing scope:** `Connect / Repair`, `Disconnect`, `Remove`, and `Force reindex` confirmation flows were tested end-to-end via `TestClient` against temp workspaces (live browser clicked preview/cancel/Exclusions/handshake only, so no host IDE configs were mutated).
4. **Prior Phase 5A–5C warnings remain:** `opencode.json`/`.bak` (`6e2abfc`) untouched; `.venv-ml` lacks `pytest`; manual Phase 5A OpenCode A/B tests, macOS/native Windows verification, and non-installed client GUI tests remain pending.

## 9. Git Status (pre-commit snapshot)

- Branch `phase5a` (base `8c220c8`, `main` untouched at `b9109d1`).
- Scoped Phase 5D commit immediately follows (no push, no merge into `main`).

## 10. Acceptance Verdict

**`PASS_WITH_WARNINGS`**

All Phase 5D requirements passed: zero-dependency loopback Starlette architecture, warm-ivory/obsidian editorial design, 5-step guided onboarding, live Overview dashboard with honest 5-state rankers, non-destructive repository controls, plain-English troubleshooting, strict security/CSRF/CSP/Host/Origin defenses (`0` console errors, `0` external URLs), `214 passed / 10 skipped` pytest, `ruff` + strict `mypy` clean (`113` files), and verified live desktop/mobile browser audit with WCAG AA/AAA contrast. Warnings are documented transparently in Section 8.

**STOP — Phase 5D complete. Awaiting explicit owner approval before pushing, merging into `main`, or starting another phase.**
