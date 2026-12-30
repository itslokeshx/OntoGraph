# Phase P.2 Benchmark Protocol

## Objective
Evaluate end-to-end provider-billed token efficiency, execution latency, and coding correctness of OntoGraph Phase P.2 against Native OpenCode v2.6.6 (`opencode/deepseek-v4.1-flash-free`) under identical, unguided, reproducible conditions.

## Non-Negotiable Fairness Rules
1. **Identical unguided prompts:** Every matched pair shares the exact byte-for-byte prompt (verified by SHA-256). No task prompt mentions OntoGraph, `locate_bug`, or tool preferences.
2. **Fresh isolated sessions & worktrees:** Each trial creates a clean detached Git worktree, fresh isolated XDG config/data/state/cache directories, and a fresh OntoGraph cache copy. Zero `--continue`, zero reused sessions, zero shared session deduplication state.
3. **Counterbalanced ordering:** Matched pairs alternate arm order (`Native -> OntoGraph`, `OntoGraph -> Native`, `Native -> OntoGraph`) to cancel first-run/second-run order bias.
4. **3-way provider token reconciliation:** Every trial reconciles `opencode.db` `session_message` rows against `session_v2` aggregates and `opencode session export <id> --standalone`. Formula: `fresh_input + cache_read + cache_write + output + reasoning` (verified against DeepSeek/OpenCode schema; zero double counting of streaming snapshots).
5. **Cold-start separation:** Cold indexing duration and index disk usage are measured and reported separately from warm-index daily coding sessions.
6. **Zero production mutation:** All Phase P.2 trials run from an isolated wheel installed into `opt-venv/`; `/home/loki/.local/bin/ontograph` (`ontograph-mcp==2.1.0`) and `~/.config/opencode/` remain untouched.
7. **Zero training-set leakage on held-out cohort:** Held-out repos (`fastapi/typer`, `kysely-org/kysely`, `pmndrs/jotai`, `typeorm/typeorm`) were audited against all 29 parquet files in `Corpus/`, `data/`, `reports/phase02/`, `reports/phase03/`, `eval/`, and `benchmarks/` with zero owner/repo hits. All live unseen `typer` commits landed Dec 26–30, 2026.

## Cohorts
- **Development/regression cohort (Drizzle ORM `3bcb6a27`):** `T1` (simple 1-file parser bug), `T2` (complex 3-file SQL literal inlining + MySQL/SingleStore escaping bug), `T5_vague` (symptom-only casing bug; runnable regression pinned to the 5 non-native-sqlite vitest suites because `better-sqlite3@11.10.0` fails to build on Node `v26.15.1`).
- **Unseen held-out cohort (`fastapi/typer`, Dec 2026):** `TY1` (8-source-file cross-layer file parser & Pydantic validator bug), `TY2` (2-source-file `Literal[1, True]` choice & metavar bug), `TY3` (custom parser numeric range/clamping bug).

## Exposure Variants Tested (Drizzle Mini-Ablation)
- `native`: Zero OntoGraph MCP, zero rules, zero plugin hooks.
- `p2_cm`: Code Mode enabled (`codemode: true`), masking OFF.
- `p2_dir`: Direct MCP tools (`codemode: false`), masking OFF, `direct_tools=True` rules.
- `p2_cm_mask`: Code Mode enabled (`codemode: true`), cache-aware checkpoint masking ON (`ONTOGRAPH_OBSERVATION_MASKING=1`).

## Acceptance Gates
- Primary target: `>= 40%` aggregate normalized token reduction per solved bug task vs Native.
- Secondary targets: `>= 40%` fresh-input reduction, `>= 20%` median wall-clock reduction, equal or better correctness, zero false compression (`0/18`) on source reads, `tools/list <= 1,900 B`, inline Markdown `<= 9,800 B`, `SERVER_INSTRUCTIONS <= 160 B`, `torch_loaded=False`, `scipy_loaded=False`.
