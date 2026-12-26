# Phase P — Model Distribution Decision (`compact_typed_s42_full_v1`)

## Selected Path: **PATH B — Bundled Derived Weights with Attribution & Separate Model Notice**

### Rationale
1. All `9` upstream dataset sources carry permissive, attribution-based or public-domain terms (`CC-BY-4.0`, `ODC-BY-1.0`, `CC0-1.0` with ByteDance notice, `MIT`, and permissive SPDX repository metadata) with zero `NC`/`ND` or explicit derived-weight prohibitions identified.
2. `ontograph_compact.npz` contains strictly `126,151` finite `float32` numerical parameters (`allow_pickle=False`) with zero source code, zero issue text, zero URLs, zero PII, and zero local paths.
3. On `2026-12-27`, the repository owner explicitly authorized bundling `compact_typed_s42_full_v1` in the `v2.1.0` release candidate.

### Required Controls Included in `v2.1.0`
- Ship `MODEL_CARD.md`, `LICENSE_MODEL`, and `NOTICE` inside `src/ontograph/data/models/compact_typed_s42_full_v1/` crediting every upstream dataset source (`Nebius`, `ibragim-bad`, `PrimeIntellect`, `ByteDance`, `Logics-MLLM`, `BugsJS`) and disclosing the single-seed (`seed=42`) scope and `license_commit_verified=False` historical audit note.
- Ship only the minimal NPZ-based Pure-NumPy inference files (`ontograph_compact.npz`, `gnn_config.json`, `gnn_feature_schema.json`, `gnn_preprocessing.json`, `ontograph_compact_tensors.json`, `gnn_model_manifest.json`) — excluding duplicate `.safetensors`, training logs, validation dumps, LightGBM, PyTorch, and all raw datasets.
- Keep `GNN_ONLINE_REDISTRIBUTION_APPROVED = False` in `runtime_manager.py` because **no online weight download** is used or needed; weights are bundled offline inside the verified wheel/sdist.
- Preserve the historical `docs/release/licensing_review.md` audit record factually rather than rewriting `license_commit_verified=False`.

### Release Gate Note
Before publishing `ontograph-mcp==2.1.0` publicly on PyPI, an authorized human reviewer (and counsel if commercial distribution risk tolerance requires commit-level SPDX re-verification on all `14,758` rows) must sign off on the `release/v2.1.0-gnn` PR and the `pypi` GitHub environment approval gate. **No public PyPI upload or tag push is performed automatically in this session.**
