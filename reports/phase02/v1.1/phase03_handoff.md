# Phase 3 Handoff — Frozen Feature Schema v1 & Retrieval Interface

Phase 2 ends strictly at deterministic retrieval, bounded discovery, evaluation, and feature export (zero training, zero LightGBM/GNN fitting, zero MCP server).

## Stable Interfaces for Phase 3
- **Public retrieval entry:** `ontograph.retrieval.RetrievalService.retrieve(req, emit_projection=True, emit_features=True)`
- **Frozen feature specification:** `reports/phase02/v1.1/feature_schema_v1.json` (`features-v1`, `float32`, `40` ordered slots `0..39`)
- **Schema digest:** verify via `ontograph.retrieval.FEATURE_SCHEMA_DIGEST` (stored in every `.manifest.json`).
- **Safe binary format:** `.npz` written/loaded exclusively with `allow_pickle=False` via `save_feature_bundle` / `load_feature_bundle`.
- **Sample artifact:** `reports/phase02/v1.1/sample_features.npz` + `sample_features.manifest.json` (`shape=[14, 40]`, `dtype=float32`, round-trip verified).
- **Edge ordering:** induced projection edges (`<=512` nodes, `<=8,192` directed edges, zero self-loops, valid dense endpoints) are sorted deterministically by `(dst, rel, src)`.
- **Pre-base safety:** slot `39` (`cochange_prebase_score`) defaults strictly to `0.0` unless verified pre-base history is explicitly provided.

## Empirical Finding Guiding Phase 3
- On the real OSS pilot (`pallets/click`, `expressjs/express`), Arm E (default C1 with graph discovery) improved multi-file candidate pool recall over equal-budget weighted BM25 (Arm H/B):
  - `pool_all_gold`: `0.25 -> 0.50`
  - `pool_frac_gold`: `0.60 -> 0.825`
- Meanwhile deterministic C1 ranking dipped in `nDCG@10` (`0.2979 -> 0.2372`).
- **Actionable Phase 3 goal:** train and compare matched-input C4 (LightGBM) and C3 (residual relational GATv2) rankers over the **identical** Phase 2 candidate pools and frozen 40-slot Feature Schema v1, keeping Arm B/E/H as fixed baselines on `>=5` independent repository-family clusters.

## Preserved Phase 1 Prerequisites
- `G1-G` remains `PENDING_INDEPENDENT_REVIEW` — complete independent human adjudication of the blank review queues before claiming production-grade graph precision.
- Phase 1 quirks worked around locally in Phase 2 (do not forget in Phase 3):
  - `storage/fts.py:178` slices `row[5:9]` (Phase 2 `retrieval/lexical.py` reads exact `d.path..d.body` columns `6..9`).
  - `SnapshotHandle.read_source(..., line_start=..., line_end=...)` returns slice-relative byte offsets (Phase 2 `retrieval/lexical.py` computes file-relative byte spans via `line_starts_from_bytes`).
  - `graph/traversal.py` includes `src == dst` self-loops (Phase 2 `retrieval/discovery.py` filters them out).
