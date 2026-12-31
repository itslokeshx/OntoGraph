# OntoGraph Model Provenance & Checksum Manifest (`ontograph-mcp==2.1.0` / `main`)

Starting with **`ontograph-mcp==2.1.0`**, the minimal NPZ Pure-NumPy `compact_typed_s42_full_v1` Rel-GATv2 bundle (plus `MODEL_CARD.md`, `LICENSE_MODEL`, and `NOTICE`) is packaged under `src/ontograph/data/models/compact_typed_s42_full_v1/` via `scripts/sync_bundled_gnn.py` (zero PyTorch required; duplicate `.safetensors`, LightGBM, and raw datasets remain excluded). Post-`2.1.0` changes on `main` (PR #12, PR #13 Phases P–P.3, Stage 1 `ac39e76`) preserve these exact frozen weights, 40-slot feature schema, and ontology hash untouched. General codebase intelligence and deterministic bug localization (`mode="light"`) require zero model files and zero ML dependencies.

To enable optional learned overrides (`fast` or local reprovisioned `graph`), point `--model-dir` (or `artifacts/models/` with dev opt-in) at the verified bundles below. All bundles are checked with SHA-256, `O_NOFOLLOW`, schema/ontology compatibility, and pickle rejection before loading.

## Shared Frozen Provenance

- **Training code commit:** `ddcfaf36e4d2451731d166d799b989f1b950115d`
- **Training dataset digest (`OntoGraph-20K v1.1` train/val):** `c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`
- **Frozen feature schema digest (`features-v1`, 40 slots):** `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`
- **Frozen ontology schema hash:** `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc`

## Production Bundle 1 — `fast` (Optional): `lightgbm_lambdamart_s42_tuned`

- **Format:** Native LightGBM text (`366` trees, `999,910` bytes, zero PyTorch dependency)
- **Runtime dep:** `lightgbm` (tested with `4.7.0`; trained with `4.6.0`, `0.0` drift parity verified)
- **Manifest files (SHA-256):**
  - `lightgbm_config.json`: `56c82678dd92746ae63a5e19d0ddee0aa6270bae035f0f675c06c927379f1ea5`
  - `lightgbm_feature_schema.json`: `9d364e513f77a9709a21751257376fb64dcac40f734eee781fa392469c775bda`
  - `lightgbm_model.txt`: `a92589db8f77ccc8e1b1ce81dffeb556451f4ff78a0a1858cd5ff24bc80cd362`
  - `lightgbm_validation_metrics.json`: `b1053b4e680052669bae167711fd9101d9580b5a30d837686c4bf8c636d1463e`

## Production Bundle 2 — `graph` (Default in `auto` when provisioned): `compact_typed_s42_full_v1`

- **Format:** Pickle-free `.npz` (`allow_pickle=False`, `523,908` B) & `.safetensors` (`510,524` B); `126,151` params (`RelGATv2Reranker`, `2L, H=64, 4h`)
- **Runtime dep:** **`numpy` + `scipy` (Pure-NumPy default, zero PyTorch on read path)**; optional `ONTOGRAPH_GNN_BACKEND=torch` for training/parity; single-seed `seed=42` (Gate G3 multi-seed pending)
- Verify bundled model & Pure-NumPy runtime: `ontograph doctor --gnn` (or `--mcp --model-dir artifacts/models` for local overrides)

## Frozen Phase 3 Release SHA-256 Receipts

- `reports/phase03/test_evaluation_protocol.md`: `94cc6ef1fab0d55b314f640a16d6a9913ca557cd5674befffcc6d9ba3e930375`
- `data/phase03/release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `91fd7a46e000291ae84a4d160a25bad9997fc9d47e90524f1bf88e7c985753c2`
- `data/phase03_test_release_OntoGraph_20K_graphs_v1/SHA256SUMS`: `ff299b799678a0dc6debeb0a7302b5739242a66419d47568bff2ebae3f48ea4f`
