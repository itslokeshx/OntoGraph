# OntoGraph Frontier Upgrade — Final Verification Report

- **Branch:** `phase6-frontier` (branched from `origin/main` `37189ad`; **not** pushed or merged into `main`)
- **Scope Executed:** Track A (`P0` + `P1`) and Track B (`R0` infrastructure + inference-time controls + `R1` fusion ablation).
- **Deferred Scope (out of scope for this run):** `P2` (`Model2Vec`, def-use slicing), `R2` (`features-v2` symbol GNN), and `R0` 5-model retrained GPU run (`PENDING_GPU_TRAINING` — see exact command below).
- **Frozen Phase 3 Integrity:** `git diff --stat -- reports/phase03 docs/contracts/phase03* artifacts/models/compact_typed_s42_full_v1 src/ontograph/retrieval/features.py src/ontograph/graph/ontology.py src/ontograph/training/schema.py` is **empty (0 bytes diff)**.

---

## Commits on `phase6-frontier`

1. `3e853ea` — `feat(p0): pure-numpy gnn, behavioral handler selection, and cross-boundary linking`
2. `977d38a` — `feat(p1): parallel merkle sync, ast folding, polyglot calls/scip, and lean mcp`
3. `c5a7628` — `exp(phase06): r1 gnn+lgb fusion ablation, r0 causal controls, and multiseed harness`
4. Final commit (this report) — `docs(phase06): add frontier upgrade verification report`

---

## Before vs. After Measured Results

### Stage 1 — Track A `P0`: Pure-NumPy `compact_gnn`, Behavioral Selection & Cross-Boundary Linking

Receipt: [p0_numpy_gnn_parity_and_perf.json](file:///home/loki/Code/OntoGraph/reports/phase06_research/p0_numpy_gnn_parity_and_perf.json)

| Metric | Before (PyTorch) | After (Pure-NumPy Default) | Gate | Status |
|---|---:|---:|---|---|
| Max abs diff vs PyTorch (`1,951` val graphs) | — | `2.44e-06` (`p99=1.31e-06`, `mean=4.24e-07`) | `< 1e-5` | PASS |
| Cold model init (`.venv-ml`) | `1,113.52 ms` | `10.27 ms` (`108.41×` faster) | `< 25 ms` | PASS |
| Cold model init (base `.venv`, no torch) | N/A (failed/fell back) | `10.54 ms` | `< 25 ms` | PASS |
| Warm inference latency (`32`-node graph) | — | `1.28 ms` mean / `1.41 ms` p95 | — | PASS |
| Warm latency (`1,951` val graphs) | `33.56 ms` p95 | `33.43 ms` p95 | parity | PASS |
| Steady RSS / `VmHWM` (base `.venv`) | `349–831 MiB` (torch) | `63.36 MiB` (`115.04 MiB` full MCP server) | `< 180 MiB` | PASS |
| `torch` imported on default inference/MCP path | `True` | `False` | `False` | PASS |

### Stage 2 — Track A `P1`: Fast 50K Sync, AST Folding, Polyglot Calls/SCIP & Lean MCP

Receipts: [p1_50k_sync_benchmark.json](file:///home/loki/Code/OntoGraph/reports/phase06_research/p1_50k_sync_benchmark.json), [p1_poly10k_calls_benchmark.json](file:///home/loki/Code/OntoGraph/reports/phase06_research/p1_poly10k_calls_benchmark.json), [p1_mcp_schema_and_determinism.json](file:///home/loki/Code/OntoGraph/reports/phase06_research/p1_mcp_schema_and_determinism.json)

| Metric | Before | After | Gate | Status |
|---|---:|---:|---|---|
| 50K cold index (packed CAS + bulk FTS5) | `25,311 ms` | `13,703.65 ms` internal / `13,952.30 ms` wall (`1.85×` faster) | `< 15,000 ms` | PASS |
| 50K 1-file body `dirty_paths` (run 1) | `5,561 ms` | `61.64 ms` internal / `87.46 ms` wall (`63×` faster wall) | `< 150 ms` | PASS |
| 50K 1-file body `dirty_paths` (run 2) | `5,561 ms` | `107.30 ms` internal / `131.60 ms` wall | `< 150 ms` | PASS |
| 50K `source_cas` (cold) | `4,434 ms` | `476.56 ms` (`9.3×` faster) | — | PASS |
| 50K `parse_and_extract` (cold) | `5,970 ms` | `2,147.20 ms` (`2.78×` faster) | — | PASS |
| 50K `graph_compile` (1-file body edit) | `448 ms` | `1.32–1.43 ms` (`payload_reused=True`) | — | PASS |
| 50K incremental == fresh full (logical) | — | `True` (`50,000` files, `100,002` nodes, `100,001` edges, identical SHA-256 hashes) | `True` | PASS |
| `poly10k` trusted call edges (`10,000` files) | `0` | `5,000` (`1,000` each: `cpp`, `go`, `java`, `php`, `rust`) in `4,670.28 ms` | `> 0` | PASS |
| MCP schema + descriptions + instructions | `10,098 B` | `5,022 B` (`4,225` + `411` + `386`, `-50.3%`) | `< 6,500 B` | PASS |
| MCP 2-run byte determinism | — | `True` (`sha256=1f0cf0059bec...`) | `True` | PASS |

Note: `50K` 1-file structural edit (adding a new symbol) took `551.99 ms` internal / `583.28 ms` wall because `compile_ogcsr_generation` recompiles OGCSR topology (`499.17 ms`). Also note that `incremental_equals_full` comparing raw `topology_sha256` was `False` due to SQLite autoincrement rowids in `node_ids.u64`, while exact logical equality (`files`, `inventory`, sorted `(kind, symbol_key)` nodes, sorted `(src_key, dst_key, family, confidence, trusted)` edges) is `True`.

### Stage 3 — Track B `R0` (Causal Controls & Harness) and `R1` (`compact_gnn + lgb_tuned` Fusion)

Receipts: [r0_multiseed_and_controls.md](file:///home/loki/Code/OntoGraph/reports/phase06_research/r0_multiseed_and_controls.md), [r0_multiseed_and_controls.json](file:///home/loki/Code/OntoGraph/reports/phase06_research/r0_multiseed_and_controls.json), [r1_gnn_lgb_fusion.md](file:///home/loki/Code/OntoGraph/reports/phase06_research/r1_gnn_lgb_fusion.md), [r1_gnn_lgb_fusion.json](file:///home/loki/Code/OntoGraph/reports/phase06_research/r1_gnn_lgb_fusion.json)

Frozen held-out test set (`n=1,892`: `1,890` succeeded, `2` failed; `914` clusters via `canonical_repo_fallback` because `pyarrow` is not installed in `.venv-ml`; `2,000` paired cluster bootstrap resamples; `SHA256SUMS` verified):

| Model / Variant | Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 | Anchor Ret. |
|---|---:|---:|---:|---:|---:|---:|
| `bm25` | 0.4228 | 0.7574 | 0.8462 | 0.5720 | 0.5487 | 1.0000 |
| `graph_assisted_c1` | 0.4218 | 0.7579 | 0.8462 | 0.5717 | 0.5490 | 1.0000 |
| `lgb_tuned` (anchor-protected) | 0.4968 | 0.8018 | 0.8774 | 0.6319 | 0.6047 | 1.0000 |
| `mlp_control` (raw logits) | 0.4873 | 0.7997 | 0.8795 | 0.6262 | 0.6013 | 0.9482 |
| `compact_typed_s42_full_v1` (Torch, raw) | 0.4963 | 0.8087 | 0.8922 | 0.6345 | 0.6117 | 0.9446 |
| `compact_gnn` (Pure-NumPy, raw) | 0.4963 | 0.8087 | 0.8916 | 0.6345 | 0.6116 | — |
| `primary_typed_s42_full_v1` (raw) | 0.4905 | 0.8029 | 0.8901 | 0.6290 | 0.6054 | 0.9434 |
| `compact_v1_homogenized_infer` | 0.4715 | 0.7891 | 0.8742 | 0.6110 | 0.5888 | 0.9867 |
| `compact_v1_edge_shuffled_infer` | 0.4820 | 0.8013 | 0.8832 | 0.6222 | 0.5977 | 0.9373 |
| `compact_v1_drop_edges_infer` | 0.4752 | 0.7801 | 0.8658 | 0.6120 | 0.5833 | 0.9614 |
| `R1 fused` (`0.35*gnn + 0.65*lgb`, protected) | 0.4979 | 0.8039 | 0.8874 | 0.6354 | 0.6117 | 1.0000 |

- **Inference-time causal evidence (`nDCG@10` paired 95% CIs vs `compact_typed_s42_full_v1`):**
  - vs `lgb_tuned`: **`+0.0069 [+0.0003, +0.0130]`**
  - vs `mlp_control`: **`+0.0103 [+0.0044, +0.0160]`**
  - vs `graph_assisted_c1`: **`+0.0626 [+0.0547, +0.0703]`**
  - vs `homogenized_infer`: **`+0.0229 [+0.0163, +0.0297]`**
  - vs `edge_shuffled_infer`: **`+0.0139 [+0.0085, +0.0190]`**
  - vs `drop_edges_infer`: **`+0.0284 [+0.0217, +0.0354]`**
- **`R1` Promotion Decision:** **`False`** — validation-selected `w_gnn=0.35, w_lgb=0.65` beat `lgb_tuned` (`+0.0070 [+0.0030, +0.0108]`) but tied `compact_gnn` (`+0.0001 [-0.0039, +0.0038]`). Per the promotion gate, Pure-NumPy `compact_gnn` remains the zero-LightGBM, zero-PyTorch production default.
- **`R0` Retrained Multi-Seed & Retrained Controls Status:** **`PENDING_GPU_TRAINING`** — local CPU 1-epoch timing probe on i5-1135G7 (8 threads) measured **`99.1 s/epoch`** (`33.0 min` for 20 epochs / `49.6 min` for 30 epochs per model; ~4–5 hours for 5 full `v2` models). Gate G3 multi-seed PASS is **not** claimed until all 3 retrained typed seeds run:
  ```bash
  python scripts/run_phase06_r0_r1.py --all --device cuda
  ```

### Stage 4 — End-to-End Verification

Receipt: [stage4_torch_free_mcp_probe.json](file:///home/loki/Code/OntoGraph/reports/phase06_research/stage4_torch_free_mcp_probe.json)

- `.venv/bin/ruff check`: **All checks passed**
- `.venv/bin/mypy src/`: **Success: no issues found in 119 source files**
- `.venv/bin/pytest -q -rs`: **316 passed, 11 skipped, 0 failed** (skips are torch/lightgbm/safetensors tests in zero-ML `.venv`)
- `.venv-ml/bin/python` Torch-vs-NumPy parity check: **`ML_ENV_PARITY_OK max_abs_diff=2.38e-07`**
- Fresh base `.venv` subprocess end-to-end MCP `locate_bug` (`mode="auto"`):
  - `actual_ranker = "compact_gnn"`, `torch_imported = false`, `degraded = false`
  - `cold_init_plus_first_locate_ms = 45.26 ms`
  - `warm_locate_bug_median_ms = 8.58 ms`, `warm_locate_bug_p95_ms = 9.11 ms`
  - `vm_rss_mib = 115.04 MiB`, `vm_hwm_mib = 115.04 MiB`
- Frozen Phase 3 diff check: **EMPTY (0 bytes)**

---

## Notable Bugs Found & Fixed During Execution

1. **`ON DELETE CASCADE` topology invalidation (`src/ontograph/index/delta.py`):** Deleting a file cascade-deleted its `nodes`/`edges` without incrementing `sql_nodes_deleted`, fooling `ogcsr_topology_changed` into staying `0` and reusing stale OGCSR `node_ids`. Fixed by setting `ogcsr_topology_changed = 1` whenever `del_file_paths` or `removed_paths` is non-empty.
2. **Manifest-reuse validation signature (`src/ontograph/graph/compiler.py`):** `reuse_ogcsr_generation` called `validate_graph_directory(tmp_dir, verify_checksums=False)` (unsupported kwarg caught silently), falling back to full recompile. Fixed to call `load_and_validate_manifest(tmp_dir, verify_checksums=False)` (`454 ms -> 1.32 ms`).
3. **Session snapshot pinning (`src/ontograph/snapshots.py`):** `pin_snapshot` lacked an optional `generation` parameter, causing `MCPAppState.open_snapshot` to silently fall back to latest `ready_gen`. Added optional `generation: int | None = None`.
4. **AST folding vs `minimal` `already_sent` contract (`src/ontograph/mcp/handlers.py`):** Restricted primary AST folding to `want_bundle` (`balanced`/`deep`) so `minimal` keeps contiguous slices with `already_sent: True` while default `balanced`/`deep` calls fold oversized functions cleanly.
5. **Fast-dirty inventory preservation (`src/ontograph/index/delta.py`):** Added `partial_inventory=True` mode so fast dirty-path syncs no longer scan or delete untouched rows from the 50K `inventory` table.

---

## Next Step: Blind 5-Repo Live A/B Holdout Commands

Run sequential fresh-session guided + unguided comparisons against 5 unseen repositories using the existing Phase 5E harness (`scripts/`), keeping repositories untouched and caches isolated:

```bash
# Example workflow per repository (repeat for 5 unseen repos):
.venv/bin/ontograph sync --workspace /path/to/repo --pack-cas
.venv/bin/ontograph serve --workspace /path/to/repo --transport stdio --bug-mode auto --budget balanced
```

Compare total cumulative input tokens, fresh input tokens, wall-clock seconds, native shell tool calls, MCP calls, and diagnostic correctness with vs. without OntoGraph enabled.
