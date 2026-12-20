# Phase 1 Architecture

OntoGraph Phase 1 transforms a repository into a persistent, searchable, incrementally updated, and evidence-backed structural graph stored outside the target repository under `~/.cache/ontograph/<workspace_id>/`.

## Subsystems

```text
WorkspaceJail (workspace.py)
   │  O_NOFOLLOW + O_NONBLOCK bounded reads, canonical realpath jail
   ▼
Inventory & Hashing (index/{inventory,hashing,languages}.py)
   │  100% classification (INDEXED|PARTIAL|FAILED|EXCLUDED) + SHA-256 + encoding observation
   ├──► SourceStore CAS (storage/source_store.py): zlib-compressed SHA-256 blobs
   ├──► Extractors (extractors/{javascript,typescript,python,web,registry}.py)
   │       Level A Tree-sitter (JS/JSX/TS/TSX/Python) + Level B pure-Python static
   ▼
Resolvers (resolve/{symbols,imports,receivers,calls,routes,data}.py)
   │  6 node kinds • 9 forward families • explicit UNRESOLVED/EXTERNAL/AMBIGUOUS/SPECULATIVE
   ├──► Optional Git CO_CHANGE (index/git_cochange.py): strict base_commit ancestor DAG
   ▼
Atomic 18-Step Publisher (index/pipeline.py + snapshots.py)
   │  WriterLock flock -> SQLite WAL + FTS5 -> OGCSR v1 compiler -> validate -> commit ready_gen
   ▼
Public Python API & CLI (api.py, cli.py, eval/)
```

## Canonical Ontology

- **6 Persistent Node Kinds:** `PACKAGE (0)`, `FILE (1)`, `SYMBOL (2)`, `ROUTE (3)`, `DATA_ENTITY (4)`, `UNRESOLVED (5)`
- **9 Forward Relation Families (`0..8`):** `CONTAINS (0)`, `IMPORTS (1)`, `CALLS (2)`, `INHERITS (3)`, `UI_LINK (4)`, `HTTP_LINK (5)`, `ACCESSES_DATA (6)`, `TESTS (7)`, `CO_CHANGE (8)`
- **18 Directional Message Types (`0..17`):** reverse ID = `forward_id + 9`. Unordered `CO_CHANGE` is stored once (`src < dst`) and mirrored cleanly on traversal.

## Atomic Snapshot & Reader Leases

- Single-writer advisory lock (`writer.lock` via `fcntl.flock`).
- Readers acquire a shared lease (`leases/gen_<N>.<pid>.<uuid>.lease`) before opening read-only SQLite (`?mode=ro`, `BEGIN DEFERRED`) and `mmap`ping immutable `graph_gen_<N>/` arrays.
- Orphan cleanup validates active `ready_gen` first (rolling back to prior valid generation if corrupted) and never removes a generation held by a live reader lease.
