# Phase O — Forensic Production Parity Audit (`OntoGraph V2.1.0`)

## O.1 Repository & Local Environment State
- **Branch created:** `release/v2.1.0-gnn` from verified `main` (`a1a0a42`). Previous `2.0.1` draft edits were stashed cleanly (`draft-v2.0.1-before-v2.1.0-program`).
- **Preserved refs:** tag `v2.0.0` (`a4d787e`), `v2` (`de55d3d`), `v1` (`f029286`), `origin/main` (`a1a0a42`).
- **Global CLI installed on machine:** `/home/loki/.local/bin/ontograph` → `/home/loki/.local/share/uv/tools/ontograph-mcp/bin/ontograph` (`ontograph 2.0.0`, live PyPI package without bundled GNN weights).
- **Local research assets present (read-only, never bundled in full):**
  - `artifacts/models/compact_typed_s42_full_v1/` (9 files, `126,151` float32 params, `0` NaN/Inf, `0` object/string arrays, `0` URL/path/email hits in JSON metadata).
  - `Corpus/OntoGraph-20K-v1.1/` (`17,278` rows, all permissive SPDX licenses recorded in `dataset_audit.json`).
  - `data/phase03_test_release_OntoGraph_20K_graphs_v1/` (`1,890` succeeded / `1,892` eligible isolated held-out test graphs).

## O.2 Architecture & Trained Pipeline Reconstruction
From [features.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/features.py), [numpy_gnn.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/numpy_gnn.py), [gnn_ranker.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/gnn_ranker.py), [artifacts.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/artifacts.py), and [gnn_model_manifest.json](file:///home/loki/Code/OntoGraph/artifacts/models/compact_typed_s42_full_v1/gnn_model_manifest.json):
- **Model:** `RelGATv2Reranker` (`variant=compact`, `2` layers, `hidden_dim=64`, `num_heads=4`, `head_dim=16`, `ffn_mult=2`, `126,151` float32 parameters, `seed=42`, `best_epoch=20`).
- **Inputs & ontology:** Frozen `features-v1` (`40` slots: `0..7` lexical BM25, `8..15` exact/diagnostics, `16..21` inactive semantic placeholders, `22..31` graph topology, `32..38` file metadata, `39` inactive co-change) over canonical `6 / 9 / 18` ontology (`6` node kinds, `18` directional edge relations, `4` node structural dims).
- **Preprocessing:** Train-only standardization (`preprocessing_digest: 0021ca07...`), preserving binary/inactive slots, clipped to `[-6, +6]`.
- **Forward pass (Pure NumPy/SciPy float32, `torch` never imported):**
  1. `file_encoder` (`40 -> 64 -> 64`, LayerNorm + GELU) and `struct_encoder` (`4 -> 64 -> 64`, LayerNorm + GELU) + `node_kind_emb` (`6 x 64`).
  2. Two sparse `RelGATv2` layers using relation-key/value projections (`rel_emb: 18 x 64`), `LeakyReLU(0.2)`, optional `log(edge_conf)` attention bias, scatter softmax per destination node, sigmoid-gated residual `LayerNorm(h + gate * GELU(msg))`, and `FFN` residual (`64 -> 128 -> 64`).
  3. Residual fusion over `[cand_emb, graph_emb, graph_emb - cand_emb, base_score, in_graph]` (`194`-dim) via `score_head` (`delta`) and `gate_head` (`sigmoid(gate)`):
     `score = base_score + eta * sigmoid(gate) * tanh(delta)` where `eta = sigmoid(eta_raw) * 1.5`, direct-anchor residual clamped to `[-0.9, +0.9]`, `base_score = 2.0 * is_direct_anchor + 1.0 / (1.0 + 0.1 * c1_rank)`.
- **Safe loading:** `allow_pickle=False`, `O_NOFOLLOW`, regular-file check, SHA-256 verification, strict `float32` + `np.isfinite()` validation, and exact tensor shape/name sidecar verification.

## O.3 Critical Parity & Security Gaps Found
1. **Missing bundled weights in PyPI `2.0.0`:** `src/ontograph/data/models/` does not exist in `2.0.0`, so clean installs run `light_c1` (`degraded=False`).
2. **Untrusted `cwd` override risk ([config.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/config.py#L89-L97)):** `_find_default_models_root()` checks `Path.cwd() / "artifacts" / "models"` *before* bundled `src/ontograph/data/models`, allowing any repository containing `artifacts/models/` to override the trusted bundled model silently.
3. **Obsolete release verifier (`scripts/verify_release_install.py`):** Previously pinned `MAX_WHEEL_BYTES = 750 KiB`, banned all `.npz`/`.safetensors`, set `ONTOGRAPH_MODELS_DIR` to an empty temp directory, and asserted `expand_context("status")` returned `"light_c1"`.
4. **Missing GNN self-test & state lifecycle observability:** `ontograph doctor` exposes `--mcp` but lacks `--gnn` self-test and explicit `AVAILABLE`/`VERIFIED`/`LOADED`/`EXECUTED`/`APPLIED`/`BYPASSED`/`DEGRADED`/`FAILED` reporting.
5. **Minimal bundle size discovery:** Copying all 9 files adds `959,849 B` (`937.35 KiB`) compressed (`~1.63 MiB` wheel), whereas the minimal NPZ-only runtime files (`ontograph_compact.npz`, `gnn_config.json`, `gnn_feature_schema.json`, `gnn_preprocessing.json`, `gnn_model_manifest.json`) compress to **`479,097 B` (`467.87 KiB`)**, keeping the wheel around **`~1.18 MiB`** (well below `1.5 MiB` target).
6. **Historical benchmark attribution gap (`O.5`):** In `reports/phase08/phase_j_live_runs.jsonl` (`96` rows: `J0=24, J1=24, J2=24, J3=24`) and `reports/phase08/phase_k_benchmarks.json`, **`actual_ranker` is not recorded per live run** (`compact_gnn` count = `0`, `light_c1` count = `0`). Therefore, historical Phase J/K live-LLM savings **cannot** be attributed to `compact_gnn` alone (`UNKNOWN`). Direct `compact_gnn` attribution exists only in `phase_j_benchmarks.json` (`part_b_ablations` and `frozen_phase03_gnn_heldout_n1892`).

See machine-readable companions: [phase_o_capability_matrix.json](file:///home/loki/Code/OntoGraph/reports/phase09/phase_o_capability_matrix.json) and [phase_o_model_inventory.json](file:///home/loki/Code/OntoGraph/reports/phase09/phase_o_model_inventory.json).
