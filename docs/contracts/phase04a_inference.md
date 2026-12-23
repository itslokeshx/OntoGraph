# Phase 4A Production Local CPU Inference Contract

Status: Implemented on branch `phase4` (pre-MCP integration stage); updated with `auto` mode addendum on `phase5a` (see [`phase05a_mcp_efficiency_and_auto_routing.md`](phase05a_mcp_efficiency_and_auto_routing.md)).

## Ranking Modes

| Mode | Primary Ranker | Artifact Bundle (Relative to `ONTOGRAPH_MODELS_DIR` or `--model-dir`) | Weights Size | Native `protect_direct_anchors` | Fallback Chain | PyTorch Imported? |
| --- | --- | --- | ---: | --- | --- | --- |
| `auto` *(Phase 5A default)* | Highest ready verified ranker (`compact_gnn -> lgb_tuned -> light_c1`) | Same bundles as below (lazy verification) | — | Depends on active ranker | Missing runtime/bundle selects next tier with `deg=False`; invalid bundle or runtime error sets `deg=True` | Lazy only when `torch` and verified bundle are present |
| `fast` | `lgb_tuned` (LightGBM LambdaMART, `366` trees) | `lightgbm_lambdamart_s42_tuned/` (`lightgbm_model.txt`) | `999,910 B` (`976.5 KB`) | `False` | `lgb_tuned -> light_c1` | **No** |
| `graph` *(optional)* | `compact_gnn` (`RelGATv2Reranker`, `2L, H=64, 4h`, `126,151` params) | `compact_typed_s42_full_v1/` (`ontograph_compact.npz` or `.safetensors`) | `523,908 B` `.npz` / `510,524 B` `.safetensors` | `True` | `compact_gnn -> lgb_tuned -> light_c1` | Lazy only in `graph` |
| `light` | `light_c1` (deterministic Phase 2 `C1` floor) | None required | `0 B` | `True` | `light_c1` only | **No** |

Research-only bundles (`primary_typed_s42_full_v1`, `mlp_control_typed_s42_full_v1`, `lightgbm_lambdamart_s42`) are **rejected** by the production `compact_gnn` loader and never wired into default routing.

> **Important distinction:** `anchor_retention_enforced` refers to Phase 2 Lane A candidate-pool anchor retention (always `True`). `protect_direct_anchors` refers to final rank/score protection applied by the actual ranker (`False` natively for `lgb_tuned`, `True` natively for `compact_gnn` and `light_c1`). Both are reported explicitly in `RankingMetadata`.

## Artifact Discovery & Environment Configuration

No personal filesystem paths are hardcoded in `src/ontograph/inference/`. Bundle resolution order:

1. Explicit `InferenceConfig` fields / CLI flags: `--lightgbm-dir`, `--gnn-dir`, or `--model-dir`.
2. Environment variables:
   - `ONTOGRAPH_LIGHTGBM_MODEL_DIR`: exact directory for `lightgbm_lambdamart_s42_tuned`.
   - `ONTOGRAPH_COMPACT_GNN_MODEL_DIR`: exact directory for `compact_typed_s42_full_v1`.
   - `ONTOGRAPH_MODELS_DIR`: root directory containing both bundle subdirectories.
3. `./artifacts/models/` relative to the current working directory if it exists.

If no bundle directory is found or verification fails, `InferenceEngine` never auto-downloads models and never silently fakes success: it falls back explicitly with `degraded=True`, `health_status=ModelHealth.DEGRADED`, and a structured `fallback_reason`.

## Optional ML Dependencies

Core OntoGraph installation remains lean (no `torch`, `lightgbm`, `safetensors`, or `pyarrow`).

```bash
# Core only (light mode always works offline)
uv sync --locked --python 3.12 --extra dev
uv run --offline --locked --extra dev ontograph locate /path/to/repo --query "..." --mode light

# With optional offline-cached learned rankers (fast and/or graph)
uv run --offline --locked --extra dev \
  --extra-index-url https://download.pytorch.org/whl/cpu \
  --with lightgbm==4.7.0 --with torch==2.16.0+cpu --with safetensors==0.8.0 \
  ontograph locate /path/to/repo --query "..." --mode fast
```

Use `--mode graph` to invoke `compact_gnn` (and optionally `--prefer-safetensors` to load `ontograph_compact.safetensors` instead of `.npz`). Pass `--cpu-threads <1..32>` (default `2`) to bound CPU thread usage.

## Artifact Security Invariants

- Refuses symlinked bundle directories, path traversal (`..`, `/`, `\`), non-regular files, and symlinks (`O_NOFOLLOW`).
- Rejects `.pkl`, `.pickle`, `.joblib`, `.pt`, `.pth`, `.ckpt`, and `.bin` files anywhere in a bundle directory.
- Verifies manifest SHA-256 digests for every required file, runtime `features-v1` schema digest, `ONTOLOGY_SCHEMA_HASH`, and expected Phase 3 training `dataset_digest` (`c48d1f6c...`).
- Enforces `max_artifact_bytes` (`2 MiB` default) on weights.
- LightGBM decodes the exact SHA-256-verified `lightgbm_model.txt` bytes strictly as UTF-8 and initializes `lgb.Booster(model_str=...)` in memory without reopening the file (TOCTOU-safe).
- GNN weights are re-read with `O_NOFOLLOW`, checks SHA-256 against the verified manifest (TOCTOU-safe), parses NPZ with `allow_pickle=False` or Safetensors in-memory, verifies optional `*_tensors.json` names/shapes/dtypes, checks exact `126,151` parameter count, checks `train_config.relation_mode == "typed"`, validates `float32` finiteness, sets `model.eval()`, and disables gradients.
- LightGBM receives raw unnormalized `features-v1` `(N, 40)` arrays; Compact GNN applies the exported train-fitted `FeaturePreprocessor` (`digest=0021ca07...`) without refitting.
- Production inference never loads `PackedGraphDataset`, benchmark Parquet corpora, ground-truth labels, or training checkpoints.

## CLI Usage (`ontograph locate`)

```bash
ontograph index /path/to/repo
ontograph locate /path/to/repo --query "Bug description" --mode fast
ontograph locate /path/to/repo --query "Bug description" --mode graph --prefer-safetensors
ontograph locate /path/to/repo --query "Bug description" --mode light --json
```

Additional flags match `retrieve`: `--path`, `--symbol`, `--route`, `--stack`, `--log-path`, `--authorized-log-root`, `--include-tests`, `--include-docs`, `--limit`, `--deadline-ms`, `--cache-dir`, and `--model-dir` / `--lightgbm-dir` / `--gnn-dir` / `--cpu-threads` / `--json`.

Note: `ontograph locate` returns internal ranked candidate identities and scores (pre-Phase 4B context packing and pre-MCP server tool schemas).
