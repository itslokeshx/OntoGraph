# OntoGraph V2 — Phase K Release Blockers & Open Risks

**Branch:** `v2` (baseline `19679c6`)  
**Scope:** Every unresolved issue identified during Phase K with severity, reproduction, evidence, user impact, proposed resolution, and whether it blocks public `ontograph-mcp 2.0.0` release.

## Summary Table

| ID | Issue | Severity | Blocks PyPI / Public Release? |
| --- | --- | --- | --- |
| **K-BLK-1** | Trained GNN / LightGBM model weight redistribution unapproved (`license_commit_verified=False` on `OntoGraph-20K v1.1`) | **HIGH** | **YES (for bundling or auto-downloading weights); NO (for MIT core wheel without weights)** |
| **K-BLK-2** | Native Windows 11 and macOS end-to-end runtime verification not executed on native runners | **HIGH** | **YES (for claiming verified Windows/macOS support); NO (for Linux-verified preview labeled honestly)** |
| **K-BLK-3** | PostHog 73K cold index remains `320.94 s` (`3.99 GiB` peak RSS, `3.95 GiB` DB) | **MEDIUM** | **NO** (progressive availability + exact parity + `quick_check=ok` verified; 1K–20K repos fast) |
| **K-BLK-4** | Free-tier provider throttling & limited live sample size (`48` matched / `96` scheduled; `K-LIVE` `n=6` on 1 model) | **MEDIUM** | **NO** (documented honestly; blocks superiority/market-leadership claims) |
| **K-BLK-5** | OpenCode-only live native post-tool hook verification (`Claude Code` / `Devin` binaries absent; 9 other hosts lack output-replacing hooks) | **MEDIUM** | **NO** (documented per host tier; `ontograph run` CLI fallback works) |
| **K-BLK-6** | Single-seed GNN training (`seed=42`) & non-significant `+0.0065` margin over `lgb_tuned`; `nestjs/nest` train overlap | **LOW–MEDIUM** | **NO** (frozen Phase 1–3 research untouched; overlap corrected in docs/website) |
| **K-BLK-7** | Public PyPI `ontograph-mcp` publication not yet executed; bare PyPI `ontograph` is occupied | **LOW** | **NO (owner-gated release action in Phase L)** |
| **K-BLK-8** | External competitor head-to-head live benchmark not executed | **LOW** | **NO** (no competitor superiority claims made) |
| **K-BLK-9** | Small-repo bug-fix variance (`K-LIVE-1`: `+14.3%` tokens on 38-file repo) | **LOW** | **NO** (large/trace tasks benefit most; guidance skips trivial 1-file reads) |

---

## Detailed Entries

### K-BLK-1 — Model Weight Redistribution & Dataset License Audit
- **Severity:** HIGH
- **Reproduction:** Inspect [`docs/release/licensing_review.md`](../../docs/release/licensing_review.md) and [`docs/release/model_provenance.md`](../../docs/release/model_provenance.md).
- **Evidence:** `license_commit_verified = False` on `12,685` train/val and all `1,892` test rows in `Corpus/OntoGraph-20K-v1.1/source_manifest.json`; `1,216` test rows lack `source_url`; `1,888` lack `issue_url`.
- **User impact:** Trained `.npz`/`.safetensors`/`lightgbm_model.txt` weights cannot be bundled inside the MIT wheel or served from an automatic download URL. Core indexing, AST/graph retrieval, `light_c1` deterministic ranking, terminal compression, and session ledger work without external weights. Users with authorized local bundles can run `ontograph setup-gnn --from <local_dir>`.
- **Proposed resolution:** Keep weights excluded from wheel/sdist (verified: `0` weight files in both `719.92 KiB` wheel and `681.67 KiB` sdist). Complete independent legal/license audit of upstream commit terms (or retrain on strictly license-verified commits in a future research line) before enabling automatic remote weight downloads.
- **Blocks release?** Blocks bundling/auto-downloading model weights (**YES**); does **NOT** block releasing the MIT-licensed `ontograph-mcp` core package with `light_c1` fallback and explicit disclosure.

### K-BLK-2 — Native Windows 11 & macOS Runtime Verification Missing
- **Severity:** HIGH
- **Reproduction:** Check [`.github/workflows/mcp-compat.yml`](../../.github/workflows/mcp-compat.yml) and [`phase_k_platform_matrix.md`](phase_k_platform_matrix.md); run tests on a Linux-only machine.
- **Evidence:** All Phase K runtime tests executed solely on Linux `7.0.0-56-generic` `x86_64`. Windows NTFS junctions/reparse points, mandatory file locks, PowerShell installer execution, Unicode usernames, and macOS Apple Silicon/Intel behavior were not executed on native hosts.
- **User impact:** Uncaught OS-specific issues could occur on native Windows 11 or macOS (WSL2 Ubuntu is recommended for Windows until verified).
- **Proposed resolution:** Run `workflow_dispatch` on `.github/workflows/mcp-compat.yml` (`windows-latest` & `macos-latest`) after owner push, expand it to execute `tests/phase08/test_phase_k_production_readiness.py`, and smoke-test `scripts/install.ps1` on PowerShell 5.1/7.
- **Blocks release?** **YES** for claiming verified Windows/macOS support; **NO** for a Linux-verified release explicitly marking Windows/macOS as `UNVERIFIED`.

### K-BLK-3 — Very-Large Monorepo (73K Files) Cold-Index Wall Time & Footprint
- **Severity:** MEDIUM
- **Reproduction:** Run `.venv/bin/python scratch/profile_k4_posthog.py` against `PostHog/posthog` (`91bf421c...`, `77,780` discovered entries, `72,710` indexed, `833` partial).
- **Evidence:** Improved from `411.39 s` → **`320.94 s`** (`-21.99%`, `sqlite_stage` `231.21 s → 175.43 s` `-24.13%`, `resolve_calls` `103.58 s → 69.86 s` `-32.55%`) with exact graph parity (`835,698` symbols, `1,942,287` canonical edges, `quick_check=ok`, `0` FK violations). However, peak RSS remains `3,994.1 MiB` (`build_symbol_table` jumps `1,428 → 2,978 MiB`) and `index.db` is `3,951.76 MiB` (`edges` `800.4 MiB`, `refs` `564.3 MiB`, `sqlite_autoindex_edges_1` `410.3 MiB`, `extraction_cache` `363.8 MiB`).
- **User impact:** Indexing 73K-file monorepos takes ~5.3 min on CPU and requires ~4 GB RAM and ~4 GB disk (though 1K-file repos cold-index in `1.66 s` / `4.67 MiB` DB, and MCP starts progressively without blocking).
- **Proposed resolution:** Post-2.0 engineering item: stream `build_symbol_table` and compact `edges`/`refs` string columns (`edge_key`/`ref_key` integer/hash IDs or externalized `source_file_id` instead of repeated `source_file` text) to cut both RSS and DB size by ~2–3× without dropping graph fidelity.
- **Blocks release?** **NO** (safe, consistent, crash-recoverable, progressive).

### K-BLK-4 — Free-Tier LLM Rate Limiting & Limited Live Sample Size
- **Severity:** MEDIUM
- **Reproduction:** Inspect `reports/phase08/phase_j_live_runs.jsonl` and `reports/phase08/phase_k_benchmarks.json`.
- **Evidence:** Phase J had `37/96` zero-token provider rate-limit exits plus `6` mid-turn aborts on `opencode/mimo-v2.6-flash-free`; only `48` matched trials formed the clean cohort (`-27.65%` TPST vs `-3.80%` across all 96 trials). Phase K's serial live check (`n=6`, 3s pacing) had `0` rate limits (`6/6` solved).
- **User impact:** Statistical confidence across diverse frontier models (Claude, GPT, Gemini, DeepSeek) is not yet established.
- **Proposed resolution:** Execute a paid/quota-backed multi-model live evaluation in a future benchmark study if approved by owner. Keep both clean-cohort and all-96 metrics published side by side.
- **Blocks release?** **NO** (already transparently disclosed in README, docs, and website).

### K-BLK-5 — Host-Dependent Native Terminal Interception
- **Severity:** MEDIUM
- **Reproduction:** Review `HOST_CAPABILITIES` in [`src/ontograph/intelligence/adapters.py`](../../src/ontograph/intelligence/adapters.py).
- **Evidence:** Only OpenCode `v2.6.6` is live-verified for native `execute.after` output replacement. Claude Code and Devin hooks are generated/unit-tested only (binaries absent locally). Nine other clients lack host APIs to replace built-in shell output before model delivery.
- **User impact:** Users on non-OpenCode clients do not get automatic terminal output replacement without running `ontograph run -- <cmd>`.
- **Proposed resolution:** Test live hooks on Claude Code and Devin once available; keep explicit per-client tier matrix in docs and Phase L onboarding UX.
- **Blocks release?** **NO**.

### K-BLK-6 — Single-Seed GNN & NestJS Historical Split Overlap
- **Severity:** LOW–MEDIUM
- **Reproduction:** Inspect `reports/phase03/test_final_evaluation.md` and `reports/phase08/phase_j_acceptance.md`.
- **Evidence:** `compact_gnn` (`seed=42`) has `+0.0065` nDCG@10 over `lgb_tuned` (95% CI `[-0.0001, +0.0129]`, not significant). `nestjs/nest` appeared in historical v1 docs as "unseen" despite Phase J.5 identifying train-split overlap.
- **User impact:** Historical NestJS live A/B numbers should not be read as out-of-distribution generalization.
- **Proposed resolution:** Corrected in `README.md`, `docs/TECHNICAL_OVERVIEW.md`, `website/src/pages/benchmarks.astro`, and `website/src/components/FrontierBenchmarks.tsx` during Phase K. Multi-seed GNN training remains deferred.
- **Blocks release?** **NO**.

### K-BLK-7 — PyPI Publication Pending Owner Approval
- **Severity:** LOW
- **Reproduction:** Check `install_manifest.json` (`"pypi_published": false`).
- **Evidence:** Bare PyPI `ontograph` is occupied by an unrelated package (`0.4.0`). `ontograph-mcp==2.0.0` is built and verified locally (`719.92 KiB` wheel, `681.67 KiB` sdist) but has not been uploaded.
- **User impact:** Users install from GitHub via `uv tool install "git+https://github.com/itslokeshx/OntoGraph.git"` or local wheel until published.
- **Proposed resolution:** Publish `ontograph-mcp` in Phase L after owner approves release + PyPI trusted publishing.
- **Blocks release?** **NO** (expected pre-release state).

### K-BLK-8 — External Competitors Not Benchmarked Live
- **Severity:** LOW
- **Reproduction:** Inspect Phase J and Phase K benchmark scripts.
- **Evidence:** No head-to-head live benchmark was run against competing MCP/compression tools (no external competitor installs or spend without owner approval).
- **User impact:** No comparative claim against named third-party tools is warranted.
- **Proposed resolution:** Avoid competitor superiority claims; evaluate only with owner approval in a dedicated future benchmark.
- **Blocks release?** **NO**.

### K-BLK-9 — Small-Repo Overhead on Multi-Edit Bug Tasks (`K-LIVE-1`)
- **Severity:** LOW
- **Reproduction:** Run `.venv/bin/python scripts/benchmark_phase_k.py --live-opencode`.
- **Evidence:** On the 38-file synthetic commerce fixture, `K-LIVE-1` (`v2_hybrid`) used `78,825` total tokens vs `68,989` native (`+14.3%`) and `101.37 s` vs `48.11 s` despite invoking `locate_bug` once (`2,836 B`), because the model still ran `glob`, `3× read`, and `4× shell`. Meanwhile `K-LIVE-2` (multi-file trace) used **`32,622` vs `76,644` (`-57.4%` tokens, `-44.5%` wall time)**, and `K-LIVE-3` (trivial 1-file read) correctly skipped OntoGraph (`mcp=0`).
- **User impact:** Savings are strongest on multi-file tracing and larger repositories; tiny repos where agents run multiple follow-up edits/tests can incur small MCP overhead.
- **Proposed resolution:** Keep honest guidance recommending OntoGraph primarily for non-trivial tracing, unfamiliar repos, and noisy logs/tests; do not force MCP on trivial reads.
- **Blocks release?** **NO**.
