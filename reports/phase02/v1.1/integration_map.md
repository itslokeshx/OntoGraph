# OntoGraph Phase 2 — Phase 1 Integration Map

Measured against commit `af2b1e0` (`POLICY_VERSION = "1.1.1"`, `SCHEMA_VERSION = 2`).
End-to-end probe receipt: [`baseline_probe.json`](./baseline_probe.json).

## Verified Phase 1 Contracts & Real Paths

| Responsibility | Actual Module / Symbol | Key Fields / Notes |
| --- | --- | --- |
| Public Python API | `src/ontograph/api.py` | `sync`, `pin_snapshot`, `search_lexical`, `find_symbol`, `neighbors`, `traverse`, `read_source`, `get_index_status`, `audit_snapshot` |
| CLI entry point | `src/ontograph/cli.py` (`ontograph`) | Phase 2 adds `retrieve`, `retrieve-page`, `retrieve-broaden`, `retrieve-eval` without altering existing commands |
| Snapshot lease | `src/ontograph/snapshots.py` (`SnapshotHandle`, `pin_snapshot`) | `snapshot_id`, `generation`, `workspace_root`, `cache_dir`, `conn`, `graph`, `source_store`, `jail`, `read_source()` |
| Security boundary | `src/ontograph/workspace.py` (`WorkspaceJail`, `normalize_relative_path`) | `O_NOFOLLOW | O_NONBLOCK`, rejects traversal, symlinks, non-regular files |
| Storage schema | `src/ontograph/storage/schema.py` | `files(file_id, path, sha256, size, parse_status)`, `nodes(node_id, symbol_key, file_id, file_path, kind, subtype, qualname, short_name, byte_start, byte_end, line_start, line_end)`, `edges(src_id, dst_id, family, subtype, confidence, provenance, resolution_tier, trusted)`, `fts_docs`, `fts_files` (`unicode61 tokenchars _`), `inventory`, `refs` |
| Ontology | `src/ontograph/graph/ontology.py` | 6 `NodeKind` (0..5), 9 forward `RelationFamily` (0..8), reverse offset `9` (`0..17`), `ONTOLOGY_SCHEMA_HASH = 9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc` |
| Graph reader | `src/ontograph/graph/reader.py` (`GraphReader`) | Memory-mapped OGCSR v1: `node_ids`, `indptr`, `indices`, `edge_type`, `conf`, `rev_indptr`, `rev_indices`, `rev_edge_type`, `rev_conf`, `dense_index()`, `db_node_id()` |
| Traversal | `src/ontograph/graph/traversal.py` | `neighbors_for_node`, `bounded_traverse` (reverse `HTTP_LINK = 14`, forward `HTTP_LINK = 5`) |
| Source CAS | `src/ontograph/storage/source_store.py` | `recover_bytes(sha256)`, `line_starts_from_bytes`, `slice_by_lines` |

## Observed Phase 1 Quirks (Handled Inside Phase 2 Without Modifying Phase 1)

1. **`storage/fts.py:178` column slice off-by-one:** `search_fts` checked `row[5:9]` (starting at `files.sha256` instead of `d.path`, `row[6:10]`). Phase 2's `retrieval/lexical.py` executes parameterized SQL selecting exact columns and computes `matched_fields` cleanly from `d.path`, `d.identifiers`, `d.literals`, `d.body`.
2. **`SourceSlice` byte offsets are slice-relative:** `read_source(path, line_start=3, line_end=3)` returned `[0, 65]` instead of file-relative `[59, 124]`. Phase 2 always computes canonical **file-relative** `[byte_start, byte_end)` using SQLite `nodes.byte_start/byte_end` or `line_starts_from_bytes(raw_bytes)`.
3. **Partial parses stay searchable:** Probe confirmed `broken.py` (`status=PARTIAL`, `parse_status=PARTIAL`) appears in FTS5 (`partial_searchable_in_fts = true`).
4. **Self-loops excluded from discovery:** Phase 1 `calls.py` can emit false Python method `self_recursion` edges; Phase 2's `discovery.py` strictly skips `src_id == dst_id`.

## End-to-End Trace (`baseline_probe.json`)
`backend/server.js` → `file_id = 1` → FTS hit (`bm25 = -3.0935`) → node `5` (`sym:backend/server.js:markPaid:function`, bytes `[59, 123]`, line `3`) → dense index `4` → `REV_HTTP_LINK` (`dir_id = 14`) → `route:root::backend/server.js#app:POST:/api/orders/pay` → `HTTP_LINK` (`dir_id = 5`) → `sym:backend/server.js:markPaid:function`.

## Phase 2 Package Layout (`src/ontograph/retrieval/`)
- `contracts.py` — Versioned request, evidence, candidate, graph projection, receipt, cursor, and response records
- `diagnostics.py` — Streaming bounded log parser (256 KiB chunks, 64 MiB / 500K lines, 64 KiB line cap, 1,024 templates, 64 detail records), redaction, session store, source-map/runtime validation
- `lexical.py` — Snapshot-safe exact path/symbol/route/literal dictionaries, safe FTS5 grammar, plain BM25 control + field-weighted profile, deterministic tie rules
- `policy.py` — Deterministic regime routing, deadline budget sharing, protection invariants, bounded broadening
- `discovery.py` — 18-type directed OGCSR v1 traversal (self-loops skipped), degree-dampened ordering, 512-node / 8,192-edge projection
- `baseline.py` — Deterministic C1 ranker (BM25-first for precise, weighted RRF option for mixed), normalization, honest weak-evidence follow-ups
- `semantic.py` — Isolated optional Tier 1 / Tier 2 adapter, strict byte-keyed cache, timeout/cancellation safety (disabled by default; zero ML imports on Tier 0)
- `features.py` — Frozen 40-slot float32 Feature Schema v1, shared online/offline extractor, safe `.npz` + JSON manifest export/loader
- `service.py` — Single-lease `RetrievalService` (`retrieve`, `page`, `broaden`, session/cursor store, compact 4 KiB envelope packing)
- `evaluation.py` — Blinded manifest builder, predictor (isolated from labels), scorer (A–H arms, cluster bootstrap CI), and validator
