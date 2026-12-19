# Phase 1 Architecture Decisions & Trade-Offs

- **Branch:** `phase01/repository-intelligence-v1`
- **Base Commit:** `875cea3d38ff73ee46e049e738b599fd27895bcd`
- **Primary Reference:** [`docs/blueprints/v1-final-architecture.pdf`](../../docs/blueprints/v1-final-architecture.pdf)

## Binding Architecture Decisions (A1–A9)

| ADR | Binding Contract | Concrete Phase 1 Realization & Evidence |
| --- | --- | --- |
| **A1** | Local-first offline indexing; zero ML/network | Core indexing (`src/ontograph/extractors/registry.py`) uses only offline Python wheels (`tree-sitter-{javascript,typescript,python}`) and pure-Python Level B parsers; `tree-sitter-language-pack` on-demand download path is excluded. Zero neural models installed. |
| **A2** | Weighted SQLite FTS5 external-content index | `fts_docs` + `fts_files` (`unicode61 tokenchars _`, weights `3.0 / 2.5 / 2.0 / 1.0`) synchronized transactionally via FTS5 `'delete'`-before-write in `src/ontograph/storage/fts.py`. |
| **A3** | Atomic snapshots + CAS + immutable graph | Compressed SHA-256 `source_store.py` blobs flushed prior to SQL commit; immutable `graph_gen_<N>/` compiled, validated, and SHA-256 sealed before flipping `ready_gen`; active reader leases block premature GC (`src/ontograph/snapshots.py`). |
| **A4** | Frozen 6/9/18 canonical ontology | `NodeKind (0..5)` and `RelationFamily (0..8)` mapped to `18` directional edge types (`reverse = family + 9`) in `src/ontograph/graph/ontology.py`. |
| **A5** | Preserve uncertainty without polluting trust | Only `EXACT_BINDING`, `IMPORT_BINDING`, `TYPED_MEMBER`, `LEXICAL_SCOPE`, `INHERITED`, and `ROUTE_MATCH` emit `trusted=1` edges compiled into OGCSR; `SPECULATIVE`, `AMBIGUOUS`, `EXTERNAL`, and `UNRESOLVED` stay in `refs` / `UNRESOLVED` nodes. |
| **A6** | Pure array / NumPy mmap readiness | OGCSR v1 stores plain little-endian `u64`/`u32`/`u8`/`f32` buffers read via `np.memmap` in `src/ontograph/graph/reader.py` (no PyTorch or NetworkX). |
| **A7** | Untrusted repository boundary | `WorkspaceJail` (`src/ontograph/workspace.py`) rejects `..`, backslashes, external symlinks, and blocks on FIFOs via `O_NOFOLLOW | O_NONBLOCK`; indexed repository code is never executed. |
| **A8** | Strict Git co-change history leakage guard | `git_cochange.py` walks `rev-list <base_commit>^` (excluding `<base_commit>` and descendants) so future patches cannot influence pre-fix graphs. |
| **A9** | Honest evidence gating (`PENDING_INDEPENDENT_REVIEW`) | `eval/review_edges.py` emits blank verdicts (`verdict=null`); Gate `G1-G` cannot pass without human adjudication (`240` queued in `independent_review_queue.jsonl`). |

## Key Implementation Decisions & Legacy Contrasts

1. **Replacement of Schema 8 (`archive/v1`) with Schema v1 + OGCSR v1:**
   Legacy `archive/v1` stored 14 named SQLite edges (`DEFINES`, `IMPORTS`, `CALLS`, `GIT_CO_CHANGE`, `RENDERS`, `UI_BINDS_HANDLER`, `FETCHES_API_ROUTE`) with no FTS5 index and no binary CSR arrays. Phase 1 implements Schema v1 and OGCSR v1 directly while retaining compatibility for all 33 restored regression/full-stack fixtures in `tests/fixtures/`.
2. **Upsert Instead of `INSERT OR REPLACE` on `workspaces`/`generations`:**
   Because `generation_sources` has `FOREIGN KEY (...) ON DELETE CASCADE`, using `INSERT OR REPLACE` on parent rows deleted source mappings for older reader-leased generations. All parent updates now use `INSERT ... ON CONFLICT DO UPDATE`.
3. **Read-Only FTS5 Integrity Check:**
   SQLite rejects `INSERT INTO fts_files(fts_files) VALUES('integrity-check')` on `?mode=ro` / `PRAGMA query_only=ON` snapshot handles. `verify_fts_integrity()` verifies writable connections with SQLite's built-in integrity-check and verifies read-only handles by comparing `fts_docs`, `files`, and `fts_files_docsize` cardinality.
4. **Full SQLite Table Refresh on Active Delta Syncs:**
   On non-empty deltas (`ADDED`/`MODIFIED`/`DELETED`/`CONFIG_CHANGED`/`DEPENDENCY_INVALIDATED`), unchanged files reuse cached CAS blobs and compressed AST extraction caches, while SQLite `nodes`, `refs`, and `edges` are rewritten cleanly inside the single write transaction before recompiling `graph_gen_<N+1>/`. This prioritizes 100% `canonical_dump(incremental) == canonical_dump(fresh)` correctness (trade-off: 1-file edit latency is linear in repository size; documented in `known_limitations.md`).
5. **Conservative `PARTIAL` Normalization in Incremental Check:**
   Files parsed with non-fatal syntax recovery (`ParseStatus.PARTIAL`) transition `PARTIAL -> INDEXED` in inventory classification on re-sync so real repositories with fixture syntax errors (`zod`, `mocha`, `zustand`) achieve zero-work no-op convergence.
