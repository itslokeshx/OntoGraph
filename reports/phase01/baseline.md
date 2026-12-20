# Phase 1 Baseline Audit

**Date:** 2026-12-19  
**Baseline Git SHA (`main`):** `bf142bd887ff703f7771097a2c27644f5f080660`  
**Implementation Branch:** `phase01/repository-intelligence-v1`  
**Primary Specification:** [`docs/blueprints/v1-final-architecture.pdf`](../../docs/blueprints/v1-final-architecture.pdf)

---

## 1. Host Environment & Tooling

| Property | Measured Value |
| --- | --- |
| OS / Kernel | `Linux-6.8.0-136-generic-x86_64-with-glibc2.39` |
| CPU | 11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz (`x86_64`, 8 logical CPUs) |
| Memory | 15 GiB RAM (7.8 GiB available at audit), 8.0 GiB swap |
| Storage | `/dev/nvme0n1p2` — 234G total, 216G used, **5.7G available** (keep temporary benchmark artifacts bounded and clean) |
| Git | `2.43.0` |
| Python | `3.12.3` |
| SQLite / FTS5 | `3.45.1` / `FTS5` verified available |
| Package Manager | `uv 0.11.26` (`uv.lock` locked) |
| P0 Grammars (offline wheels) | `tree-sitter 0.27.0`, `tree-sitter-javascript 0.25.0` (ABI 15), `tree-sitter-typescript 0.23.2` (TS ABI 14, TSX ABI 14), `tree-sitter-python 0.25.0` (ABI 15) |
| Core Array Libraries | `numpy 2.5.5`, `scipy 1.18.1` |
| Dev / QA Tools | `pytest 9.2.0`, `hypothesis 6.177.1`, `ruff 0.17.8`, `mypy 2.5.0` |

**Important environment finding:** `tree-sitter-language-pack 2.2.0` performs on-demand network downloads into `~/.cache/tree-sitter-language-pack/v2.2.0` when `get_language()` is called for an uncached grammar. To satisfy Phase 1's strict offline / zero-network-during-indexing constraint, core P0 extraction (`javascript`, `typescript`, `tsx`, `python`) uses only the bundled official wheels (`tree-sitter-javascript`, `tree-sitter-typescript`, `tree-sitter-python`), while Level B structural extraction (`json`, `jsonc`, `html`, `css`, `sql`, `yaml`, config files) uses zero-network pure-Python parsers.

---

## 2. Prior Implementation Audit (`archive/v1` before `c604527`)

The superseded Phase 1–2 prototype lived under `archive/v1/` (preserved in git history prior to `c604527`).

### What existed and worked
- **Inventory & source archive (`inventory.py`, `snapshots.py`):** tracked path normalization, exclusions, binary/encoding observations, and byte-exact compressed source snapshots.
- **Full-stack & precision fixtures (`tests/fixtures/`):** clean minimal fixtures for `javascript`, `typescript`, `tsx`, `python`, and `full_stack_web` (React + Axios → Express → Controller → Service, Next.js App Router, FastAPI), plus regression tests for JSONC, route normalization, callback call-site ownership, receiver isolation, and Git co-change history boundaries (`base_commit` exclusion).
- **Schema-8 SQLite graph (`graph_store.py`):** stored File / Function / UIElement nodes with `DEFINES`, `IMPORTS`, `CALLS`, `GIT_CO_CHANGE`, `RENDERS`, `UI_BINDS_HANDLER`, `FETCHES_API_ROUTE` plus inverse edges, and transactional SQLite publication.

### Why replacement / redesign is required for v1.0
1. **Incompatible ontology:** Schema 8 used File / Function / UIElement and 7 edge pairs (`14` directional names), whereas the binding v1.0 spec freezes **6 canonical node kinds** (`PACKAGE`, `FILE`, `SYMBOL`, `ROUTE`, `DATA_ENTITY`, `UNRESOLVED`), **9 forward relation families (`0..8`)**, and **18 directional message IDs (`reverse = family + 9`)**.
2. **Missing OGCSR v1 binary graph & mmap reader:** Schema 8 stored edges only in SQLite tables without immutable `graph_gen_<N>/` CSR/CSC binaries (`indptr.u64`, `indices.u32`, `edge_type.u8`, `conf.f32`, `reverse_*`, SHA-256 `manifest.json`) or atomic SQLite+graph generation leasing.
3. **Missing weighted FTS5 lexical search:** Prior Stage 01 did not provide external-content SQLite FTS5 (`fts_docs` + `fts_files` with weighted `path`, `identifiers`, `literals`, `body` fields).
4. **Resolver precision & Stage 01 gate blockers:** `archive/v1/reports/stage01/final_green_gate.md` left Stage 01 **BLOCKED** due to incomplete independent edge adjudication (`NOT_MEASURED`), cross-module receiver/type blind spots, and name-only fallback edges.
5. **No pre-existing source code in `main` at `bf142bd`:** `src/ontograph/` contained only empty placeholder `__init__.py` files; `tests/` was empty (`0` tests).

---

## 3. Baseline Verification Result

- Existing tests at baseline (`main` `bf142bd`): **0 tests** (empty scaffold).
- P0 Tree-sitter grammar ABI & parse smoke checks: **PASS** (JS ABI 15, TS ABI 14, TSX ABI 14, Python ABI 15).
- `uv.lock` generated and environment verified cleanly offline after sync.

---

## 4. Phase 1 Implementation Sequence (Milestones 01–13)

1. **M01:** Baseline audit, lock environment (`uv.lock`), initialize `reports/phase01/STATUS.md`.
2. **M02:** Config, structured errors, `WorkspaceJail` (path containment / symlink checks), deterministic file inventory, exclusions, and SHA-256 hashing.
3. **M03:** SQLite WAL schema v1 + migrations, compressed SHA-256 CAS `source_store`, and external-content FTS5 (`fts_docs` / `fts_files`).
4. **M04:** Language registry (`doctor` capabilities, Level A/B/C) + offline Tree-sitter AST extractors for JS/JSX/TS/TSX/Python + Level B config/SQL/HTML/CSS/JSONC extractors.
5. **M05:** Deterministic symbol identity (`SYMBOL`), import/export resolution (`tsconfig`/`jsconfig` JSONC, barrels, CommonJS, Python packages), receiver-aware call resolution (`EXACT_BINDING` → `UNRESOLVED`).
6. **M06:** Full-stack UI (`UI_LINK`), HTTP route normalization & bridging (`HTTP_LINK`), and data/config (`ACCESSES_DATA`) resolution + 3 controlled fixtures (including 100+ file fixture).
7. **M07:** OGCSR v1 binary graph compiler (`graph_gen_<N>/`), invariant validator, `mmap` reader, and bounded traversal API.
8. **M08:** Single-writer atomic snapshot publication, reader lease isolation, crash recovery, and SHA-256 incremental synchronization (`incremental == fresh`).
9. **M09:** Optional history-aware Git `CO_CHANGE` extraction with strict `base_commit` ancestor boundary.
10. **M10:** Public Python API (`ontograph`) and full `ontograph` CLI (`doctor`, `index`, `stats`, `search`, `symbol`, `neighbors`, `trace`, `audit`, `verify-source`, `sample-edges`, `handcheck`, `export`).
11. **M11:** Unit, integration, Hypothesis property-based (`incremental == fresh`), security, crash-injection, historical worktree replay (20 commits), and Cases 1–12 regression suite.
12. **M12:** Realistic multi-scale synthetic repository generator (`100`, `500`, `1,000`, `5,000`, `10,000`, `50,000` files) + Level A benchmark runner + real-repository benchmarks.
13. **M13:** Stratified edge sampling (`independent_review_queue.jsonl` with blank verdicts), full Phase 1 documentation (`docs/`), reports (`reports/phase01/*`), and honest G1 matrix.
