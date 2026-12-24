# OntoGraph Phase 7 — Universal Cross-IDE Token Compiler Verification Report

- **Branch:** `feat/universal-token-compiler` (branched from `main` `00eace6`)
- **Evaluated Commit (Real-Markdown v2):** `28e51a8` / `f3e631f`
- **Core Verification:**
  - `pytest`: **`332 passed, 11 skipped, 0 failed`** (`.venv/bin/pytest -q -rs`, base zero-PyTorch venv)
  - `ruff check src/ tests/ scripts/run_agy_ab_eval.py`: **`All checks passed!`**
  - `mypy src/`: **`Success: no issues found in 120 source files`**
  - Frozen Phase 3 academic artifacts (`reports/phase03/`, `docs/contracts/phase03*`, `artifacts/models/compact_typed_s42_full_v1/`, `src/ontograph/retrieval/features.py`, `src/ontograph/graph/ontology.py`): **`0` bytes diff** vs `main`
  - Pure-NumPy `compact_gnn` default runtime: **`backend=numpy`, `torch_imported=False`**
  - Client restoration: `agy mcp` restored to `disabled`; zero temporary `GEMINI.md` files left in target workspaces.

---

## 1. Commits Landed on `feat/universal-token-compiler`

| Commit | Phase | Summary |
|---|---|---|
| `e14bc8e` | **7.1** | Structural passive-type/generated-file filter, concave knapsack (`cost**0.35`) with second-pass fill, 3-pass stopword-aware AST branch folding, and `deep`-mode 3-tier `COMPLETE FILE` + file skeleton delivery (`tests/phase07/test_phase71_one_shot_compiler.py`) |
| `08dc78d` | **7.2** | Token-Native Markdown wire renderer (`markdown_renderer.py`, `-28%+` BPE tokens vs escaped JSON) and cross-tool session delivery memory (`ALREADY DELIVERED` / repeat-query / duplicate-edge guards) (`tests/phase07/test_phase72_markdown_and_antichurn.py`) |
| `42a90b9` | **7.3** | Single-scan FTS5 (`all_bm25_by_id`), `O(1)` boundary `_field_mask` with `sha256` cache + `skip_bits`, cached OGCSR graph reuse across turns, and indexed intra-file callee SQL (`tests/phase07/test_phase73_fast_retrieval.py`) |
| `06cca44` / `4a4f972` | **7.4** | Compact 3-tool MCP profile (`locate_bug`, `inspect_symbol`, `expand_context`: `2,101 B` vs `5,017 B`, `-58.1%`), STDIO session-scope anti-churn fix, and universal cross-IDE rules generator (`ontograph setup --install-rules` for all 13 clients) (`tests/phase07/test_phase74_compact_profile_and_rules.py`) |
| `28e51a8` | **7.4 bugfix** | Fixed `WorkspaceStateRegistry.get_or_create` dropping `wire_format` and `tool_profile` in `--workspace auto` mode, and prevented `locate_bug(task_type="architecture", query=...)` from discarding non-empty queries |
| `f3e631f` | **7.5** | Added blind `.git`-stripped unseen task manifests (`benchmarks/unseen_nestjs_tasks.json`, `benchmarks/unseen_sqlalchemy_tasks.json`) and initial A/B receipts |

---

## 2. Offline Structural & Performance Receipts (Phases 7.1–7.4)

| Metric | Pre-v2 (`00eace6`) | v2 (`28e51a8`) | Delta | Receipt |
|---|---:|---:|---:|---|
| MCP `tools/list` total bytes (`full` vs `compact`) | `5,017 B` (7 tools) | **`2,101 B` (3 tools)** | **`-58.1%`** (`-65.7%` schemas) | `offline_schema_and_profile.json` |
| 75K PostHog warm `locate_bug` (`task1`) | `4,604 ms` | **`2,029 ms`** | **`2.27×` faster** | Phase 7.3 live probe |
| 75K PostHog warm `locate_bug` (`task2`) | `4,952 ms` | **`2,453 ms`** | **`2.02×` faster** | Phase 7.3 live probe |
| 75K PostHog warm `locate_bug` (`task3`) | `3,681 ms` | **`2,219 ms`** | **`1.66×` faster** | Phase 7.3 live probe |
| AST folding trigger rate (75K PostHog oversized fns) | `0/10` (`0%`) | **`3/3` (`100%`)** | **`+100 pp`** | Phase 7.3 live probe |
| Passive interface/type spans selected on bug queries | Present | **`0`** | Fixed | Phase 7.1 unit + 75K probe |
| Unseen `nestjs/nest` (`2,761` TS files) cold index | — | **`16.75 s`**, `136,626` nodes, `6,594` call edges, `298.6 MiB` RSS | `0` failed, `torch=False` | `nestjs_indexing_metrics.json` |
| Unseen `sqlalchemy/sqlalchemy` (`697` Py files) cold index | — | **`22.12 s`**, `134,691` nodes, `13,377` call edges, `316.8 MiB` RSS | `0` failed, `torch=False` | `sqlalchemy_indexing_metrics.json` |

---

## 3. Live Headless `agy` Blind A/B Validation (`gemini-helium-medium`, `.git`-Stripped)

All live trials ran sequentially with `--model gemini-helium-medium --mode plan --output-format stream-json --no-server --disable-slash-commands --dangerously-skip-permissions`, OntoGraph served from the zero-PyTorch base venv (`.venv/bin/ontograph`, Pure-NumPy `compact_gnn`, `--budget deep --wire-format markdown --tool-profile compact`), and opt-in `GEMINI.md` rules applied strictly to assisted arms (`guided` and `unguided`) and removed for `baseline`.

### 3A. Scale Curve Across All Three Repositories (Real Token-Native Markdown, `28e51a8` / `f3e631f`)

| Repository (Scale & Split) | Runs (`OK`) | Arm | Fresh Input (`input_tokens`) | Cumulative Input (`in + cache`) | Total (`in + out`) | Wall Sec | Native Calls | MCP Calls | Unguided Call-1 Adoption | Correctness |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`sqlalchemy/sqlalchemy`** (`697` files, **Unseen Python Holdout**) | `6/6` | `baseline` | `31,060` | `84,554` | `36,606` | `27.0s` | `6.0` | `0.0` | `0%` | `1.000` |
| | | `guided` | **`30,744` (`-1.0%`)** | `121,366` (`+43.5%`) | `37,152` (`+1.5%`) | `42.2s` (`+56.2%`) | `9.5` (`+58.3%`) | `2.0` | — | `1.000` |
| | | `unguided` | `42,213` (`+35.9%`) | `128,594` (`+52.1%`) | `48,667` (`+33.0%`) | `40.9s` (`+51.2%`) | `8.0` (`+33.3%`) | `1.0` | **`100%` (`2/2`)** | `1.000` |
| **`nestjs/nest`** (`2,761` files, **Unseen TypeScript Holdout**) | `6/6` | `baseline` | `39,966` | `141,866` | `44,276` | `31.5s` | `13.5` | `0.0` | `0%` | `1.000` |
| | | `guided` | **`35,789` (`-10.4%`)** | `165,318` (`+16.5%`; Task 1 **`-9.9%`**) | **`41,332` (`-6.7%`)** | `40.8s` (`+29.6%`) | **`6.5` (`-51.9%`)** | `9.0` | — | `1.000` |
| | | `unguided` | **`35,532` (`-11.1%`)** | `164,990` (`+16.3%`) | **`40,722` (`-8.0%`)** | `38.6s` (`+22.5%`) | **`8.0` (`-40.7%`)** | `2.5` | **`100%` (`2/2`)** | `1.000` |
| **`PostHog/posthog`** (`73,771` files, **75K Dev-Diagnostic Before/After**) | `18/18` | `baseline` | `46,735` | `252,669` (`med 232,582`) | `53,862` | `44.2s` | `11.0` | `0.0` | `0%` | `0.990` |
| | | `guided` | **`35,532` (`-24.0%`)** | **`241,468` (`-4.4%`, `med 227,614`)** | **`42,035` (`-22.0%`)** | `46.2s` (`+4.5%`) | **`4.8` (`-56.1%`)** | `2.2` | — | **`1.000`** (`+1.0%`) |
| | | `unguided` | `51,064` (`+9.3%`) | `255,026` (`+0.9%`, **`med 207,654` `-10.7%`**) | `57,727` (`+7.2%`) | **`42.4s` (`-4.1%`)** | **`6.7` (`-39.4%`)** | `1.0` | **`100%` (`6/6`)** | **`1.000`** (`+1.0%`) |

*(Sources: [unseen_sqlalchemy_md_ab/ab_report.md](unseen_sqlalchemy_md_ab/ab_report.md), [unseen_nestjs_md_ab/ab_report.md](unseen_nestjs_md_ab/ab_report.md), [posthog_75k_v2_ab/ab_report.md](posthog_75k_v2_ab/ab_report.md).)*

### 3B. Direct Before-vs-After Comparison on 75K `PostHog/posthog` (Dev Diagnostic Only)

| 75K PostHog Metric (Overall Equal-Weighted) | Pre-v2 `guided` (`93fee28`, 7-tool JSON) | v2 `guided` (`28e51a8`, 3-tool MD + rules) | Pre-v2 → v2 Change |
|---|---:|---:|---:|
| Fresh input (`input_tokens`) | `57,859` (`+29.5%` vs base) | **`35,532` (`-24.0%` vs base)** | **`-38.6%` (`-22,327` tokens)** |
| Total tokens (`input + output`) | `64,663` (`+25.7%` vs base) | **`42,035` (`-22.0%` vs base)** | **`-35.0%` (`-22,628` tokens)** |
| Cumulative input (`input + cache_read`) | `266,788` (`-6.7%` vs base) | **`241,468` (`-4.4%` vs base)** | **`-9.5%` (`-25,320` tokens)** |
| Output / Thinking tokens | `6,804` / `3,624` | **`6,503` (`-8.8%`) / `3,384` (`-9.8%`)** | **`-4.4%` / `-6.6%`** |
| Wall-clock duration (mean / median) | `64.45s` (`+42.0%`) / `48.74s` | **`46.16s` (`+4.5%`) / `42.85s`** | **`-28.4%` (`-18.3s`)** |
| MCP calls / Schema reads | `4.78` / `5.44` | **`2.17` / `2.83`** (`unguided: 1.00 / 2.00`) | **`-54.6%` / `-48.0%`** |
| Unguided Call-1 adoption | `0.0%` (`0/9` runs) | **`100.0%` (`6/6` runs)** | **`+100.0 pp`** |
| Correctness score | `1.000` | **`1.000`** (vs `0.990` baseline) | Maintained (`+1.0%` vs base) |

Per-task highlights on 75K PostHog (`28e51a8`):
- **`task1_python_backend` (`guided`):** **`-47.1%` fresh input**, **`-43.9%` total tokens**, **`-10.1%` cumulative input**, **`-21.4%` faster** (`37.9s` vs `48.2s`), **`-64.7%` native calls**, and **`1.000` vs `0.969` correctness**.
- **`task2_ts_frontend` (`unguided`):** **`-4.4%` cumulative input**, **`-46.9%` native calls**, `1.00` MCP call, `44.97s` vs `44.32s`.
- **`task3_cross_boundary` (`guided`):** **`-30.9%` fresh input**, **`-28.5%` total tokens**, **`-20.8%` thinking tokens**, **`-47.1%` native calls**; `unguided` ran **`-9.7%` faster** (`36.2s` vs `40.0s`).

### 3C. Natural Live Ablation: Escaped JSON Fallback (`4a4f972`) vs Token-Native Markdown (`28e51a8`)

Catching the `WorkspaceStateRegistry.get_or_create` bug midway through Phase 7.5 produced a direct live ablation on the exact same unseen tasks (same `compact` 3-tool profile and `GEMINI.md` rules, differing only in escaped JSON vs real Token-Native Markdown):

| Unseen Repo (`guided` arm) | Escaped JSON Fallback (`4a4f972`, 12 runs) | Real Token-Native Markdown (`28e51a8`, 6 runs) | Markdown Impact |
|---|---:|---:|---:|
| **`nestjs/nest`** (`2,761` files) | `in=46,977`, `cumul=262,593`, `mcp=10.8` | **`in=35,789`, `cumul=165,318`, `mcp=9.0`** | **`-23.8%` fresh, `-37.0%` cumulative** |
| **`sqlalchemy/sqlalchemy`** (`697` files) | `in=37,821`, `cumul=186,032`, `mcp=11.0` | **`in=30,744`, `cumul=121,366`, `mcp=2.0`** | **`-18.7%` fresh, `-34.8%` cumulative, `-81.8%` MCP calls** |

---

## 4. Honest Limitations & Remaining Bottlenecks

1. **Small/well-known repos (`< 1,000` files, e.g., SQLAlchemy `697` files):** Native `baseline` solves both SQLAlchemy tasks in `4.5` LLM steps (`27.0s`, `84.6k` cumulative input). Because `agy` lazy-loads MCP schemas via `read_file` on Turn 1 (`+1` full LLM step, `+25–35k` cached prefix replay), OntoGraph cannot beat native `grep` on cumulative input or latency on sub-1K-file repos — even when fresh input drops (`-1.0%` on SQLAlchemy, `-10.4%` on NestJS). OntoGraph's net token and latency advantage scales monotonically with repository size (`697 → 2,761 → 73,771` files) and reaches clear net wins on multi-thousand to 75K+ file monorepos.
2. **Lazy-schema client tax in `agy` CLI:** Unlike eager MCP clients (OpenCode, Claude Code, Cursor, VS Code), `agy` executes `read_file` on `instructions.md` + `<tool>.json` in an extra turn (`+1` LLM step, `2–4` schema reads) before Call 1. Even with the compact 3-tool profile (`-58.1%` bytes), that extra round-trip adds `+1` cached-prefix replay to every assisted session in `agy`.
3. **Guided over-polling on deep call chains:** On `nestjs_task2` (`guided`), explicit `"use ontograph mcp"` wording still nudged the agent into `17` MCP calls (cutting native calls `-90%` to `1`, but increasing cumulative input `+65.8%`), whereas `unguided` (using only `GEMINI.md` rules) stopped at `4` MCP calls (`+2.9%` fresh input, `-60%` native calls). Users get better efficiency from standard IDE rules (`--install-rules`) than from manually instructing the agent to use MCP on every step.
4. **Occasional test-file reads and cache-variance outliers:** On one `unguided` run each in PostHog (`task3` rep 1) and SQLAlchemy (`task1` rep 1), a single cache-miss / broad native read spiked `input_tokens`, pushing `unguided` mean fresh input above `baseline` even while `unguided` median cumulative input on PostHog beat `baseline` by `-10.7%`.
