# Phase 5E.2 acceptance

**Local implementation complete for the tested paths. Release BLOCKED. LIVE EVALUATION PENDING. EFFICIENCY UNPROVEN.**

The working tree is on phase5e2 at 98a22eeff3a53d1bddce1f90009e7b15cdbbfd6d plus uncommitted changes. Main is unchanged. An upstream tracking entry appeared during the session at the same baseline commit. The agent did not push, fetch, commit or change that upstream. Express master remained clean at 43fca52d28a422c8be48fd489cbd4f2d6152bab6. No installed editor configuration was changed.

See the [audit](phase05e2_root_cause.md), [machine receipt](phase05e2_benchmark.json), [contract](../../docs/contracts/phase05e2_evidence_delivery.md) and [activation, rollback and operator guide](../../docs/phase05e2_opencode.md).

| Gate | Verdict | Scope |
|---|---|---|
| A0 | PASS | Both entry points, red controls, frozen manifest and old stdio replay |
| A | PASS | Exact member lookup, path collision, canonical trace, version change and incremental edits |
| B | PASS | Fixed-list selection 4/4 initial and 3/3 follow-up |
| C | PASS | Real SDK stdio coverage, accounting, handles and clipping on this development replay |
| D | BLOCKED | SDK cold wait and dynamic switching pass. OpenCode connection unresolved |
| E | BLOCKED | SDK errors and recovery pass. Editor behavior remains unverified |
| F | FAIL | Selection target met, dense case faster, sparse and tail regressions remain |
| G1 | PASS | Local checks below including real stdio and loopback HTTP |
| G2 | NOT RUN | New independent benchmark and live trials require separate preparation and authorization |
| G3 | PASS | Local reports, scripts, tests and guide |

## First response

On the four ready initial queries, the GNN ranked the file 2, 3, 2 and 3. The complete 126–222 span was primary in all four balanced and deep answers and all three follow-ups. A temporary core-only wheel selected light_c1 automatically and also recovered all seven. On the frozen old snapshot the order, feature and all four score digests matched across seven searches. The new index changed the candidate order and graph inputs even with the same 77-candidate count on the representative initial request.

| Profile | Median compact bytes before → after | Median estimated tokens before → after | SDK result bytes before → after | Critical lines per initial answer |
|---|---:|---:|---:|---:|
| Minimal | 1,535 → 2,239 | 512 → 746.5 | 1,825 → 2,529 | 0 → 2 of 4 |
| Balanced | 2,177 → 3,647 | 726 → 1,216 | 2,467 → 3,937 | 0 → 4 of 4 |
| Deep | 2,173 → 3,643 | 724.5 → 1,214.5 | 2,463 → 3,933 | 0 → 4 of 4 |
| Custom 1,400 | 2,175 → 3,645 | 725.5 → 1,215.5 | 2,465 → 3,935 | 0 → 4 of 4 |
| Custom 128 | 355 → 355 | 119 → 119 | 645 → 645 | 0 → 0 of 4 |

The denominator is four initial responses per profile, including one repeated query. Balanced increased median estimated input by 490 tokens. Full spans coexist with truncated alternative metadata. Minimal returned 126–171 for the representative query and a continuation. Tiny budgets yielded metadata or BUDGET_EXCEEDED. SDK result sizes use model_dump_json and exclude outer JSON-RPC framing. OpenCode's rendered representation is unknown. These estimates cannot measure agent savings.

## Offline timings

Milliseconds for 30 warm handler samples after a cold call. Nearest-rank p95. Old and revised processes each built isolated indexes. The benchmark enables the internal retrieval receipt and exports only stage numbers. Dense uses light and a tracked archive of src, scripts, tests, docs, README.md, pyproject.toml and website. Ordinary uses Express auto. Empty is a no-hit Express light query. Synthetic cases use two identical function names among Python distractors.

| Workload | Pool | p50 before → after | p95 before → after | Max before → after | Peak MiB before → after |
|---|---:|---:|---:|---:|---:|
| Dense | 144 | 518.05 → 151.21 | 611.02 → 209.99 | 718.41 → 236.92 | 183.62 → 183.83 |
| Ordinary | 77 | 52.85 → 48.02 | 57.00 → 65.43 | 58.18 → 67.07 | 295.71 → 295.63 |
| Empty | 0 | 7.27 → 5.52 | 8.98 → 6.80 | 9.89 → 7.22 | 133.70 → 133.48 |
| 1,000 files | 2 | 10.04 → 8.98 | 11.75 → 13.92 | 11.89 → 16.06 | 102.80 → 102.64 |
| 10,000 files | 2 | 17.92 → 22.02 | 24.36 → 31.41 | 24.40 → 33.82 | 193.36 → 193.50 |

The ready-index cold-model ordinary call took 1,261 → 1,541 ms. Indexing took 1,787 → 1,806 ms. The final fresh CPU stdio session took 1,074 ms to initialize, then 3,186 ms through the first successful call, including the wait and model startup. Baseline returned INTERNAL_ERROR in 7 ms. Disabled indexing returned INDEX_NOT_READY without a cache path. The ordinary evidence bundle p95 was 10.50 ms. Isolated five-file selection p95 was 2.76–9.26 ms across seven lists. These are repeated-query results. The receipt includes cold selector and 1/4/8-worker bursts. The eight-worker ordinary median rose from 716 to 761 ms. A peak observation cannot establish long-term memory stability.

## Verification and reproduction

Run commands from this checkout. Use a fresh temporary output directory. Substituting another installation or task version invalidates paired comparisons.

```sh
export T="$(mktemp -d)"
export EXPRESS=/home/loki/Desktop/testing/express
mkdir "$T/base" "$T/dense"
git archive 98a22ee src | tar -xf - -C "$T/base"
git archive 98a22ee src scripts tests docs README.md pyproject.toml website | tar -xf - -C "$T/dense"
uv run --offline --locked --extra dev --extra mcp ruff check
uv run --offline --locked --extra dev --extra mcp mypy
uv run --offline --locked --extra dev --extra mcp pytest -q -rs
.venv/bin/pytest -q tests/security tests/phase04/test_mcp_server.py tests/phase04/test_phase04f_hardening.py
.venv-ml/bin/python -c 'import sys;sys.path.append(".venv/lib/python3.12/site-packages");import pytest;sys.exit(pytest.main(["-q","-rs","tests/phase04/test_inference_artifacts.py","tests/phase04/test_inference_engine.py","tests/phase04/test_inference_parity_and_live.py","tests/phase05/test_phase2_auto_mode.py","tests/phase05/test_phase5e2.py"]))'
.venv-ml/bin/python scripts/evaluate_phase05e1_retrieval.py --skip-titan --out "$T/dev.json"
.venv/bin/python scripts/profile_phase05e2.py "$EXPRESS"
.venv-ml/bin/python scripts/replay_phase05e2.py "$EXPRESS"
.venv-ml/bin/python scripts/replay_phase05e2.py "$EXPRESS" --disabled
PYTHONPATH="$T/base/src" .venv-ml/bin/python scripts/compare_phase05e2.py "$EXPRESS" "$T/frozen" --build > "$T/before"
.venv-ml/bin/python scripts/compare_phase05e2.py "$EXPRESS" "$T/frozen" > "$T/after"
cmp "$T/before" "$T/after"
.venv-ml/bin/python scripts/benchmark_phase05e2.py "$T/dense" dense
.venv-ml/bin/python scripts/benchmark_phase05e2.py "$EXPRESS" ordinary
.venv-ml/bin/python scripts/benchmark_phase05e2.py "$EXPRESS" empty
```

For baseline handler runs prefix the benchmark commands with PYTHONPATH="$T/base/src". The old stdio receipt was recorded before edits. For repeat stdio comparisons install the archived baseline into an isolated environment so the SDK subprocess also resolves it. For synthetic cases generate unit0.py through unit999.py or unit9999.py with a single function returning its index. Use processBatch returning 1 for indices 0 and 1 and workerN returning N elsewhere. Pass the temporary fixture root and ambiguous to the same benchmark script.

Ruff passed, mypy passed on 114 source files, core passed 251 with 10 missing optional Torch, LightGBM and safetensors skips. The targeted CPU runtime passed 43 including inference artifacts, parity, fallback and routing. The CPU runtime lacks pytest, so its interpreter appended the core site-packages for test tooling only. No model training was run. The separate security, HTTP and MCP subset passed 19. These subsets overlap. Offline wheel installation and stdio replay passed using uv venv, uv pip install --offline --no-deps and locked exported MCP dependencies. The previous development fixture ran 40 queries per mode. Graph recall was 0.85 and hit@1 was 0.65. No independent inference should be drawn from this fixture. All 99 tracked artifact, config and lockfile hashes rechecked unchanged.

## Remaining limits

The selector reads bounded candidate bodies and uses per-file indexed symbol queries. It does not implement an AST block slicer, full cross-file causal inference, or exhaustive handling of conflicting frames in one file. Long source and pathological minified lines may be skipped. The repeat guard uses delivered intervals and opaque handles. Unrelated chat identity is unavailable. Automatic deduplication of normalized searches and arbitrary partial overlaps remains limited. Caches are bounded by fixed entry and mask dimensions. Disk, root changes and cancellation were not exhaustively fault-injected. There is no claim of hard interruption during synchronous native code. The original 584-file profile, full raw wire and client rendering, all historical agent session arguments, ten fresh independently verified tasks, live cost and paired effects remain unverified. No release or general speed claim is justified.

## Local file inventory

- `docs/contracts/phase05e2_evidence_delivery.md`
- `docs/phase05e2_opencode.md`
- `eval/phase05e2/expected.json`
- `eval/phase05e2/queries.json`
- `reports/phase05/phase05e2_acceptance.md`
- `reports/phase05/phase05e2_benchmark.json`
- `reports/phase05/phase05e2_root_cause.md`
- `scripts/benchmark_phase05e2.py`
- `scripts/compare_phase05e2.py`
- `scripts/profile_phase05e2.py`
- `scripts/replay_phase05e2.py`
- `scripts/study_phase05e2.py`
- `src/ontograph/api.py`
- `src/ontograph/context_packing/expansion.py`
- `src/ontograph/context_packing/packers.py`
- `src/ontograph/context_packing/selection.py`
- `src/ontograph/extractors/javascript.py`
- `src/ontograph/index/inventory.py`
- `src/ontograph/index/languages.py`
- `src/ontograph/index/lifecycle.py`
- `src/ontograph/index/pipeline.py`
- `src/ontograph/intelligence/symbols.py`
- `src/ontograph/mcp/client_configs.py`
- `src/ontograph/mcp/handlers.py`
- `src/ontograph/mcp/lifecycle.py`
- `src/ontograph/mcp/server.py`
- `src/ontograph/mcp/workspace_resolver.py`
- `src/ontograph/retrieval/lexical.py`
- `src/ontograph/ui_assets/app.js`
- `src/ontograph/ui_assets/index.html`
- `src/ontograph/ui_server.py`
- `tests/phase05/test_phase5e2.py`
