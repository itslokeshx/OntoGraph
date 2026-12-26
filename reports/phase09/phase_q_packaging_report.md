# Phase Q — Exact GNN Model Packaging Report (`OntoGraph V2.1.0`)

- **Model identity:** `compact_typed_s42_full_v1` (`RelGATv2Reranker`, `variant=compact`, `2` layers, `hidden_dim=64`, `4` heads, `126,151` float32 params, seed `42`, best epoch `20`).
- **Authoritative source:** `artifacts/models/compact_typed_s42_full_v1/` (untouched, frozen).
- **Single-source sync:** `scripts/sync_bundled_gnn.py --write/--check` populates `src/ontograph/data/models/compact_typed_s42_full_v1/` with the exact 9 runtime/notice files:
  - `ontograph_compact.npz` (`523,908 B`, `b9be7bbd...`)
  - `ontograph_compact_tensors.json` (`8,659 B`, `8a6c5316...`)
  - `gnn_config.json` (`1,235 B`, `af2e327b...`)
  - `gnn_feature_schema.json` (`13,214 B`, `9d364e51...`)
  - `gnn_preprocessing.json` (`3,557 B`, `3e0ce67d...`)
  - `gnn_model_manifest.json` (production manifest referencing the 4 runtime files + `source_frozen_manifest_sha256: 7b776c57...`)
  - `MODEL_CARD.md`, `LICENSE_MODEL`, `NOTICE`
- **Excluded duplicates/artifacts:** `ontograph_compact.safetensors` (`510,524 B`), `gnn_training_history.json` (`14,601 B`), `gnn_validation_metrics.json` (`85,640 B`), LightGBM bundles, PyTorch checkpoints, and raw training shards.
- **Discovery mechanism:** `importlib.resources.files("ontograph.data.models")` in [config.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/config.py) — zero dependence on `cwd`, git checkout, home directory, or network.
- **Size & reproducibility:**
  - Wheel (`dist-v210/ontograph_mcp-2.1.0-py3-none-any.whl`): **`1,234,885 B`** (`1,205.94 KiB` / `1.178 MiB` — **under `1.5 MiB` target** and `2 MiB` hard max), `sha256: 801dddc4c7228fb2235bd29efb508e5d074588bcaeb16b091bad669dd35542de`.
  - Sdist (`dist-v210/ontograph_mcp-2.1.0.tar.gz`): **`1,194,804 B`** (`1,166.80 KiB` / `1.139 MiB`), `sha256: 0fe9e84187f3395e55bffb69728fb0e7b809009309340f663d51ea4087ebbbcd`.
  - Wheel rebuilt from sdist: **`1,234,885 B`**, **identical SHA-256 `801dddc4...`**.
  - All 3 passed `twine check --strict` and `scripts/verify_release_install.py --check-archive`.
