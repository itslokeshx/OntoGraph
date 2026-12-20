# Phase 1 Implementation Summary

- **Branch:** `phase01/repository-intelligence-v1`
- **Measurement Base Commit:** `875cea3d38ff73ee46e049e738b599fd27895bcd`
- **Environment:** Python `3.12.3`, SQLite `3.45.1` (`FTS5`), `Linux-6.8.0-136-generic-x86_64-with-glibc2.39` (8 logical CPUs, 15 GiB RAM)
- **Phase Boundary Compliance:** Strictly Phase 1 (`0` neural embeddings, `0` vector stores/FAISS, `0` GNN/LightGBM/PyTorch, `0` MCP servers, `0` LLM calls, `0` network downloads during indexing, `0` execution of indexed repository code)

## Implemented Subsystems

### Core Configuration, Security & Snapshot Lifecycle
- `src/ontograph/config.py`: `IndexPolicy` (configurable exclusions, sensitive file rules, `2 MiB` file cap, FTS5 weights `(3.0, 2.5, 2.0, 1.0)`), `OntoGraphConfig`, deterministic workspace hash directory resolution (`~/.cache/ontograph/<workspace_id>/`).
- `src/ontograph/errors.py`: Structured exception hierarchy (`OntoGraphError`, `WorkspaceBoundaryError`, `LockError`, `SchemaMismatchError`, `CorruptSnapshotError`, `GraphValidationError`, `SourceIntegrityError`, `InvalidQueryError`).
- `src/ontograph/workspace.py`: `WorkspaceJail` canonical containment (`realpath`, `O_NOFOLLOW | O_NONBLOCK`, `fstat` stability checks, bounded retries).
- `src/ontograph/snapshots.py`: Single-writer advisory `WriterLock` (`flock`), shared generation reader leases (`leases/gen_<N>.<pid>.<uuid>.lease`), `SnapshotHandle`, `pin_snapshot`, orphan cleanup with prior-generation rollback if `ready_gen` arrays fail validation.

### Discovery, Hashing, Language Registry & Incremental Pipeline
- `src/ontograph/index/hashing.py`: Streaming SHA-256 helpers and encoding observation (`utf-8`, BOM detection, fallback decoding flags without modifying raw bytes).
- `src/ontograph/index/languages.py`: Extensible language registry across Level A (JS, JSX, TS, TSX, Python via offline Tree-sitter wheels), Level B (JSON, JSONC, HTML, CSS, SQL, YAML, TOML, config), and Level C (general text/code search).
- `src/ontograph/index/inventory.py`: Deterministic repository walk and Git-tracked reconciliation, 100% classification (`INDEXED`, `PARTIAL`, `FAILED`, `EXCLUDED`), `mtime+size` verification hints.
- `src/ontograph/index/incremental.py`: SHA-256 and policy/config-aware change classification (`UNCHANGED`, `ADDED`, `MODIFIED`, `DELETED`, `RENAMED`, `POLICY_CHANGED`, `CONFIG_CHANGED`, `DEPENDENCY_INVALIDATED`) with normalization of `PARTIAL` entries on no-op syncs.
- `src/ontograph/index/git_cochange.py`: Optional `CO_CHANGE` extraction honoring strict `base_commit^` ancestor DAG isolation, mechanical commit downweighting, and unordered `(src < dst)` canonical pairs.
- `src/ontograph/index/pipeline.py`: 18-step atomic publication pipeline (`sync_workspace`), `zlib`+JSON extraction caching (zero `pickle`), and optional fault-injection hooks for crash testing.

### Persistent Storage & FTS5 Lexical Search
- `src/ontograph/storage/schema.py`: Schema v1 DDL (`metadata`, `workspaces`, `generations`, `source_blobs`, `generation_sources`, `inventory`, `files`, `nodes`, `refs`, `edges`, `fts_docs`, `fts_files`, empty `cards` placeholder, `extraction_cache`) + WAL/foreign-key configuration.
- `src/ontograph/storage/migrations.py`: Version verification raising explicit `SchemaMismatchError`, safe `--force` backup and reinitialization (`<db>.bak.<timestamp>`).
- `src/ontograph/storage/source_store.py`: Compressed SHA-256 content-addressed source blob store (`CAS`) with `flush_storage()`, active-lease-aware GC, byte-exact slicing, and hash verification.
- `src/ontograph/storage/fts.py`: External-content FTS5 (`tokenize='unicode61 tokenchars _'`) over weighted `path`, `identifiers`, `literals`, `body`, sanitized query parser, and read-only-safe integrity verification.
- `src/ontograph/storage/database.py`: Connection helpers, atomic staging queries, and `PRAGMA integrity_check` / `foreign_key_check`.

### Structural Extraction (Offline Tree-sitter + Level B)
- `src/ontograph/extractors/base.py`: Canonical AST extraction models (`ExtractedDeclaration`, `ExtractedImport`, `ExtractedReference`, `ExtractedRoute`, `ExtractedDataAccess`, `ExtractionResult`).
- `src/ontograph/extractors/javascript.py` & `src/ontograph/extractors/typescript.py`: Tree-sitter JS/JSX/TS/TSX extractors (functions, classes, methods, hooks, JSX renders/events, ESM/CJS/barrel exports, axios/fetch, Express/Next.js routes, Prisma/Mongoose).
- `src/ontograph/extractors/python.py`: Tree-sitter Python extractor (functions, async, classes, decorators, relative/aliased imports, receiver types, FastAPI router/app routes, SQLAlchemy/SQL evidence).
- `src/ontograph/extractors/web.py`: Zero-network Level B extractors for JSON/JSONC (`tsconfig.json`/`package.json`), HTML, CSS, SQL, YAML, and config key names (never recording secret values).
- `src/ontograph/extractors/registry.py`: Thread-safe `parse()` dispatch using verified offline wheels only.

### Resolution Engine
- `src/ontograph/resolve/symbols.py`: Deterministic file, symbol (`sym:<path>:<qualname>:<kind>` with duplicate discriminator), and `CONTAINS` builders.
- `src/ontograph/resolve/imports.py`: Evidence-backed JS/TS (`tsconfig`/`jsconfig` JSONC aliases, extensions, directory indexes, CommonJS, 3+ hop re-export barrels) and Python package resolution without module execution.
- `src/ontograph/resolve/receivers.py`: Scope-aware local bindings, `this`/`self`/`super`, class inheritance (`INHERITS`), and typed variable propagation.
- `src/ontograph/resolve/calls.py`: Conservative call resolution categorizing `EXACT_BINDING`, `IMPORT_BINDING`, `TYPED_MEMBER`, `LEXICAL_SCOPE`, `INHERITED`, `ROUTE_MATCH`, `SPECULATIVE`, `AMBIGUOUS`, `EXTERNAL`, and `UNRESOLVED` (keeping uncertainty out of trusted message-passing arrays).
- `src/ontograph/resolve/routes.py` & `src/ontograph/resolve/data.py`: Cross-stack UI/HTTP/Data linking with parameterized route normalization (`:id`, `{id}`, `[id]`) and SQL/ORM/config entity linking.

### OGCSR Binary Graph, Public API, CLI, Evaluation & Benchmarks
- `src/ontograph/graph/{ontology,models,compiler,validation,reader,traversal}.py`: Frozen 6/9/18 ontology, `OGCSR v1` binary compiler, vectorized transpose & SHA-256 validator, `mmap` reader, and cycle-safe hub-dampened bounded traversal.
- `src/ontograph/api.py`, `src/ontograph/cli.py`, `src/ontograph/__init__.py`, `src/ontograph/__main__.py`: Public Python API and `ontograph` CLI (`doctor`, `index`, `stats`, `search`, `symbol`, `neighbors`, `trace`, `audit`, `verify-source`, `sample-edges`, `handcheck`, `export`) with `--json`.
- `eval/{audit,equivalence,review_edges}.py`: Structural/source/FTS audit, `canonical_dump()` comparison, stratified edge sampler (`verdict=null`), and Wilson 95% CI scorer (`PENDING_INDEPENDENT_REVIEW` when `reviewed == 0`).
- `benchmarks/{generate_repository,level_a}.py`, `scripts/{run_real_repos,generate_phase01_reports}.py`: Seeded multi-package generator, Level A runner (`100`–`50,000` files), real-repo runner, and report generator.
