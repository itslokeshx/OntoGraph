# Architecture Decision Records (Phase 1 Baseline)

All Phase 1 choices adhere to Binding ADRs **A1–A9** from `docs/blueprints/v1-final-architecture.pdf` (p. 6):

- **A1 (Offline / Zero ML in Indexing):** Phase 1 uses zero neural models, zero embeddings, and zero network requests during indexing; `tree-sitter-language-pack` on-demand grammar downloads are excluded from the core P0 pipeline.
- **A2 (External-Content FTS5):** `fts_docs` + `fts_files` maintained transactionally with explicit FTS5 `'delete'` before updates/deletes and verified by integrity checks.
- **A3 (Immutable OGCSR Generations + CAS):** Graph binaries live in immutable `graph_gen_<N>/` directories compiled and SHA-256 validated before flipping `ready_gen`; reader leases protect active `mmap` handles.
- **A4 (Canonical 6/9/18 Ontology):** Frozen 6 persistent node kinds and 9 forward relation families (`reverse = family + 9`).
- **A5 (Uncertainty Isolation):** `UNRESOLVED`, `EXTERNAL`, `AMBIGUOUS`, and `SPECULATIVE` call sites remain in `refs` (and `UNRESOLVED` nodes) and are excluded from trusted message-passing arrays (`trusted = 0`).
- **A6 (Pure Array Readiness):** OGCSR arrays are plain little-endian NumPy/mmap buffers (`node_ids`, `indptr`, `indices`, `edge_type`, `conf`) requiring zero PyTorch/PyG runtime dependencies.
- **A7 (Workspace Jail & Untrusted Input):** `WorkspaceJail` validates every read via `os.path.realpath`, `O_NOFOLLOW`, `O_NONBLOCK`, and fstat stability checks; repository code is never executed.
- **A8 (Leakage Prevention):** Git `CO_CHANGE` enforces strict `base_commit^` ancestor history so `base_commit` and future commits cannot leak.
- **A9 (Evidence-Driven Gating):** Gate G1-G (`≥ 95%` trusted precision) remains `PENDING_INDEPENDENT_REVIEW` until independent human adjudicators review `reports/phase01/independent_review_queue.jsonl`.
