# OntoGraph V2 (`ontograph-mcp 2.0.0`) — Final Release Checklist

**Branch:** `v2` (baseline `eeca09e`, local Phase L commit pending)  
**Target release:** `ontograph-mcp 2.0.0` (MIT core package; **NO** trained model weights bundled)  
**Status:** **CONDITIONAL GO (Linux-verified core package, no model weights)** — public PyPI upload, GitHub merge to `main`, and model weight distribution remain **owner-gated**.

## 1. Pre-Release Technical Checklist

- [x] **Frozen Phase 1–3 research untouched:** `git diff f029286` verified `0` bytes across `reports/phase03/`, `docs/contracts/phase03*`, `artifacts/models/compact_typed_s42_full_v1/`, `src/ontograph/retrieval/features.py`, and `src/ontograph/graph/ontology.py`.
- [x] **No GNN retraining / no feature-schema / no ontology change.**
- [x] **Lockfile & static checks:** `uv lock --check`, `ruff check`, `mypy` strict (`129` source files).
- [x] **Distribution build & cleanliness:**
  - Wheel: `dist/ontograph_mcp-2.0.0-py3-none-any.whl` (**`727.18 KiB`**, `<= 750 KiB`, `129` entries, `0` forbidden leaks).
  - Sdist: `dist/ontograph_mcp-2.0.0.tar.gz` (**`688.81 KiB`**, `139` entries, `0` forbidden leaks).
  - No `artifacts/models/`, `reports/`, `benchmarks/`, `eval/`, `.pth`, `.safetensors`, `.npz`, `.pkl`, `.joblib`, or `ontograph_20k` files in either archive.
- [x] **Install manifest byte parity:** `cmp -s src/ontograph/data/install_manifest.json website/src/data/install_manifest.json` passes; `"pypi_published": false` preserved until PyPI upload.
- [x] **PowerShell script line endings:** `scripts/install.ps1` strict CRLF verified (`0` bare LF).
- [x] **Website build & hygiene:** `npm run typecheck && npm run build` passes (`20` static pages); no `"100%"` hype claims in edited docs/pages; no comments added in edited `website/` files.
- [x] **Isolated wheel install & runtime invariants:**
  - `uv tool install --force <wheel>` in clean `env -i` with spaces + Unicode binary path (`/tmp/.../uv bin café/ontograph`).
  - Compact MCP catalog: `3` tools (`locate_bug`, `inspect_symbol`, `expand_context`), **`1,827 B`** wire JSON (`<= 1,900 B`).
  - Inline Markdown ceiling: max **`2,794 B`** on tested queries (`<= 9,800 B`).
  - Default read path without PyTorch: `torch_loaded = False`.
  - Clean no-model-bundle fallback: `light_c1` deterministic (`3/4` Hit@1, `4/4` Hit@3, `11.23 ms` median, `degraded = False`).
  - Dev-env local bundle (`compact_gnn`): `4/4` Hit@1, `4/4` Hit@3, `16.16 ms` median, `torch_loaded = False`.
  - Terminal compression (isolated wheel): `15,273 B -> 619 B` (`95.95%` reduction, exit code `1` preserved, failure retained).
- [x] **Onboarding UX invariants (Phase L):**
  - `2` required public commands (`uv tool install ontograph-mcp` + `ontograph setup`), with explicit pre-PyPI GitHub/wheel note.
  - `2` required user decisions (select agents + `Where are your coding projects?`).
  - Plain ASCII mode (`--plain-text` / `NO_COLOR=1`) emits zero ANSI escapes and pure ASCII glyphs.
  - Honest `RESTART_REQUIRED -> READY` connection verification (`ONTOGRAPH_SETUP_PROBE=1` isolated; live `opencode v2.6.6` verified).
  - Forbidden root hardening (`~`, `/`, `/etc`, `/usr`, `/bin`, `/proc`, `~/.ssh`, `~/.aws`, `~/.config`, `~/.gnupg`, `C:\`, `C:\Windows`, symlink escapes).
  - Actual macOS volume case-sensitivity check (`is_case_insensitive_path`) rather than unconditional lowercasing.
  - `ontograph status` answers all 7 user questions (`--plain-text` and `--json`).
  - Legacy `install_ownership.json` migration, JSONC comment preservation, idempotency, `--rollback`, `--repair`, and friendly error guidance verified in `tests/phase08/test_phase_l_onboarding.py` (`10/10` passed).

## 2. Open Release Blockers & Risks (Preserved from Phase K)

| ID | Issue | Severity | Status in Phase L | Release Gate |
| --- | --- | --- | --- | --- |
| **K-BLK-1** | Trained GNN / LightGBM model weights lack verified commit-level redistribution license (`license_commit_verified=False` on `OntoGraph-20K v1.1`) | **HIGH** | **OPEN** (weights excluded from wheel & sdist; `light_c1` default verified) | Blocks bundling/auto-downloading weights (**YES**); does **NOT** block MIT core package (**NO**) |
| **K-BLK-2** | Native Windows 11 & macOS end-to-end runtime verification missing on native runners | **HIGH** | **OPEN** (APFS probing + Win drive-root guards unit-tested; native execution pending) | Blocks claiming verified Windows/macOS support (**YES**); does **NOT** block Linux-verified release labeled honestly (**NO**) |
| **K-BLK-3** | PostHog 73K cold index takes `320.94 s` (`3.99 GiB` peak RSS, `3.95 GiB` DB) | **MEDIUM** | **OPEN** (unchanged; 1,050-file repo indexes in `757 ms` cold / `358 ms` warm 1-file sync) | Non-blocking (progressive background indexing active) |
| **K-BLK-4** | Free-tier provider throttling & limited live sample size (`48` matched / `96` scheduled; `K-LIVE` `n=6` on 1 model) | **MEDIUM** | **OPEN** (transparently disclosed across README & website) | Non-blocking (blocks superiority claims) |
| **K-BLK-5** | OpenCode-only live native terminal hook verification (`Claude Code` / `Devin` absent locally; 9 clients lack replacing hooks) | **MEDIUM** | **OPEN** (plain-English capability labels & `ontograph run` fallback shipped) | Non-blocking |
| **K-BLK-6** | Single-seed GNN training (`seed=42`), non-significant `+0.0065` over `lgb_tuned`, `nestjs/nest` split overlap | **LOW–MEDIUM** | **OPEN** (disclosed honestly in docs & website) | Non-blocking |
| **K-BLK-7** | Public PyPI `ontograph-mcp` upload not yet executed (`ontograph` occupied by unrelated `0.4.0`) | **LOW** | **OPEN** (owner-gated post-approval step) | Owner-gated release action |
| **K-BLK-8** | External competitors not benchmarked live head-to-head | **LOW** | **OPEN** (zero competitor superiority claims made) | Non-blocking |
| **K-BLK-9** | Small-repo bug-fix overhead (`K-LIVE-1`: `+14.3%` tokens on 38-file fixture vs `-57.4%` on trace) | **LOW** | **OPEN** (disclosed honestly in `index.astro` & `benchmarks.astro`) | Non-blocking |

## 3. Owner-Gated Launch Steps (DO NOT Execute Automatically)

1. Push `v2` and trigger `.github/workflows/mcp-compat.yml` (`macos-latest`, `windows-latest`) to close **K-BLK-2** before advertising Windows/macOS verified support.
2. Review and approve PyPI Trusted Publishing for package name `ontograph-mcp` (**K-BLK-7**); after publishing, flip `"pypi_published": true` in both `install_manifest.json` files (byte-identical) and update the pre-PyPI note in `README.md` / `Installer.tsx` / `docs/mcp/clients.md`.
3. Merge `v2` -> `main` and tag `v2.0.0` only after reviewing this checklist and `phase_l_acceptance.md`.
4. Keep **K-BLK-1** model weights out of public wheel/download hosting until upstream dataset commit licensing audit is completed.
