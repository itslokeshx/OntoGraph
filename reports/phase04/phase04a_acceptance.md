# OntoGraph Phase 4A Acceptance Report — Local CPU Production Inference

- **Date:** 2026-12-22
- **Branch:** `phase4` (branched from `main` at `f4d1c40cdfafbc65b89025edbf9858e1d3271b20`)
- **Gate 4A Verdict:** **`PASS`** *(engineering readiness only — does **not** retroactively satisfy multi-seed research Gate G3)*
- **Hardware / Runtime:** Linux Mint (`Linux-7.0.0-44-generic-x86_64-with-glibc2.39`), Intel Core i5-1135G7 (4C/8T), Python `3.12.3`, `cpu_threads=2`, `lightgbm==4.7.0`, `torch==2.16.0+cpu`, `safetensors==0.8.0`

---

## 1. Gate 4A Checklist

| Criterion | Status | Evidence |
| --- | --- | --- |
| Both learned model bundles pass integrity verification | **PASS** | `lightgbm_lambdamart_s42_tuned` (`999,910 B`, `366` iter, `protect_direct_anchors=False`) & `compact_typed_s42_full_v1` (`126,151` params, `523,908 B` `.npz` / `510,524 B` `.safetensors`, `protect_direct_anchors=True`, `relation_mode=typed`) verified; negative security/schema/corruption tests pass; research bundles `primary` and `mlp_control` rejected. |
| Production feature & schema compatibility | **PASS** | Live runtime `features-v1` digest `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`, `ONTOLOGY_SCHEMA_HASH` `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc`, training `dataset_digest` `c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`, `40` slots with disabled `(16..21, 39) == 0.0`. Live fixture matches Phase 3 pipeline verbatim. |
| Numerical parity `<= 1e-5` (`>= 100` val cases) | **PASS** | Verified on all **`1,951` validation cases (`144,074` candidates)**: `max_abs_diff = 0.0`, `0` rank mismatches, and `0.0` metric drift vs saved validation reports for both `lgb_tuned` and `compact_gnn` (`.npz` and `.safetensors`). See [`phase04a_parity.json`](phase04a_parity.json). |
| All three ranking modes operational | **PASS** | `fast` (default, `lgb_tuned`), `graph` (optional, `compact_gnn`), and `light` (deterministic `C1` floor) verified via Python API and `ontograph locate` CLI (`text` and `--json`). |
| Fallback chains & PyTorch isolation verified | **PASS** | `fast -> light`, `graph -> fast -> light`, `graph -> light`, and non-finite prediction fallback explicitly report `degraded=True` and `fallback_reason`. Fresh subprocess checks confirm `"torch" not in sys.modules` for `import ontograph.inference`, `light`, and `fast`, and `"lightgbm" not in sys.modules` for `light`. |
| Live fixture smoke test (unmodified repo) | **PASS** | `tests/fixtures/full_stack_web` (13 files, query `"orders submit route handler fails"`) succeeded deterministically in all 3 modes with SHA-256 + `mtime_ns` snapshots unchanged before and after. |
| No regression in Phase 1–3 tests | **PASS** | Core `.venv`: `147 passed, 8 skipped` (`19.32s`) prior full run; affected core `tests/phase04 tests/security` after TOCTOU fix: **`22 passed, 5 skipped`** (`2.27s`). Offline ML (`tests/phase04 tests/phase03`): **`26 passed`** (`7.37s`). |
| Ruff & `mypy` clean | **PASS** | `ruff check src tests eval benchmarks scripts` → `All checks passed!`. `mypy src/ontograph` → `Success: no issues found in 78 source files`. |
| Phase 4A performance targets | **PASS** | Weights `< 2 MiB` (`976.5 KB`, `511.6 KB`, `498.6 KB`). Compact GNN CPU p95 = `7.94 ms` across `1,951` real validation graphs and `22.34 ms` (`.npz`) / `38.72 ms` (`.safetensors`) on synthetic `512`-node / `8,192`-edge stress graphs (`< 50 ms` target). 500-query RSS delta `0.000 MiB` (`light`/`graph`), `+0.050 MiB` (`fast`). |
| No repository / benchmark corruption | **PASS** | Zero diff vs `main` across `src/ontograph/{extractors,graph,index,resolve,retrieval,storage,training}`. Frozen SHA-256 digests unchanged (see Section 5). |
| Isolated on `phase4` branch | **PASS** | All work committed on `phase4`; not merged into `main`; no private datasets or model artifacts added. |

---

## 2. Numerical Parity (`1,951` Validation Cases, `144,074` Candidates)

Measured strictly on the validation release (`data/phase03/release_OntoGraph_20K_graphs_v1/shards/validation/`; held-out test split never touched for parity or tuning). Source receipt: [`phase04a_parity.json`](phase04a_parity.json).

| Model | Runtime Version | `max_abs_diff` | Rank Mismatches | Reproduced Val Succeeded `nDCG@10 / MRR / Hit@1 / Hit@3 / Hit@5 / Hit@10` | Reference Val Succeeded |
| --- | --- | ---: | ---: | --- | --- |
| `lgb_tuned` (`best_iter=366`) | `lightgbm 4.7.0` (trained `4.6.0`) | **`0.0`** | **`0`** | `0.6241 / 0.6585 / 0.5284 / 0.7504 / 0.8319 / 0.8934` | `0.0` max drift vs `lightgbm_per_case_val.json` |
| `compact_gnn` (`.npz` vs ref) | `torch 2.16.0+cpu` (trained `2.14.1+cu130`) | **`0.0`** | **`0`** | `0.6286 / 0.6586 / 0.5238 / 0.7596 / 0.8396 / 0.9047` | Exact match to `gnn_validation_metrics.json` |
| `compact_gnn` (`.npz` vs `.safetensors`) | `safetensors 0.8.0` | **`0.0`** | **`0`** | Identical | Identical |

*(Live feature parity on `tests/fixtures/full_stack_web` verified bit-identical `features`, `file_ids`, `paths`, `node_kinds`, `file_mask`, `edge_src/dst/rel/conf`, `cand_to_node`, and `node_to_cand` against Phase 3's `compact_query_text` + `RetrievalService.retrieve(..., emit_projection=True, emit_features=True, include_reverse_edges=True, deterministic_offline=True)` + `build_alignment_arrays`, with non-zero candidates and non-zero edges. A spy test confirmed LightGBM receives raw unnormalized `features-v1` inputs.)*

---

## 3. CPU Performance Benchmarks (Isolated Subprocess per Mode)

Source receipt: [`phase04a_benchmarks.json`](phase04a_benchmarks.json).

### 3.1 Summary & Memory Stability

| Mode | Artifact Size (`< 2 MiB`) | `torch` Imported? | Cold Init (`ms`)* | Val Ranking `p50 / p95 / max` (`n=1,951`) | Baseline → Steady RSS (MiB) | Peak `VmHWM` (MiB) | 500-Query RSS Δ (`446n / 1958e`) |
| --- | ---: | --- | ---: | --- | --- | ---: | ---: |
| `light` (`light_c1`) | `0 B` (`True`) | `False` | `0.002` | `0.05 / 0.09 / 0.40 ms` | `39.4 → 156.9` | `164.6` | **`0.000 MiB`** |
| `fast` (`lgb_tuned`) | `999,910 B` (`True`) | `False` | `205.65` | `0.65 / 1.69 / 2.89 ms` | `39.4 → 176.5` | `199.4` | **`+0.050 MiB`** |
| `graph` (`compact_gnn` `.npz`) | `523,908 B` (`True`) | `True` | `1,215.85` | `3.53 / 7.94 / 16.51 ms` | `39.4 → 349.2` | `412.4` | **`0.000 MiB`** |
| `graph` (`.safetensors`) | `510,524 B` (`True`) | `True` | `1,450.08` | `3.90 / 8.06 / 16.15 ms` | `39.5 → 350.1` | `413.5` | **`0.000 MiB`** |

*\*`cold_model_init_ms` captures first-time Python ML module import + manifest/SHA-256 verification + weight loading. The JSON field `first_query_with_init_ms` (`14.53 ms` `fast`, `21.25 ms` `graph` `.npz`, `16.80 ms` `.safetensors`) measures a fresh `InferenceEngine` instance after the Python ML module was already imported in the worker process, so it should be interpreted as warm-module engine init + first forward pass rather than cold process startup.*
*Note: Steady RSS above includes all `1,951` loaded validation graphs in memory inside the benchmark worker (not a live 50K-file workspace server, which is budgeted in later Phase 4 stages).*

### 3.2 Real Validation Latency by Graph Size (`n = 1,951`)

| Node Bucket | `n` | `light` `p95` (ms) | `fast` `p95` (ms) | `graph` `.npz` `p95` (ms) | `graph` `.safetensors` `p95` (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `0–63` | `405` | `0.08` | `0.58` | `4.26` | `4.07` |
| `64–127` | `481` | `0.09` | `1.00` | `4.58` | `4.60` |
| `128–255` | `425` | `0.09` | `1.31` | `6.29` | `6.28` |
| `256–511` *(max real `446n`)* | `640` | `0.10` | `2.05` | `9.55` | `10.01` |
| `== 512` *(real val)* | **`0`** | `—` | `—` | `—` | `—` |

### 3.3 Synthetic `512`-Node Stress Benchmarks (`256` Cands, `n = 50` Each)

Because **`0` real validation graphs reach `512` nodes** (max real = `446` nodes, `228` candidates, `3,316` edges), we measured synthetic `512`-node graphs explicitly labeled as stress benchmarks (not corpus distribution):

| Synthetic Graph | `n` | `light` `p95` (ms) | `fast` `p95` (ms) | `graph` `.npz` `p95` (ms) | `graph` `.safetensors` `p95` (ms) | `< 50 ms` Target |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `512n / 256c / 2,048e` | `50` | `0.05` | `2.19` | `11.04` | `11.83` | **PASS** |
| `512n / 256c / 4,096e` | `50` | `0.09` | `2.38` | `20.23` | `20.72` | **PASS** |
| `512n / 256c / 8,192e` | `50` | `0.08` | `2.92` | `22.34` | `38.72` | **PASS** |

### 3.4 Live Retrieval + Ranking (`tests/fixtures/full_stack_web`, 13 Files, `n = 50`)

| Mode | Retrieval-Only `p50 / p95` (ms) | Ranking-Only `p50 / p95` (ms) | Full Total `p50 / p95 / max` (ms) |
| --- | --- | --- | --- |
| `light` | `5.81 / 7.20` | `0.05 / 0.08` | `6.22 / 7.56 / 8.10` |
| `fast` | `6.01 / 7.77` | `0.38 / 0.54` | `6.67 / 8.56 / 11.67` |
| `graph` (`.npz`) | `6.26 / 8.95` | `2.54 / 3.47` | `9.31 / 12.48 / 13.11` |
| `graph` (`.safetensors`) | `8.78 / 11.83` | `3.57 / 5.25` | `12.96 / 16.90 / 19.04` |

*(Small 13-file fixture only; does not establish 50K-file retrieval latency or RAM acceptance.)*

---

## 4. Security & Isolation Verification

- Bundle loading (`src/ontograph/inference/artifacts.py`) refuses symlinked bundle dirs, symlinked members (`O_NOFOLLOW`), non-regular files, path traversal, forbidden `.pkl`/`.pickle`/`.joblib`/`.pt`/`.pth`/`.ckpt`/`.bin` extensions, schema/ontology/dataset digest mismatches, wrong architecture/variant (`primary`/`mlp_control` rejected), wrong `parameter_count`, non-`typed` `relation_mode`, tampered preprocessing digest, `NaN`/`Inf` or non-`float32` tensors, sidecar SHA-256 mismatches, and files exceeding `max_artifact_bytes` (`2 MiB`).
- Both production rankers are TOCTOU-safe between verification and model initialization:
  - LightGBM decodes the exact SHA-256-verified `lightgbm_model.txt` bytes strictly as UTF-8 (`errors="strict"`) in `verify_lightgbm_bundle()` (stored as `model_text` with `repr=False` alongside `model_sha256`) and initializes `lgb.Booster(model_str=...)` in memory without reopening the file. Regression tests cover post-verify overwrite, post-verify deletion, `model_file` non-use, invalid UTF-8 beyond byte 512, and `Booster(model_str=...)` failure fallback (`fast -> light`).
  - GNN weights are re-read with `O_NOFOLLOW`, SHA-256 re-verified against the manifest, and loaded strictly in memory (`io.BytesIO` with `allow_pickle=False` for NPZ; `safetensors.numpy.load(raw)` for Safetensors).
- Static isolation test verifies `src/ontograph/inference/*.py` contains zero references to `Corpus/`, `*.parquet`, `best_checkpoint.pt`, `gt_cand_label`, `gt_node_label`, or hardcoded personal paths (`/home/loki`).
- Anchor policy asymmetry preserved verbatim: `anchor_retention_enforced=True` (Lane A pool retention) is explicitly reported separately from `protect_direct_anchors` (`False` natively for `lgb_tuned`, `True` for `compact_gnn` and `light_c1`).

---

## 5. Frozen Provenance & Unchanged Releases

- `git diff main -- src/ontograph/{extractors,graph,index,resolve,retrieval,storage,training}` → **empty** (zero Phase 1–3 semantic changes).
- `reports/phase03/test_evaluation_protocol.md`: `94cc6ef1fab0d55b314f640a16d6a9913ca557cd5674befffcc6d9ba3e930375`
- `data/phase03/release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `91fd7a46e000291ae84a4d160a25bad9997fc9d47e90524f1bf88e7c985753c2`
- `data/phase03_test_release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `ff299b799678a0dc6debeb0a7302b5739242a66419d47568bff2ebae3f48ea4f`

---

## 6. Known Limitations

1. **Single-seed research Gate G3 remains open:** Both deployed learned models are single-seed (`seed=42`) checkpoints. Under the frozen held-out test protocol (`n = 1,892`), `compact_gnn − lgb_tuned = +0.0065 [-0.0001, +0.0129]`. **`fast` (`lgb_tuned`)** therefore remains the provisional default; **`graph` (`compact_gnn`)** is optional; **`light` (`C1`)** is the deterministic fallback.
2. **Homogenized GNN ablation skipped:** No claim is made that typed relations outperform untyped relations.
3. **Zero real validation graphs at `512` nodes:** Max real validation size is `446` nodes; `512`-node latencies come from synthetic stress graphs (`n=50` each).
4. **Cold vs warm-module first query:** `graph` cold process init takes `~1.2–1.5 s` (PyTorch import + verification + load); `fast` takes `~206 ms`. `light` takes `0.002 ms`. Note that `first_query_with_init_ms` in the JSON receipt excluded Python module import time.
5. **50K-file latency/RAM & context packing deferred:** Live fixture timing reflects a 13-file repo; progressive context packing, token budgets, secret redaction of returned spans, 50K-file steady-state RAM, and the read-only MCP `stdio` server belong to Phase 4B–4G.
6. **Optional ML dependencies not pinned in core `uv.lock`:** Core `.venv` keeps zero ML deps; `lightgbm`, `torch`, and `safetensors` are supplied via offline-cached extras (`docs/contracts/phase04a_inference.md`).
7. **Artifact tracking note:** `artifacts/` is gitignored since Phase 3 cleanup, though previously committed files remain tracked in Git history (`208c6fc`); Phase 4A does not add or modify any model artifact or dataset file.
8. **LightGBM `model_text` retention:** `VerifiedLightGBMBundle` retains the verified ~976.5 KB `model_text` string in memory on the cached ranker instance (`repr=False`); `health()` discards it immediately after verification.

---

## 7. Changed Files (Phase 4A)

- `src/ontograph/inference/__init__.py`
- `src/ontograph/inference/config.py`
- `src/ontograph/inference/contracts.py`
- `src/ontograph/inference/artifacts.py`
- `src/ontograph/inference/lightgbm_ranker.py`
- `src/ontograph/inference/gnn_ranker.py`
- `src/ontograph/inference/engine.py`
- `src/ontograph/cli.py` *(added `ontograph locate` subcommand only; existing commands untouched)*
- `tests/phase04/test_inference_artifacts.py`
- `tests/phase04/test_inference_engine.py`
- `tests/phase04/test_inference_parity_and_live.py`
- `scripts/benchmark_phase04a_inference.py`
- `docs/contracts/phase04a_inference.md`
- `README.md` *(concise Phase 4A status, CLI line, layout entry)*
- `reports/phase04/phase04a_benchmarks.json`
- `reports/phase04/phase04a_parity.json`
- `reports/phase04/phase04a_acceptance.md`

---

## 8. Readiness for Phase 4B

**Ready.** Phase 4A provides a verified, pickle-free, lazy-loading local CPU inference boundary (`InferenceEngine.locate` / `InferenceEngine.rank` / `InferenceEngine.health`) with explicit degraded/fallback reporting, full live feature parity, and sub-10 ms warm ranking latency (`p95 = 1.69 ms` `fast`, `7.94 ms` `graph`). Phase 4B (progressive context packing, snapshot-pinned verbatim source extraction, secret redaction, and untrusted-evidence framing) can consume `LocateResult` directly without altering Phase 1–3 contracts or model loading.
