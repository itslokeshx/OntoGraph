# OntoGraph Phase 3D–3F — Training Implementation Report

- **Date:** `2026-12-22`
- **Status / Verdict:** **`READY_FOR_COLAB_SMOKE_TEST`** *(note: **`COLAB_GPU_RUNTIME_NOT_YET_VERIFIED`** — no local CUDA GPU available; full-scale training has NOT been executed)*
- **Base Commit Before Phase 3D–3F:** `a346b6eadc0acd59d79f2b25a932c6d58883d890`
- **Machine-Readable Report:** [`training_implementation_report.json`](training_implementation_report.json)

## 1. Files Created / Updated

### Shared Training Package (`src/ontograph/training/`)
- `__init__.py` — lightweight package index (no eager ML imports).
- `schema.py` — locks ontology (`18` directional relations, `6` `NodeKind`s), `features-v1` digest, disabled slots `(16–21, 39)`, config loader, SHA-256 helpers, and hard `test` split block.
- `dataset.py` — `verify_release_checksums()`, safe tar reader blocking traversal/symlinks/devices, full tensor/edge-symmetry/alignment/label validator, and atomic CSR-packed `.npy` mmap cache (`451.8 MB`).
- `features.py` — train-only `FeaturePreprocessor` (`identity`/`standardize`/`robust`, keeps flags unmodified and disabled slots `0.0`), verified exact-order `compute_c1_baseline_score()`, direct-anchor protection helper, and distribution audit.
- `metrics.py` — exact Phase 3C metric parity, `reproduce_saved_baselines()`, succeeded vs end-to-end denominators, `compute_slice_metrics()`, and paired repo-family-clustered bootstrap 95% CIs.
- `batching.py` — disconnected multi-graph batching with node/edge budgets, zero cross-case edges, 4 pure non-label structural node features, and `relation_mode` (`typed`/`homogenized`/`drop_edges`).
- `losses.py` — FP32 multi-positive listwise cross-entropy + bounded top-`16` hard-negative pairwise softplus margin + L2 residual reg + optional zero-positive abstention.
- `checkpoints.py` — atomic temp+fsync+SHA-256+`.prev` training checkpoints, hash-verified resume, Python/NumPy/PyTorch/CUDA RNG state restore, and pickle-free `.npz`/`.safetensors` deployment export.
- `lightgbm_ranker.py` — query-grouped LightGBM LambdaMART trainer, feature importance & `pred_contrib`, latency benchmark, reload equivalence check, and 5-file bundle exporter.
- `gnn.py` — pure PyTorch sparse typed `RelGATv2Reranker` (`compact` **`126,151`**, `primary` **`1,070,088`**) + `FeatureOnlyMLPReranker` (`528,964`) with forced FP32 segmented attention softmax, residual gating, anchor protection, and `disable_graph` ablation hook.
- `trainer.py` — resumable AdamW + warmup/cosine trainer, T4 FP16 AMP scaler, automatic OOM batch-budget halving, deterministic tie-breaking `(ndcg@10, mrr, hit@1, -val_loss)`, and early stopping.
- `evaluation.py` — unified Arm A–H comparison harness, baseline reproduction helper, and JSON/Markdown table writer.
- `export.py` — safe deployment exporter + CPU reload equivalence check (`atol=1e-5`).

### Configs, Notebooks & Tests
- `configs/phase03/`: `lightgbm.yaml`, `gnn_compact.yaml`, `gnn_primary.yaml`, `mlp_control.yaml`, `colab_requirements.txt` (includes `pathspec` & Tree-sitter runtime deps discovered during fresh-venv smoke testing!).
- `notebooks/02_train_lightgbm.ipynb` (13 cells: intro + 12 numbered code cells, CPU runtime, `SMOKE_TEST=True` default).
- `notebooks/03_train_rel_gatv2.ipynb` (17 cells: intro + 16 numbered code cells, T4 CUDA required for full training, `SMOKE_TEST=True` default).
- `tests/phase03/test_training_core.py` (6 stdlib/NumPy tests) & `tests/phase03/test_training_models.py` (4 PyTorch/LightGBM tests).
- `pyproject.toml` — added mypy `ignore_missing_imports` overrides only (`uv.lock` and runtime dependencies untouched!).

## 2. Real-Dataset Validation & Smoke Results

### Full Phase 3C Release Verification (via `build_packed_cache`)
- **Checksum verification:** `1,222 / 1,222` entries verified (`SHA256SUMS` SHA-256: `91fd7a46e000291ae84a4d160a25bad9997fc9d47e90524f1bf88e7c985753c2`).
- **Build time & cache size:** **`64.11 s`** → **`451.8 MB`** contiguous `.npy` cache (`15,178` cases: `13,227` train, `1,951` val; `1,504,762` candidates; `3,514,960` nodes; `11,767,462` directed edges; `319` zero-positive cases; `test_split_included=False`).
- **Constant slots (train `1,360,688` rows, `28,720` positives = `2.111%`, `13,219` non-empty query groups):** strictly the `7` disabled slots `(16–21, 39)`.
- **Exact Validation Baseline Reproduction (`n=1,955` E2E, `4` failures as misses):**
  - Weighted BM25: `any=0.9780`, `all=0.8895`, `hit@1=0.4399`, `hit@5=0.7703`, `hit@10=0.8578`, `mrr=0.5833`, `ndcg@10=0.5557` *(exact Phase 3C match)*.
  - Graph-Assisted (`C1`): `any=0.9841`, `all=0.9197`, `hit@1=0.4399`, `hit@5=0.7693`, `hit@10=0.8588`, `mrr=0.5834`, `ndcg@10=0.5562` *(exact Phase 3C match)*.
  - Fixed baseline-score bug caught during real validation: naive `bm25_raw_neg_norm` proxy scored `0.5296` (`-0.0266` lower); exact-order `2.0 * is_direct_anchor + 1.0 / (1.0 + 0.1 * c1_rank)` matches `0.5562` exactly.

### Isolated CPU ML Smoke Tests (`64` train / `64` val real Phase 3C graphs; NOT full training)
| Model | Params | Time | Val `nDCG@10` (smoke) | Safe Export | Reload Max Diff |
| --- | ---: | ---: | ---: | --- | ---: |
| `lightgbm` (`smoke_test=True`) | — | `0.16 s` | `0.5096` (`best_iter=1`) | `.txt` + JSON manifest | Verified (`<=1e-6`) |
| `compact` (2 ep × 2 steps) | `126,151` | `1.54 s` | `0.5334` | `.npz` (`511.6 KB`) + `.safetensors` | `0.00e+00` |
| `primary` (2 ep × 2 steps) | `1,070,088` | `2.39 s` | `0.5374` | `.npz` (`4.11 MB`) + `.safetensors` | `0.00e+00` |
| `mlp_control` (2 ep × 2 steps) | `528,964` | `0.78 s` | `0.5375` | `.npz` (`2.03 MB`) + `.safetensors` | `0.00e+00` |

## 3. Verification Checks & Known Limitations
- **Fresh ML scratch venv (`torch 2.16.0+cpu`, `lightgbm 4.7.0`, `safetensors 0.8.0`):** `tests/phase03/` **`10 / 10` passed in `7.67 s`**.
- **Core `.venv` (`uv run --offline --locked --extra dev`):** Ruff clean (`All checks passed!`), `mypy src/ontograph` strict `0` issues across `71` source files, full `pytest` **`136 passed, 4 skipped in 17.05s`** (the `4` skipped require optional `torch`/`lightgbm`, all verified separately in the scratch ML venv: **`10 passed in 2.78s`**).
- **Both Colab notebooks:** Valid nbformat `4.5` JSON, all code cells pass `ast.parse`, zero hardcoded tokens.
- **Bugs caught & fixed before handoff:**
  1. Naive `C1` baseline score proxy was `-0.0266` nDCG@10 below real `C1` → replaced with exact-order `2.0*is_direct_anchor + 1.0/(1.0+0.1*c1_rank)` (`0.5562` exact parity).
  2. Fresh-venv install caught missing `pathspec` & Tree-sitter packages (required because `ontograph/__init__.py` eagerly imports `api.py`) → added to `configs/phase03/colab_requirements.txt`.
- **Known limitations:**
  - `COLAB_GPU_RUNTIME_NOT_YET_VERIFIED` — CUDA FP16 AMP, T4 VRAM, and epoch wall times must be verified in Colab Cell 11 during smoke test.
  - `8` succeeded train graphs have `0` candidates (`13,219` non-empty train groups vs `13,227` succeeded graphs); handled safely without crashing.
  - Full non-gold BM25 raw ranks are not stored inside release shards; saved baseline reproduction uses `bm25_baseline.gold_ranks` and `ground_truth_post_hoc.gold_details` transparently.
  - Push the reviewed commit to `origin/main` and fill `PINNED_COMMIT_SHA` in both notebooks before running on Colab.
