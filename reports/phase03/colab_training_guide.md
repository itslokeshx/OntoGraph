# OntoGraph Phase 3D–3F — Google Colab Training Guide

## Prerequisites
1. **Google Drive dataset already uploaded:**
   `/content/drive/MyDrive/OntoGraph/release_OntoGraph_20K_graphs_v1/`
   *(Must contain `SHA256SUMS`, `manifests/training_dataset_index.json`, `failures.jsonl`, and `shards/{train,validation}/*.tar.gz`.)*
2. **Colab Secret:** Open the key icon (Secrets) in the left sidebar and add:
   - `GITHUB_TOKEN`: read-only GitHub token with access to private repo `https://github.com/itslokeshx/OntoGraph`.
   *(Never paste tokens into notebook cells or save them to Drive.)*
3. **Commit SHA:** Push the reviewed Phase 3D–3F branch/commit to `origin/main` and copy its full 40-character SHA into `PINNED_COMMIT_SHA` in Cell 1 (Notebook 1) / Cell 2 (Notebook 2).

## Notebook 1 — LightGBM LambdaMART Baseline (`notebooks/02_train_lightgbm.ipynb`)
- **Runtime:** **CPU** (no GPU required).
- **Smoke pass:** Keep `SMOKE_TEST = True`, `RUN_FULL_TRAINING = False`, and run all cells. Confirms Drive mount, checksum verification (`1,222` entries), local staging to `/content/ontograph_graphs/`, packed cache build, exact Phase 3C baseline reproduction, LightGBM fit, and reload parity.
- **Full pass:** Set `SMOKE_TEST = False`, `RUN_FULL_TRAINING = True` (optionally `RUN_BOUNDED_SEARCH = True` to test the 3 curated alternatives).
- **Outputs on Drive:**
  - `/content/drive/MyDrive/OntoGraph/models/lightgbm_lambdamart_s42/`
    (`lightgbm_model.txt`, `lightgbm_config.json`, `lightgbm_feature_schema.json`, `lightgbm_validation_metrics.json`, `lightgbm_model_manifest.json`)
  - `/content/drive/MyDrive/OntoGraph/reports/lightgbm_lambdamart_s42/`

## Notebook 2 — Relational GATv2 GNN (`notebooks/03_train_rel_gatv2.ipynb`)
- **Runtime:** **NVIDIA T4 GPU** (`Runtime -> Change runtime type -> T4 GPU`) is required when `SMOKE_TEST = False` and `RUN_FULL_TRAINING = True`.
- **Keep PyTorch intact:** Cell 5 installs `configs/phase03/colab_requirements.txt` (which deliberately excludes `torch` so Colab keeps its CUDA-matched build).
- **Data staging:** Cell 6 verifies `SHA256SUMS` once and copies the release (~199 MB) to Colab local SSD (`/content/ontograph_graphs/`). Cell 7 builds the contiguous CSR-packed `.npy` cache (~452 MB) in ~1 minute so epochs never re-read tar archives or Google Drive.
- **Key switches (Cell 2):**
  - `MODEL_VARIANT`: `"compact"` (`126,151` params), `"primary"` (`1,070,088` params), or `"mlp_control"` (`528,964` params).
  - `SMOKE_TEST`: `True` (64 cases/split, 2 epochs, 3 steps/epoch) vs `False` (full `13,227`/`1,951`).
  - `RUN_FULL_TRAINING`: must be explicitly `True` for real training.
  - `RESUME_TRAINING`: `True` automatically resumes verified Drive checkpoints if Colab disconnects.
  - `RELATION_MODE`: `"typed"` (default), `"homogenized"` (Arm H), or `"drop_edges"`.
  - `USE_AMP_FP16`: `True` (FP16 autocast on T4; attention softmax & ranking losses stay FP32; set `False` for full FP32 fallback).
- **Recommended run order:**
  1. `MODEL_VARIANT = "primary"`, `SMOKE_TEST = True` → verify T4 throughput across `bs=16/32/64`.
  2. `MODEL_VARIANT = "mlp_control"`, `SMOKE_TEST = False`, `RUN_FULL_TRAINING = True`.
  3. `MODEL_VARIANT = "compact"`, `SMOKE_TEST = False`, `RUN_FULL_TRAINING = True`.
  4. `MODEL_VARIANT = "primary"`, `SMOKE_TEST = False`, `RUN_FULL_TRAINING = True`.
  5. Repeat winning config with `SEED = 43` and `SEED = 44`.
- **Outputs on Drive:**
  - `/content/drive/MyDrive/OntoGraph/checkpoints/<EXPERIMENT_ID>/` (`last_checkpoint.pt`, `best_checkpoint.pt`, `.sha256`, `.prev`, `training_history.json`)
  - `/content/drive/MyDrive/OntoGraph/models/<EXPERIMENT_ID>/` (`ontograph_gnn_1m.npz` + `.safetensors`, `gnn_config.json`, `gnn_feature_schema.json`, `gnn_preprocessing.json`, `gnn_model_manifest.json`, `gnn_validation_metrics.json`, `gnn_training_history.json`)
  - `/content/drive/MyDrive/OntoGraph/experiments/<EXPERIMENT_ID>/` (`arm_comparison.json`, `arm_comparison.md`)

## Disconnection & OOM Recovery
- **Disconnect:** Re-run Cells 1–8 and the training cell with `RESUME_TRAINING = True`. Checkpoints reject incompatible dataset/schema/preprocessing hashes loudly.
- **CUDA OOM:** `trainer.py` automatically clears CUDA cache, halves `max_graphs`/`max_nodes`/`max_edges`, and restarts the epoch cleanly without skipping hard graphs.
- **Planning estimates (not measured on T4 yet):** LightGBM ~few minutes; `compact` ~10–25 min; `primary` ~30–90 min. Check Cell 11 throughput printout for real T4 ETAs.
