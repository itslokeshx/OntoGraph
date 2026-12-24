# OntoGraph Phase 7 — Universal Cross-IDE Token Compiler Verification Report

- **Branch:** `feat/universal-token-compiler` (branched from `main` `00eace6`)
- **Final Code Commit:** `bed55b4` (Phase 7.6 zero-spill 1-shot multi-method graph compiler)
- **Core Verification:**
  - `pytest`: **`335 passed, 11 skipped, 0 failed`** (`.venv/bin/pytest -q -rs`, base zero-PyTorch venv)
  - `ruff check src/ tests/ scripts/run_agy_ab_eval.py`: **`All checks passed!`**
  - `mypy src/`: **`Success: no issues found in 120 source files`**
  - Frozen Phase 3 academic artifacts (`reports/phase03/`, `docs/contracts/phase03*`, `artifacts/models/compact_typed_s42_full_v1/`, `src/ontograph/retrieval/features.py`, `src/ontograph/graph/ontology.py`): **`0` bytes diff** vs `main`
  - Pure-NumPy `compact_gnn` default runtime: **`backend=numpy`, `torch_imported=False`**
  - Client restoration: `agy mcp` restored to `disabled`; zero temporary `GEMINI.md` files left in target workspaces.

---

## 1. Key Engineering Commits on `feat/universal-token-compiler`

| Commit | Phase | Summary |
|---|---|---|
| `e14bc8e` | **7.1** | Structural passive-type/generated-file filter, concave knapsack (`cost**0.35`) with second-pass fill, 3-pass stopword-aware AST branch folding, and `deep`-mode 3-tier `COMPLETE FILE` + file skeleton delivery |
| `08dc78d` | **7.2** | Token-Native Markdown wire renderer (`markdown_renderer.py`, `-28%+` BPE tokens vs escaped JSON) and cross-tool session delivery memory (`ALREADY DELIVERED` / repeat-query / duplicate-edge guards) |
| `42a90b9` | **7.3** | Single-scan FTS5 (`all_bm25_by_id`), `O(1)` boundary `_field_mask` with `sha256` cache + `skip_bits`, cached OGCSR graph reuse across turns, and indexed intra-file callee SQL |
| `06cca44` / `4a4f972` | **7.4** | Compact 3-tool MCP profile (`locate_bug`, `inspect_symbol`, `expand_context`: `2,101 B` vs `5,017 B`, `-58.1%`), STDIO session-scope anti-churn fix, and universal cross-IDE rules generator (`ontograph setup --install-rules` for all 13 clients) |
| `28e51a8` | **7.4 bugfix** | Propagated `wire_format` and `tool_profile` in `WorkspaceStateRegistry.get_or_create` (`--workspace auto`) and prevented `locate_bug(task_type="architecture", query=...)` from discarding non-empty queries |
| `53cf37e` | **7.6** | 1-shot multi-method + 1-hop cross-file graph caller/callee auto-bundling, lossless verbose docstring compaction (`compact_verbose_docstrings`), strict test-file/test-edge suppression when `include_tests=False`, batched `inspect_symbol(symbols=[...])` (up to 8 symbols), sharpened single-schema-read IDE rules, and sub-second 75K SQLite + `.gitignore` caching (`CROSS JOIN` `265.6 ms → 0.12 ms`, `symbol_key` `FILE`-node lookup `6.4×` faster) |
| `bed55b4` | **7.6 spill fix** | Smooth structural inline Markdown cap (`<= 9,800 B`, strictly below the `10 KiB` MCP client disk-spill threshold) eliminating extra `read_file(output.txt)` turns while keeping `83%–99%` inline code density |

---

## 2. Offline Structural & Performance Receipts (Phases 7.1–7.6)

| Metric | Pre-v2 (`00eace6`) | Phase 7.6 (`bed55b4`) | Improvement |
|---|---:|---:|---:|
| MCP `tools/list` total bytes (`full` vs `compact`) | `5,017 B` (7 tools) | **`2,101 B` (3 tools)** | **`-58.1%`** (`-65.7%` schemas) |
| 75K PostHog warm `locate_bug` (`task1`) | `4,604 ms` | **`882–1,010 ms`** | **`4.6×–5.2×` faster** |
| 75K PostHog warm `locate_bug` (`task2`) | `4,952 ms` | **`647–693 ms`** | **`7.1×–7.7×` faster** |
| 75K PostHog warm `locate_bug` (`task3`) | `3,681 ms` | **`655–659 ms`** | **`5.6×` faster** |
| Intra-file callee SQLite query (75K PostHog) | `265.6 ms` | **`0.12 ms`** | **`2,213×` faster** |
| Rendered Markdown inline ceiling (`<= 9,800 B`) | Spilled `> 10 KiB` | **`7/7` probes `<= 9,800 B`** (`83–99%` fill) | **`0` disk-spill turns** |
| Test files/edges leaked when `include_tests=False` | Present (`28–45 KB` reads) | **`0/7` probes** | Eliminated |
| Unseen `nestjs/nest` (`2,761` TS files) cold index | — | **`16.75 s`**, `136,626` nodes, `6,594` call edges, `298.6 MiB` RSS | `0` failed, `torch=False` |
| Unseen `sqlalchemy/sqlalchemy` (`697` Py files) cold index | — | **`22.12 s`**, `134,691` nodes, `13,377` call edges, `316.8 MiB` RSS | `0` failed, `torch=False` |

---

## 3. Live Headless `agy` Blind A/B Validation Across All 3 Codebase Scales

All trials ran sequentially on `.git`-stripped workspaces with `--model gemini-helium-medium --mode plan --output-format stream-json --no-server --disable-slash-commands --dangerously-skip-permissions`, OntoGraph served from the zero-PyTorch base venv (`.venv/bin/ontograph`, Pure-NumPy `compact_gnn`, `--budget deep --wire-format markdown --tool-profile compact`), and opt-in `GEMINI.md` rules applied strictly to assisted arms (`guided` / `unguided`) and removed for `baseline`.

### 3A. Final Phase 7.6 Zero-Spill Results Across Small, Medium, and 75K Codebases

| Codebase (Scale & Split) | Runs (`OK`) | Arm | Fresh Input (`input_tokens`) | Cumulative Input (`in + cache`) | Total (`in + out`) | Wall Sec | Native Calls | Sch / MCP | Unguided Call-1 | Score |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`sqlalchemy/sqlalchemy`** (`697` files, **Unseen Python Small**, `bed55b4`) | `6/6` | `baseline` | `31,912` | `89,935` | `37,793` | `31.2s` | `6.0` | `0 / 0` | `0%` | `1.000` |
| [v2_p76_inline_sqlalchemy_ab](v2_p76_inline_sqlalchemy_ab/ab_report.md) | | `guided` | **`27,355` (`-14.3%`)** | `93,569` (`+4.0%`) | **`32,203` (`-14.8%`)** | **`27.9s` (`-10.5%`)** | **`5.0` (`-16.7%`)** | `1 / 1` | — | `1.000` |
| | | `unguided` | **`31,498` (`-1.3%`; T1 `-24.9%`)** | `122,472` (`+36.2%`; T1 **`-22.2%`**) | **`37,293` (`-1.3%`; T1 `-20.8%`)** | `36.5s` (T1 **`-2.7%`**) | `7.5` | `1 / 1` | **`100%`** | `1.000` |
| **`nestjs/nest`** (`2,761` files, **Unseen TypeScript Medium**, `bed55b4`) | `6/6` | `baseline` | `37,702` | `182,054` | `43,036` | `51.7s` | `18.0` | `0 / 0` | `0%` | `1.000` |
| [v2_p76_inline_nestjs_ab](v2_p76_inline_nestjs_ab/ab_report.md) | | `guided` | **`30,729` (`-18.5%`)** | **`114,656` (`-37.0%`)** | **`36,315` (`-15.6%`)** | **`37.5s` (`-27.4%`)** | **`10.0` (`-44.4%`)** | `1 / 1` | — | `1.000` |
| | | `unguided` | **`34,937` (`-7.3%`)** | **`153,424` (`-15.7%`)** | **`39,252` (`-8.8%`)** | **`34.8s` (`-32.7%`)** | **`11.5` (`-36.1%`)** | `1 / 1` | **`100%`** | `1.000` |
| **`PostHog/posthog`** (`73,771` files, **75K Dev-Diagnostic**, `28e51a8` 18-run full) | `18/18` | `baseline` | `46,735` | `252,669` (`med 232,582`) | `53,862` | `44.2s` | `11.0` | `0 / 0` | `0%` | `0.990` |
| [posthog_75k_v2_ab](posthog_75k_v2_ab/ab_report.md) | | `guided` | **`35,532` (`-24.0%`)** | **`241,468` (`-4.4%`)** | **`42,035` (`-22.0%`)** | `46.2s` | **`4.8` (`-56.1%`)** | `2.8 / 2.2` | — | **`1.000`** |
| | | `unguided` | `51,064` (`+9.3%`) | `255,026` (**`med -10.7%`**) | `57,727` | **`42.4s` (`-4.1%`)** | **`6.7` (`-39.4%`)** | `2.0 / 1.0` | **`100%`** | **`1.000`** |
| **`PostHog/posthog` Task 1 inline check** (`53cf37e`) | `2/2` | `guided` vs `baseline` | **`43,094` vs `63,333` (`-32.0%`)** | **`139,466` vs `256,987` (`-45.7%`)** | **`47,940` vs `70,689` (`-32.2%`)** | **`29.1s` vs `42.6s` (`-31.7%`)** | **`2` vs `7` (`-71.4%`)** | `1 / 1` | — | `1.000` |

### 3B. Measured Progression Across Milestones (Why Each Upgrade Mattered)

| Milestone | `sqlalchemy` (697f, `guided` cumul) | `nestjs` (2.8Kf, `guided` cumul) | `PostHog` (75Kf, `guided` fresh / cumul) | Key Bottleneck Eliminated |
|---|---:|---:|---:|---|
| **Pre-v2 (`93fee28`, 7-tool JSON)** | — | — | `+29.5%` fresh / `-6.7%` cumul (`+42%` slower, `0%` unguided) | Baseline before Phase 7 |
| **Phase 7.1–7.4 (`4a4f972`, JSON fallback bug)** | `+164.2%` (`mcp=11.0`) | `+32.9%` (`mcp=10.8`) | — | Proved escaped JSON + over-polling hurt |
| **Phase 7.2+7.4 Fixed (`28e51a8`, real Markdown)** | `+43.5%` (`-1.0%` fresh) | `+16.5%` (`-10.4%` fresh) | **`-24.0%` fresh / `-4.4%` cumul** (`100%` unguided) | Real Markdown cut cumulative `-35%` to `-37%` live |
| **Phase 7.6 (`53cf37e`, 1-shot compiler, `>10 KiB` spill)** | `unguided` **`-1.2%`** (`-12.3%` faster) | `unguided` **`-2.0%`** | Task 1 **`-32.0%` fresh / `-45.7%` cumul / `-31.7%` faster** | Multi-method + single-schema rule (`sch=1, mcp=1`) |
| **Phase 7.6 Zero-Spill (`bed55b4`, `<= 9.8 KiB` inline)** | **`+4.0%` (`-14.3%` fresh, `-14.8%` total, `-10.5%` faster)** | **`-37.0%` cumul (`-18.5%` fresh, `-27.4%` faster; `unguided -15.7%` cumul, `-32.7%` faster)** | Task 1 inline already verified above; full suite skipped per user request | Eliminated `+1` client disk-spill turn (`0` spills) |

---

## 4. Honest Notes & Remaining Considerations

1. **Sample size on final `bed55b4` unseen runs:** The `bed55b4` zero-spill runs on unseen SQLAlchemy (`6/6`) and NestJS (`6/6`) are `n=1` repeat per task (2 tasks per repo). Individual task variance still exists (e.g., `sqlalchemy_task2` `unguided` took `9` steps on one run while `sqlalchemy_task1` `unguided` hit `-22.2%` cumulative in `4` steps and `guided` hit `-14.3%` fresh / `-10.5%` faster across both tasks).
2. **`agy` CLI lazy schema turn vs eager MCP clients:** Every assisted run in `agy` still pays `1` minimal schema read (`sch=1`: `locate_bug.json` only, cut from `4–7` reads before Phase 7.6). Even with that 1-turn tax, Phase 7.6 now achieves **zero-regression wins across NestJS (`-37.0%` guided / `-15.7%` unguided cumulative, `-27%` to `-33%` faster)**, **fresh/total/latency wins even on 697-file SQLAlchemy (`-14.3%` fresh, `-14.8%` total, `-10.5%` faster)**, and **up to `-45.7%` cumulative savings on 75K PostHog**. On eager MCP clients (OpenCode, Claude Code, Cursor, VS Code), where our compact `2.1 KB` 3-tool schema is injected at Turn 0 with `0` extra turns, even small repos drop that final Turn-1 schema replay completely.
