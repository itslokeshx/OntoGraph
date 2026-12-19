# Phase 1 Contracts: Public API, SQLite Schema & OGCSR v1

## Public Python API (`ontograph`)

- `inventory(workspace, policy=None)` -> `InventoryResult`
- `parse(source_bytes, language, path)` -> `ExtractionResult`
- `sync(workspace, options=None)` -> `SyncReport`
- `pin_snapshot(workspace, cache_dir=None)` -> `SnapshotHandle` (context manager)
- `search_lexical(snapshot, query, limit=20, weights=(3.0, 2.5, 2.0, 1.0))` -> `list[FtsSearchHit]`
- `find_symbol(snapshot, name, kind=None, path_hint=None, limit=50)` -> `list[SymbolMatch]`
- `neighbors(snapshot, node, direction="both", relations=None, min_confidence=0.0, limit=128)` -> `list[EnrichedNeighbor]`
- `traverse(snapshot, seeds, depth=2, direction="both", relations=None, max_nodes=256)` -> `list[EnrichedTraversalNode]`
- `read_source(snapshot, file_id_or_path, byte_start=None, byte_end=None, line_start=None, line_end=None, verify_live=False)` -> `SourceSlice`
- `get_index_status(workspace, cache_dir=None)` -> `dict[str, Any]`
- `audit_snapshot(snapshot, verify_sources=True, reparse=False)` -> `dict[str, Any]`

## SQLite Storage (`schema_version = 1`, WAL + Foreign Keys)

Tables: `metadata`, `workspaces`, `generations`, `source_blobs`, `generation_sources`, `inventory`, `files`, `nodes`, `refs`, `edges`, `fts_docs`, `fts_files` (FTS5 external content `tokenize='unicode61 tokenchars _'`), `cards` (Phase 2+ placeholder, empty in Phase 1), `extraction_cache`.

## OGCSR v1 Binary Directory (`graph_gen_<N>/`)

Little-endian dense arrays ordered deterministically by `(kind, symbol_key)`:
- `node_ids.u64` (`N`)
- `indptr.u64` (`N + 1`), `indices.u32` (`E`), `edge_type.u8` (`E`, values `0..8`), `conf.f32` (`E`)
- `reverse_indptr.u64` (`N + 1`), `reverse_indices.u32` (`E`), `reverse_edge_type.u8` (`E`, values `9..17`), `reverse_conf.f32` (`E`)
- `manifest.json` (`magic="OGCSR"`, `format_version=1`, `schema_version=1`, `schema_hash`, per-array dtype/shape/byte_size/sha256, `manifest_sha256`)
