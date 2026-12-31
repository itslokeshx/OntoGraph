# OntoGraph — Technical Overview (A–Z)

Complete engineering reference for OntoGraph `main` (published PyPI release `ontograph-mcp==2.1.0` plus merged post-`v2.1.0` changes): stack, architecture, bundled Pure-NumPy inference & fast sync, Phase 7–9 universal context compiler, Phase P–P.3 session isolation/source classification/causal evidence packing, canonical `6/9/18` ontology, frozen `features-v1` schema, `OntoGraph-20K v1.1` dataset statistics, held-out & live agent benchmarks, validation gates (`G1`–`G5`), known limitations, operations, and repository layout.

For quick installation and minimal client setup, see the root [`README.md`](../README.md).

- **Published Package:** `ontograph-mcp==2.1.0` on PyPI ([`pypi.org/project/ontograph-mcp/2.1.0/`](https://pypi.org/project/ontograph-mcp/2.1.0/)) with bundled Pure-NumPy `compact_gnn` (`compact_typed_s42_full_v1`, zero PyTorch). Current `main` / branch `v2.1.1` includes unreleased post-`2.1.0` PR #12, PR #13 (Phases P–P.3), and Stage 1 (`ac39e76`).
- **License:** MIT ([`LICENSE`](../LICENSE)) for source code *(raw datasets `Corpus/`, `data/phase03*` stay private; owner-authorized minimal NPZ `compact_typed_s42_full_v1` weights bundle under Path B since `2.1.0` — [`release/licensing_review.md`](release/licensing_review.md))*
- **Binding v1 spec:** [`blueprints/v1-final-architecture.pdf`](blueprints/v1-final-architecture.pdf)
- **Dataset & training reference:** [`DATASET_AND_TRAINING.md`](DATASET_AND_TRAINING.md) · [`OntoGraph-20K` on Hugging Face](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K)
- **Frozen held-out evaluation:** [`../reports/phase03/test_evaluation_protocol.md`](../reports/phase03/test_evaluation_protocol.md) · [`../reports/phase03/test_final_evaluation.md`](../reports/phase03/test_final_evaluation.md)
- **Phase 6–P.3 reports:** [`../reports/phase06_research/frontier_upgrade_final_report.md`](../reports/phase06_research/frontier_upgrade_final_report.md) · [`../reports/phase07_universal/phase07_final_report.md`](../reports/phase07_universal/phase07_final_report.md) · [`../reports/phase_p2/acceptance_report.md`](../reports/phase_p2/acceptance_report.md) · [`../reports/phase_p3/acceptance_report.md`](../reports/phase_p3/acceptance_report.md) · [`../reports/phase_p3/generalization_report.md`](../reports/phase_p3/generalization_report.md)
- **ADRs & security:** [`adr/README.md`](adr/README.md) · [`security/threat_model.md`](security/threat_model.md)

---

## 1. Technology Stack

| Layer | Technology | Role |
| --- | --- | --- |
| **Language & Packaging** | Python `3.11+` (`3.12.3` verified on Linux), `uv`, `hatchling>=1.27` (PEP 639) | Core package, lockfile, lean zero-ML wheel |
| **Parsing & Extraction** | `tree-sitter` (`0.27.0`), `tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`, optional `[grammars]` (`tree-sitter-language-pack`) | Level A ASTs (`Python`, `JS/JSX`, `TS/TSX`) + Universal Tags (`T`: C/C++, C#, Dart, Go, Java, Kotlin, PHP, Ruby, Rust, Swift) with `@reference.call` resolution + passive SCIP auto-discovery |
| **Storage, Cache & Graph** | SQLite `WAL` + external-content `FTS5`, SHA-256 `CAS` (`pack_cas_blobs`), directory-Merkle + git dirty-path sync, Linux `ctypes` `inotify` watcher, `mmap` **`OGCSR v1`** | Atomic snapshot indexing, byte-exact source recovery, fast incremental updates |
| **Math & Default Inference** | `numpy>=1.26`, `scipy>=1.13`, `pathspec>=0.12` | Deterministic `C1` retrieval, frozen 40-slot `features-v1`, **Pure-NumPy float32 `compact_gnn`** (`torch_imported = false`) |
| **Optional ML / Training** | `lightgbm` (`4.7.0`), CPU/CUDA `torch`, `safetensors` | Optional `fast` (`lgb_tuned`) ranker, PyTorch parity backend (`ONTOGRAPH_GNN_BACKEND=torch`), offline model training |
| **Context Compiler** | `selection.py`, `excerpts.py`, `planner.py`, `graph_evidence.py`, `markdown_renderer.py`, `delivery.py`, `expansion.py`, `p3_policy.py` | Behavioral handler selection, 3-pass AST branch folding, folded-primary budget sharing, concave knapsack, `4,800 B` balanced / `<= 9,800 B` inline Markdown, verified conversation-scope anti-churn, semantic continuation labels |
| **MCP Server (`[mcp]`)** | Official Python SDK `mcp==2.4.0` (`2026-07-28` + `2025-11-25`), `starlette`, `uvicorn` (`proxy_headers=False`), `PyJWT`, `cryptography` | Read-only `stdio` and loopback `streamable-http`; `compact` (3 tools, `1,636 B` result / `1,670 B` env) & `full` (7 tools, `4,135 B` result / `4,169 B` env) profiles; `155 B` `SERVER_INSTRUCTIONS` |
| **Testing & Quality** | `pytest`, `hypothesis`, `ruff`, `mypy --strict`, `@modelcontextprotocol/conformance@0.2.0`, `scripts/run_agy_ab_eval.py`, `scripts/eval_ontograph.py` | Unit, property, security, parity, conformance, 50K–73K scale, Phase P.3 multi-language ablations, and live paired agent benchmarks |

---

## 2. System Architecture

All ranking modes, wire formats, and MCP profiles share **one index, one candidate pool, one frozen 40-slot feature schema (`features-v1`), and one read-only snapshot contract** — switching rankers or tool profiles never requires re-indexing.

```text
Repository (read-only)                                 User Query / Stack Trace / Log
  WorkspaceJail (O_NOFOLLOW, O_NONBLOCK, fstat)          Phase 4B streaming input processor
  Merkle / git dirty-path / Linux inotify watcher        UTF-8 byte caps + ProductionRedactor
  Parallel Tree-sitter AST + Universal Tags + SCIP       Deterministic diagnostic distillation
  Atomic SQLite WAL/FTS5 + OGCSR v1 + packed CAS
                    │                                                  │
                    └───────────────────────┬──────────────────────────┘
                                            ▼
          Task-Aware Intent Router (9 intents; zero ML on non-bug tasks)
            ├─ General tasks (architecture / task-context / find_symbol / trace / impact)
            │    └─ Single-scan FTS5 + hub-dampened typed ontology traversal
            └─ Bug localization (`locate_bug` / `ontograph locate`)
                 │
                 ▼
          Stage 1: Candidate Retrieval (Lanes A–D)
            • Lane A (direct):  exact paths, stack frames, symbols, routes (protected)
            • Lane B (flat):    single-scan weighted BM25 FTS5 (path 3, ident 2.5, lit 2, body 1)
            • Lane C (graph):   1–2 hop traversal on trusted edges (fanout ≤ 32, hub-dampened)
            • Lane D (recover): broadened search when initial overlap is weak
                 │
                 ▼
          Stage 2: Bounded Projection & Frozen features-v1 (40 slots)
            • Subgraph cap: ≤ 512 nodes, ≤ 8,192 directed edges (18 directional relations)
                 │
                 ▼
          Stage 3: Local CPU Ranking (`auto`: compact_gnn → lgb_tuned → light_c1)
            • compact_gnn (511.6 KB .npz) — Pure-NumPy float32 default (zero PyTorch)
            • lgb_tuned   (976.5 KB .txt) — optional LightGBM LambdaMART
            • light_c1    (deterministic) — zero-dependency floor
                 │
                 ▼
          Stage 4: Phase 7 Universal Context Compiler
            • Behavioral selector (`selection.py`) + handler-aware `<anon>` closure logic
            • Mounted-router & rare shared-literal post-ranking links (`graph_evidence.py`)
            • 3-pass stopword-aware AST folding & docstring compaction (`excerpts.py`)
            • Concave knapsack (`cost**0.35`) + 1-hop intra/cross-file bundling (`planner.py`)
            • `COMPLETE FILE` + skeleton tiers; strict `include_tests=False` suppression
            • Cross-tool session anti-churn (`delivery.py` / `expansion.py`)
            • Token-Native Markdown (`markdown_renderer.py`, `<= 9,800 B` inline) or JSON (`ontograph-pack-v1`)
                 │
                 ▼
          Stage 5: Universal Read-Only MCP Server (`mcp==2.4.0`)
            • `compact` (3 tools: 1,636 B result / 1,670 B env) or `full` (7 tools: 4,135 B result / 4,169 B env)
            • `stdio` (default) & loopback `streamable-http` • 32/32 conformance • `expand_context` batch up to 6
```

### Ranking Modes

| CLI / MCP Mode | Model / ID | Scoring Method | Default Runtime Deps | Selection / Fallback |
| --- | --- | --- | --- | --- |
| **`auto`** *(default)* | `compact_gnn → lgb_tuned → light_c1` | Picks highest available verified local ranker lazily | Core NumPy/SciPy only for `compact_gnn` & `light_c1` | `deg: false` for normal selection; `deg: true` only on bundle error or explicit override miss |
| **`graph`** | `compact_gnn` (`RelGATv2Reranker`) | 2-layer sparse typed attention (`H=64`, `4` heads, `126,151` params, `511.6 KB` `.npz`) | **`numpy` + `scipy` (default)**; optional `ONTOGRAPH_GNN_BACKEND=torch` | Falls back to `fast` → `light` |
| **`fast`** | `lgb_tuned` (LambdaMART) | `366` trees on raw `features-v1` (`976.5 KB` `.txt`, in-memory SHA-256 TOCTOU-safe load) | `lightgbm` | Falls back to `light` |
| **`light`** | `graph_assisted_c1` (`C1`) | Exact anchors + weighted BM25 + 1–2 hop trusted graph discovery | Core only | Always available |

*(Excluded research controls retained for reproducibility: `lgb_default` [`best_iteration=2`], `mlp_control` [`528,964` params, feature-only residual MLP], `primary_gnn` [`1,070,088` params, `3L, H=160, 4h`].)*

### Key Architectural Decisions (`A1`–`A9`, [`adr/README.md`](adr/README.md))

- **A1 (Offline / Zero ML in indexing):** Deterministic parsing, SQLite FTS5, and binary graph compilation; zero bulk embeddings.
- **A2 (External-content FTS5):** Transactional SQLite `WAL` + `fts_docs` / `fts_files` with single-scan `all_bm25_by_id` scoring.
- **A3 (Crash-safe snapshots):** Immutable `graph_gen_<N>/` `OGCSR v1` directories + packed SHA-256 `CAS` with reader leases and session snapshot pinning (`pin_snapshot(..., generation=...)`).
- **A4 (Canonical `6/9/18` ontology):** `6` node kinds (`PACKAGE`, `FILE`, `SYMBOL`, `ROUTE`, `DATA_ENTITY`, `UNRESOLVED`), `9` forward relation families (`CONTAINS`, `IMPORTS`, `CALLS`, `INHERITS`, `UI_LINK`, `HTTP_LINK`, `ACCESSES_DATA`, `TESTS`, `CO_CHANGE` [disabled in v1]), and `9` reverse edges (`family + 9` = `18` directional IDs).
- **A5 (Uncertainty isolation):** Unresolved/ambiguous refs remain in `refs` and never enter trusted message-passing arrays.
- **A6 (Pickle-free artifacts):** `OGCSR v1`, `.npz` (`allow_pickle=False`), `.safetensors`, and in-memory UTF-8 LightGBM `model_str`.
- **A7 (Workspace jail & zero execution):** `WorkspaceJail` (`realpath`, `O_NOFOLLOW`, `O_NONBLOCK`, `fstat`), credential exclusions, zero repo execution.
- **A8 (Leakage prevention):** Strict pre-fix `base_commit` graphs; post-hoc ground truth; zero owner/family/commit/hash overlap across splits.
- **A9 (Evidence-driven gating):** Rankers promote only when paired repo-family-clustered bootstrap 95% CIs beat baselines under pre-registered protocols.

---

## 3. Phase 6 & Phase 7 Subsystems

### Pure-NumPy Exact `compact_gnn` (`src/ontograph/inference/numpy_gnn.py`)
Implements exact float32 `RelGATv2Reranker.forward` directly from verified `ontograph_compact.npz` using `numpy` and `scipy.special.erf` (`np.maximum.at` / `np.add.at` segmented softmax). PyTorch is never imported on the default MCP/inference read path (`torch_imported = false`). `ONTOGRAPH_GNN_BACKEND=torch` remains available for parity and training checks.

### Parallel Sync, Merkle Fast Path & Polyglot Calls (`src/ontograph/index/`, `resolve/`)
- **Parsing:** `_parse_single_file` runs in `ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1))`; SQLite writes remain batched and single-threaded.
- **Sync:** Per-directory `(mtime_ns, child_count, subtree_hash)` Merkle metadata, `git status --porcelain` dirty-path fast path (`partial_inventory=True`), zero-dependency Linux `ctypes` `inotify` watcher with automatic Merkle polling fallback, and `reuse_ogcsr_generation` manifest reuse (`454 ms → 1.32 ms` on body-only edits).
- **Cross-boundary linking:** Mounted-router prefix propagation (`mount_targets`) with parameterized template-literal normalization (`/items/${id}/action` → `/items/:param/action`) in `resolve/routes.py`, plus language-agnostic rare shared-literal post-ranking linking (`2 <= df <= 8` across call-arg string literals in non-test, non-locale files) in `resolve/literals.py`.
- **Polyglot & SCIP:** `universal_tags.py` maps `@reference.call` captures into `ExtractedCall` records resolved via import-scoped + unique-name matching (`resolve_all_calls`). `resolve/scip.py` passively auto-discovers valid local `index.scip.json` / `.ontograph/scip.json` artifacts with SHA-256 freshness validation.

### Universal Context Compiler & Lean MCP (`src/ontograph/context_packing/`, `mcp/`)
- **Behavioral selection (`selection.py`):** AST-aware `<anon>` closure scoring (keeps `0.0` penalty for substantive `>= 4`-line closures with branching, state mutation, `await`, or `return`; penalizes `< 4`-line callbacks by `-8.0`), local IDF weighting, passive-type/generated-file filtering, and substance floor.
- **Folding & compaction (`excerpts.py`):** 3-pass stopword-aware AST branch folding for oversized functions (retains signature, guards, concept-matching blocks, return/throw; collapses unrelated `>= 8`-line siblings into line-numbered markers with `complete=False, folded=True` + `expand_context` handle) and lossless `compact_verbose_docstrings()`.
- **Joint packing (`planner.py`):** Concave knapsack (`cost**0.35`) with second-pass fill, 1-hop intra-file callee + cross-file caller/callee auto-bundling, `deep`-mode 3-tier `COMPLETE FILE` + skeleton delivery, and strict `include_tests=False` suppression across spans, paths, and unexpanded lists.
- **Token-Native Markdown (`markdown_renderer.py`):** Cuts BPE overhead vs escaped JSON and enforces `MAX_INLINE_MARKDOWN_BYTES = 9_800` so responses stay strictly below `10 KiB` MCP client disk-spill thresholds (preventing extra `read_file(output.txt)` turns).
- **Cross-tool session memory (`delivery.py`, `expansion.py`):** Post-render, post-clamp accounting (`_span_survived_final_text()`) with verified conversation-scope isolation (`_transport_scope()` vs `_session_scope()` rejecting bare STDIO, connection IDs, and bare HTTP `mcp-session-id`), interval-list `_scope_symbols` coalescing, disk-edit invalidation, and `ALREADY DELIVERED` / duplicate-edge / repeat-query Jaccard guards.
- **Universal source classification & causal planner (`retrieval/source_classifier.py`, `context_packing/p3_policy.py`):** 9-category, 12-language path/header classifier with JVM `src/main/` guard (zero non-production inline displacement in `V0`–`V7`), request-cost-aware causal evidence planning, passive field-only struct exclusion, selective demotion of same-file synthetic `<name@line>` callbacks, folded-primary budget sharing (`1,850 B` balanced / `3,200 B` deep), progressive Markdown shedding order (#3+ decoy bodies before primary sub-spans), index-keyed semantic continuation labels with `>8`-handle `cont_meta` alignment, and strict unquoted symmetric dotted code-member exemption in secret redaction (`_is_safe_code_member_access()`).
- **High-speed 75K retrieval (`retrieval/`, `storage/`):** Single-scan FTS5 (`all_bm25_by_id`), `O(1)` boundary `_field_mask` + `sha256` cache + `skip_bits`, cached OGCSR reuse, indexed intra-file callee `CROSS JOIN` (`265.6 ms → 0.12 ms`), `symbol_key` `FILE`-node lookup (`6.4×` faster), and cached `.gitignore` specs.
- **MCP surface & IDE rules (`mcp/server.py`, `client_configs.py`, `setup_ux.py`):**
  - **`full` profile (7 tools, `4,135 B` result / `4,169 B` envelope):** `get_codebase_context`, `get_task_context`, `locate_bug`, `find_symbol`, `trace_dependencies`, `expand_context`, `get_index_status`.
  - **`compact` profile (3 tools, `1,636 B` result / `1,670 B` envelope `<= 1,900 B`):** `locate_bug` (supports `task_type='task'|'architecture'`), `inspect_symbol` (batched up to 8 via `symbols=[...]`, preserves `path_hint`, unique-production auto-inlining), `expand_context` (batched up to **6** handles via `ids=[...]`, supports `handle='status'`).
  - **`SERVER_INSTRUCTIONS`:** `155 B <= 160 B`; `generate_ide_rules("opencode")` renders `405 B <= 450 B`.
  - **`--wire-format markdown`:** Default in `ontograph setup` (note: `ontograph serve` defaults to `json` unless `--wire-format markdown` is passed for backwards compatibility).
  - **`--install-rules`:** Safely inserts/updates a marked universal rules block (`<!-- ontograph:rules:start/end -->`) for all 13 clients (e.g., `GEMINI.md`, `AGENTS.md`, `CLAUDE.md`, `.cursor/rules/ontograph.mdc`, `.github/copilot-instructions.md`), instructing Call-1 `locate_bug`, trusting `[COMPLETE FILE]`/`[COMPLETE]` blocks, expanding `[PARTIAL]` before editing, and batching gap fills.

---

## 4. Supported Languages & Frozen Feature Schema (`features-v1`)

### Language Tiers
- **Level A (Tree-sitter AST):** `Python`, `JavaScript`, `JSX`, `TypeScript`, `TSX` (`1,302 / 1,892` = `68.8%` of held-out test cases).
- **Level T (optional `[grammars]` Universal Tags + `@reference.call`):** `C`, `C++`, `C#`, `Dart`, `Go`, `Java`, `Kotlin`, `PHP`, `Ruby`, `Rust`, `Swift`.
- **Level B / C (lexical + weighted FTS5):** All remaining text, config, SQL, and documentation files.

### Frozen 40-Slot Schema (`features-v1`)
Digest: `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2` · Ontology hash: `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc`

| Slots | Group | Count | Notes |
| --- | --- | ---: | --- |
| `0–7` | Lexical / BM25 (`bm25_raw_neg_norm`, `bm25_recip_rank`, `bm25_margin_top1`, field hits, term coverage) | `8` | Active |
| `8–15` | Exact & Diagnostics (`is_direct_anchor`, `is_stack_frame`, `is_explicit_path`, symbol/route/literal, ambiguity, frame count) | `8` | Active |
| `16–21` | Semantic (`sem_t1_*`, `sem_t2_*`) | `6` | Disabled (`0.0`) in v1 |
| `22–31` | Graph Structure (in-projection, graph-discovered, hop inverse, dampened score, log degrees, relation touches) | `10` | Active |
| `32–37` | File Properties (log size, parse status flags, test/doc/vendor flags) | `6` | Active |
| `38–39` | Meta / History (`channel_count_norm`, `cochange_prebase_score`) | `2` | Slot `39` disabled (`0.0`) in v1 |

---

## 5. Phase-by-Phase Progress & Gates

| Phase | Summary | Gate / Receipt |
| --- | --- | --- |
| **Phase 1** | Tree-sitter AST, typed resolver, SQLite WAL + FTS5, `OGCSR v1`, SHA-256 CAS, incremental sync, `WorkspaceJail` | **G1 PASS** ([`reports/phase01/`](../reports/phase01/)) |
| **Phase 2** | Streaming log distiller, query compaction, Lanes A–D retrieval, frozen `features-v1` | **G2 PASS** ([`reports/phase02/`](../reports/phase02/)) |
| **Phase 3B–3F** | `OntoGraph-20K v1.1` graphs (`17,068` succeeded), 5 `seed=42` models, frozen held-out test (`n=1,892`) | **G3 Partial** (single seed; [`test_final_evaluation.md`](../reports/phase03/test_final_evaluation.md)) |
| **Phase 4A–4G** | TOCTOU-safe inference, diagnostic processor, 9-intent intelligence, `ontograph-pack-v1`, MCP server (`mcp==2.4.0`), `proxy_headers=False`, `32/32` conformance, `0.1.0rc1` RC, MIT license | **G4 `PASS_WITH_WARNINGS`** ([`reports/phase04/`](../reports/phase04/)) |
| **Phase 5A–5E.3** | Unified expansion store, NL morph/prefix recovery, MCP progress notifications, optional tray UI, behavioral span selection, post-pack delivery accounting, pre-registered agent eval harness | Verified ([`reports/phase05/`](../reports/phase05/)) |
| **Phase 6 (`P0`/`P1`/`R0`/`R1`)** | Pure-NumPy `compact_gnn` default (`torch_imported=False`), parallel Merkle/dirty-path/inotify sync, AST folding, `poly10k` Universal Tags calls + passive SCIP, schema slimming, `R0` inference controls, `R1` fusion ablation (rejected as neutral) | **PASS** (R0 GPU retrain pending; [`frontier_upgrade_final_report.md`](../reports/phase06_research/frontier_upgrade_final_report.md)) |
| **Phase 7.1–7.6** | Universal Cross-IDE Token Compiler: concave knapsack, 3-pass folding, docstring compaction, Token-Native Markdown (`<= 9,800 B` zero-spill), `compact` 3-tool profile, batched `inspect_symbol`, cross-tool anti-churn, `--install-rules`, sub-second 75K SQLite, live headless `agy` A/B across 3 scales | **PASS** ([`phase07_final_report.md`](../reports/phase07_universal/phase07_final_report.md)) |
| **Phase 8** | Core Token-Compiler & Call-1 Precision Upgrade: executable body vs docstring hit weighting (`0.25×` docstring discount), `#1`-file primary floor, universal `compress_long_span()`, session-dedup budget reallocation, compact `## Impact` caller/test footer, and `tools/list` schema stripping (`1,754 B` wire / `1,613 B` compact JSON) | **PASS** (`pytest` regression suite) |
| **Phase 9** | All-Scale (`10` to `75K` files) & Polyglot Hardening: bounded-RAM streaming cold index (`forkserver` MP, zero multi-threaded `fork()` warnings), slim SQLite (`contentless_delete=1` FTS5 on SQLite `>= 3.43` with pre-`3.43` fallback, `4.72×` smaller `fts_docs`; zlib `extraction_cache`; internal-only `refs`), confidence-gated adaptive packing, all-language comment/docstring compaction, universal `< 5%` AST error-ratio parse gating, repo-adaptive path-segment IDF, and structural import/call resolution for Go (`go.mod`), Rust (`crate::`/`super::`/`self::`/`mod`), Java/Kotlin, and C/C++. Measured on `17,705`-file `langgenius/dify`: `115.6 s` cold (`1,155 MiB` peak RSS), `261–268 ms` 1-file sync, `-52.6%` BPE payload tokens across 6 tasks (`7/7` responses `<= 9,800 B`). | **PASS** (`374 passed, 11 skipped`) |
| **V2.0.0 (`Phase J–M`)** | Published `ontograph-mcp` on PyPI, terminal output compressor (`ontograph run` + OpenCode `execute.after` plugin), adaptive routing (`Phase C`–`F`), `is_forbidden_workspace_root()` hardening, cross-platform CI. Phase J (`48` matched / `96` scheduled `OpenCode v2.6.6` trials): `-27.65%` TPST, `-48.29%` fresh, `-89.1%` terminal bytes (`-3.80%` across all `96`). | **PASS** ([`final_release_checklist.md`](../reports/phase08/final_release_checklist.md)) |
| **V2.1.0 (`Phase Q–X`)** | Bundled minimal NPZ Pure-NumPy `compact_typed_s42_full_v1` (`126,151` params, `511.6 KB`), pinned SHA-256 `importlib.resources` loader, `ontograph doctor --gnn [--json]`, cross-platform wheel/sdist E2E (`publish.yml` `52012766191`). | **PASS** (published on PyPI) |
| **PR #12 (`9ae5661`)** | Incremental delta sync refresh for unchanged dependents when imported definitions change (`delta.py`, `pipeline.py`). | **PASS** (`test_incremental_importer_refresh.py`) |
| **Phase P–P.2 (`PR #13`)** | Search/crash compaction (`terminal.py`, `verification.py`, `adapters.py`, `session_ledger.py`), direct MCP exposure vs Code Mode, `SERVER_INSTRUCTIONS` slimming (`155 B`), unseen `fastapi/typer` evaluation (`-11.20%` total, `-12.60%` solved `TY2+TY3`). | **PARTIAL** ([`phase_p2/acceptance_report.md`](../reports/phase_p2/acceptance_report.md)) |
| **Phase P.3 (`PR #13`)** | Verified conversation-scope isolation (`90.9% -> 0.0%` false dedup), 9-category 12-language `source_classifier.py` (`8.7% -> 0.0%` non-prod displacement), causal planner, folded-primary budget sharing, 6-handle batched `expand_context`, labeled continuations, `PhaseP3Policy` `V0`–`V7` ablations across 7 repos / 5 languages (`542 passed, 0 failed, 11 skipped`). | **PARTIAL** ([`phase_p3/acceptance_report.md`](../reports/phase_p3/acceptance_report.md)) |
| **Stage 1 (`ac39e76`)** | Isolated symbol/stale/expand/classifier fixes and offline evaluation runner (`scripts/eval_ontograph.py`). | **PASS** (`test_v3_isolated_defects.py`, `test_eval_ontograph.py`) |

| Gate | Criteria | Status |
| --- | --- | --- |
| **G1** | Inventory, CAS recovery, incremental equivalence, crash safety, edge precision | Complete |
| **G2** | Protected-anchor retention, `≥ 90%` any-gold dev coverage, log distill speed, frozen config | Complete |
| **G3** | Zero leakage, `≥ 3` seeds, `.npz` parity `≤ 1e-5`, paired CI over `C4`/MLP/controls | Partial *(single seed `42`; parity `2.44e-6` met; retrained multi-seed GPU run pending)* |
| **G4** | Read-only MCP tools, cancel/timeout, budget, byte-fidelity, jail, conformance, 50K scale | `PASS_WITH_WARNINGS` *(local Linux complete; remote OAuth IdP & macOS/Windows NTFS unverified)* |
| **G5** | Live agent evaluation, accuracy preservation, end-to-end token/latency savings | Live headless `agy` A/B validated across 3 scales (`697` / `2,761` / `73,771` files); larger multi-repeat cross-client trials open |

---

## 6. Dataset Statistics (`OntoGraph-20K v1.1`, Private)

| Split | Source Rows | Excluded | Eligible | Succeeded | Failed (0.0 Credit) | Shards / Size | `SHA256SUMS` |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| **Train** | `13,278` | `1` | `13,277` | `13,227` (`99.62%`) | `50` | `607` (train+val, `194 MB`) | `1,222 / 1,222` |
| **Validation** | `2,000` | `45` | `1,955` | `1,951` (`99.80%`) | `4` | *(included above)* | *(included above)* |
| **Held-Out Test** | `2,000` | `108` | `1,892` | `1,890` (`99.89%`) | `2` | `91` (`20.6 MB`) | `190 / 190` |
| **Total** | **`17,278`** | **`154`** | **`17,124`** | **`17,068` (`99.67%`)** | **`56`** | `698` | Verified |

- **Zero cross-split overlap:** `train∩val = train∩test = val∩test = 0` across `instance_id`, canonical/original repo & owner, `repo_family_id`, source/issue URLs, `base_commit`, `statement_sha256`, and `gt_patch_sha256`.
- **Test composition (`n=1,892`):** `Python` `685`, `TypeScript/TSX` `409`, `Other` `254`, `JavaScript/JSX` `208`, `Java` `125`, `PHP` `92`, `Rust` `61`, `Go` `58` · `multi_file=1,056` (`55.8%`), `cross_stack=96` (`5.1%`), `mixed_language=79` (`4.2%`), `has_explicit_gold_path=304` (`16.1%`).

---

## 7. Frozen Held-Out Bug-Localization Benchmarks (`n = 1,892`, Seed `42`)

Protocol frozen prior to test scoring ([`test_evaluation_protocol.md`](../reports/phase03/test_evaluation_protocol.md), `SHA-256: 94cc6ef1...`). Zero retraining or test tuning. Full JSON: [`test_final_evaluation.json`](../reports/phase03/test_final_evaluation.json).

### Main Results (Native Exported Policies)

| System | E2E `nDCG@10` | `nDCG@5` | `MRR` | `Hit@1` | `Hit@3` | `Hit@5` | `Hit@10` | `R@5` | `R@10` | `Any-Gold` | `All-Gold` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `weighted_bm25` | `0.5487` | `0.4998` | `0.5720` | `0.4228` | `0.6702` | `0.7574` | `0.8462` | `0.5754` | `0.7057` | `0.9783` | `0.8938` |
| `graph_assisted_c1` (`light`) | `0.5490` | `0.4994` | `0.5717` | `0.4218` | `0.6707` | `0.7579` | `0.8462` | `0.5752` | `0.7070` | **`0.9836`** | **`0.9228`** |
| `lgb_default` (`protect=False`) | `0.5788` | `0.5301` | `0.6062` | `0.4757` | `0.6882` | `0.7733` | `0.8584` | `0.5937` | `0.7244` | `0.9836` | `0.9228` |
| **`lgb_tuned`** (`fast`) | `0.6051` | `0.5606` | `0.6327` | **`0.4989`** | `0.7236` | `0.8013` | `0.8774` | `0.6267` | `0.7468` | `0.9836` | `0.9228` |
| `mlp_control` (`protect=True`) | `0.6013` | `0.5556` | `0.6262` | `0.4873` | `0.7183` | `0.7997` | `0.8795` | `0.6250` | `0.7491` | `0.9836` | `0.9228` |
| **`compact_gnn`** (`graph`, default) | **`0.6116`** | **`0.5677`** | **`0.6345`** | `0.4963` | **`0.7315`** | **`0.8087`** | **`0.8916`** | **`0.6405`** | **`0.7612`** | `0.9836` | `0.9228` |
| `primary_gnn` (`protect=True`) | `0.6054` | `0.5587` | `0.6290` | `0.4905` | `0.7225` | `0.8029` | `0.8901` | `0.6301` | `0.7570` | `0.9836` | `0.9228` |

### Paired Repo-Family-Clustered Bootstrap 95% CIs (`912` Clusters, `2,000` Resamples)

| Comparison (`A − B`) | `Δ nDCG@10` | 95% CI | Sig `+`? |
| --- | ---: | --- | --- |
| `compact_gnn − graph_assisted_c1` | `+0.0626` | `[+0.0548, +0.0704]` | `True` |
| `compact_gnn − weighted_bm25` | `+0.0630` | `[+0.0550, +0.0707]` | `True` |
| **`compact_gnn − lgb_tuned`** *(native primary)* | **`+0.0065`** | **`[-0.0001, +0.0129]`** | **`False`** |
| `compact_gnn − mlp_control` | `+0.0103` | `[+0.0046, +0.0159]` | `True` |
| `compact_gnn − primary_gnn` | `+0.0062` | `[+0.0015, +0.0110]` | `True` |
| `lgb_tuned − graph_assisted_c1` | `+0.0561` | `[+0.0475, +0.0651]` | `True` |

*(Matched `hard_band_on` diagnostic sensitivity: `compact_gnn − lgb_tuned = +0.0068 [+0.0003, +0.0130]`. Language slices & original PyTorch cold-eval latency live in [`test_final_evaluation.md`](../reports/phase03/test_final_evaluation.md).)*

---

## 8. Phase 6 Systems & Research Results

Full report: [`../reports/phase06_research/frontier_upgrade_final_report.md`](../reports/phase06_research/frontier_upgrade_final_report.md).

| Metric | Before | After | Status |
| --- | ---: | ---: | --- |
| `compact_gnn` max abs diff vs PyTorch (`1,951` val) | — | `2.44e-06` (`2.38e-07` in `.venv-ml`) | PASS (`< 1e-5`) |
| Cold model init (`.venv-ml` / base `.venv`) | `1,113.52 ms` | **`10.27 ms` / `10.54 ms`** (`108.4×` faster) | PASS (`< 25 ms`) |
| Steady RSS (standalone / full MCP server) | `349–831 MiB` (torch) | **`63.36 MiB` / `115.04 MiB`** | PASS (`< 180 MiB`) |
| Warm `locate_bug` (small repo, base `.venv`) | — | **`8.58 ms` median / `9.11 ms` p95** | PASS (`torch=False`) |
| 50K cold index (packed CAS + bulk FTS5) | `25,311 ms` | **`13,703.65 ms`** (`13,952.30 ms` wall) | PASS (`< 15 s`) |
| 50K 1-file body `dirty_paths` sync | `5,561 ms` | **`61.64–107.30 ms`** (`87.46–131.60 ms` wall) | PASS (`< 150 ms`) |
| 50K `graph_compile` (body-only edit) | `448 ms` | **`1.32–1.43 ms`** (`payload_reused=True`) | PASS |
| `poly10k` trusted call edges (`10,000` files) | `0` | **`5,000`** (`1,000` each: C++, Go, Java, PHP, Rust) | PASS |
| MCP `tools/list` (`full` 7-tool slimming) | `10,098 B` | **`4,135 B` result / `4,169 B` env** (`compact`: **`1,636 B` result / `1,670 B` env**) | PASS |

- **`R0` inference-time causal controls (`nDCG@10`, `n=1,892`):** `compact_gnn` (`0.6117` torch) beats `homogenized_infer` (`0.5888`, **`+0.0229 [+0.0163, +0.0297]`**), `edge_shuffled_infer` (`0.5977`, **`+0.0139 [+0.0085, +0.0190]`**), and `drop_edges_infer` (`0.5833`, **`+0.0284 [+0.0217, +0.0354]`**). Retrained 3-seed + retrained controls remain **`PENDING_GPU_TRAINING`**: `python scripts/run_phase06_r0_r1.py --all --device cuda`.
- **`R1` fusion ablation (`0.35 * gnn + 0.65 * lgb`):** Scored `0.6117` `nDCG@10` — neutral vs standalone `compact_gnn` (`+0.0001 [-0.0039, +0.0038]`), so **not promoted**. Standalone Pure-NumPy `compact_gnn` remains the default.

---

## 9. Phase 7 Universal Token Compiler — Live Headless `agy` A/B Results

All runs executed sequentially on `.git`-stripped workspaces (`gemini-helium-medium`, `--mode plan --output-format stream-json --no-server --disable-slash-commands`, zero-PyTorch `.venv/bin/ontograph`, `--tool-profile compact --wire-format markdown --budget deep`, opt-in `GEMINI.md` rules on assisted arms only). Full report: [`../reports/phase07_universal/phase07_final_report.md`](../reports/phase07_universal/phase07_final_report.md).

### 9A. 3-Scale Results (Small, Medium, and 75K)

| Codebase (Scale & Split) | Runs | Arm | Fresh Input | Cumul Input (`in+cache`) | Total (`in+out`) | Wall Sec | Native Calls | Sch / MCP | Unguided Call-1 | Score |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`sqlalchemy/sqlalchemy`** (`697` Py, unseen, `bed55b4`) | `6/6` | `baseline` | `31,912` | `89,935` | `37,793` | `31.2s` | `6.0` | `0 / 0` | `0%` | `1.000` |
| | | `guided` | **`27,355` (`-14.3%`)** | `93,569` (`+4.0%`) | **`32,203` (`-14.8%`)** | **`27.9s` (`-10.5%`)** | **`5.0` (`-16.7%`)** | `1 / 1` | — | `1.000` |
| | | `unguided` | **`31,498` (`-1.3%`)** | `122,472` (`+36.2%`; T1 **`-22.2%`**) | **`37,293` (`-1.3%`)** | `36.5s` (T1 `-2.7%`) | `7.5` | `1 / 1` | **`2/2`** | `1.000` |
| **`nestjs/nest`** (`2,761` TS, *train-split overlap noted in Phase J.5*, `bed55b4`) | `6/6` | `baseline` | `37,702` | `182,054` | `43,036` | `51.7s` | `18.0` | `0 / 0` | `0/2` | `1.000` |
| | | `guided` | **`30,729` (`-18.5%`)** | **`114,656` (`-37.0%`)** | **`36,315` (`-15.6%`)** | **`37.5s` (`-27.4%`)** | **`10.0` (`-44.4%`)** | `1 / 1` | — | `1.000` |
| | | `unguided` | **`34,937` (`-7.3%`)** | **`153,424` (`-15.7%`)** | **`39,252` (`-8.8%`)** | **`34.8s` (`-32.7%`)** | **`11.5` (`-36.1%`)** | `1 / 1` | **`2/2`** | `1.000` |
| **`PostHog/posthog`** (`73,771` files, `28e51a8` 18-run) | `18/18` | `baseline` | `46,735` | `252,669` (`med 232,582`) | `53,862` | `44.2s` | `11.0` | `0 / 0` | `0/6` | `0.990` |
| | | `guided` | **`35,532` (`-24.0%`)** | **`241,468` (`-4.4%`)** | **`42,035` (`-22.0%`)** | `46.2s` | **`4.8` (`-56.1%`)** | `2.8 / 2.2` | — | **`1.000`** |
| | | `unguided` | `51,064` (`+9.3%`) | `255,026` (**`med -10.7%`**) | `57,727` | **`42.4s` (`-4.1%`)** | **`6.7` (`-39.4%`)** | `2.0 / 1.0` | **`6/6`** | **`1.000`** |
| **`PostHog` Task 1 inline** (`53cf37e`) | `2/2` | `guided` vs `base` | **`43,094` vs `63,333` (`-32.0%`)** | **`139,466` vs `256,987` (`-45.7%`)** | **`47,940` vs `70,689` (`-32.2%`)** | **`29.1s` vs `42.6s` (`-31.7%`)** | **`2` vs `7` (`-71.4%`)** | `1 / 1` | — | `1.000` |

### 9B. Natural Ablation: Real Markdown vs Escaped JSON (`compact` + rules)
Fixing `WorkspaceStateRegistry.get_or_create` (`28e51a8`) switched `--workspace auto` from escaped JSON (`4a4f972`) to real Markdown under the identical compact profile and IDE rules, cutting live `guided` cumulative input by **`-37.0%`** on NestJS and **`-34.8%`** on SQLAlchemy. On 75K PostHog, warm `locate_bug` dropped from `3,681–4,952 ms` to **`647–1,010 ms`** (`4.6×–7.7×` faster), and intra-file callee SQL dropped from `265.6 ms` to **`0.12 ms`**.

### 9C. Post-`v2.1.0` Phase P.3 Offline Ablations (`V0`–`V7`, 7 Repos / 5 Languages) & Archived Paired Live Receipts

Latest `reports/phase_p3/offline_ablation_results.json` (`e3cd000`, `torch_loaded = False`, balanced profile, `compact_gnn` default):
- **`V0` (P.2 baseline) → `V7` (combined P.3):** File R@1 `0.818 → 0.909`, R@3/R@5 `0.909 → 1.000`, Symbol Acc `1.000`, Causal Completeness `0.811 → 0.844`, 1st-Response Sufficient `0.0% → 63.6%` (`7/11`), Mean Follow-Up Ops `2.636 → 0.727` (`-72.4%`), False Dedup `90.9% → 0.0%`, Non-Prod Inline Displacement `8.7% → 0.0%`, Mean Evidence Bytes `4,103 → 4,630 B`, Cold/Warm `404 / 375 ms`, Peak RSS `489.3 MiB`.
- **Ranker isolation (`V7`):** `auto` (`compact_gnn`, 11/11) `0.8439` causal / `0.727` follow-ups vs `light` (`light_c1`, 11/11) `0.8280` causal / `0.818` follow-ups (`+1.59 pp` causal, `-11.1%` follow-ups).
- **Budget sensitivity (`V7`):** `minimal` (`2,204 B`, `0.5614` causal, `9.1%` suff), `balanced` (`4,638 B`, `0.8439` causal, `63.6%` suff), `deep` (`8,378 B`, `0.8659` causal, `63.6%` suff).
- **Adversarial edge probes:** `generated_heavy_prod_rank1 = True`, `stale_edit_invalidates_dedup = True`.

Archived paired live OpenCode receipts under `results/` (`openai/gpt-6-luna (medium)`, all runs `outcome = "succeeded"`):

| Repository (Suite) | Runs | Total Tokens (Nat → OG) | Fresh Input (Nat → OG) | Mean Requests (Nat → OG) | Mean Duration (Nat → OG) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `drizzle-orm` | `4v4` | `238,875.0 → 142,953.5` (**`-40.16%`**) | `27,641.8 → 14,598.0` (**`-47.19%`**) | `14.0 → 12.0` (`-14.29%`) | `252.2 s → 118.4 s` (**`-53.04%`**) |
| `usememos/memos` *(Phase P.2 baseline)* | `5v5` | `211,399.2 → 226,670.0` (`+7.22%`) | `34,365.6 → 20,162.8` (**`-41.33%`**) | `8.4 → 13.6` (`+61.90%`) | `81.8 s → 187.6 s` (`+129.29%`) |
| `mealie` issue #2808 *(Phase P.3, `results/mealine/`)* | `5v5` | `208,218.4 → 192,289.0` (**`-7.65%`**) | `25,076.6 → 21,454.0` (`-14.45%`) | `12.0 → 12.8` (`+6.67%`) | `68.3 s → 101.8 s` (`+49.03%`) |

*(See also Phase P.2 unseen `fastapi/typer` on `opencode/deepseek-v4.1-flash-free`: `-11.20%` total across 3 tasks; `-12.60%` total / `-36.43%` fresh / `-37.29%` wall-clock on solved `TY2+TY3` in [`../reports/phase_p2/acceptance_report.md`](../reports/phase_p2/acceptance_report.md).)*

---

## 10. Explicit Limitations

1. **Single training seed (`seed=42`):** Frozen Gate G3 (`≥ 3` seeds) requires running `scripts/run_phase06_r0_r1.py --all --device cuda`. Inference-time `homogenized_infer` / `edge_shuffled_infer` are not retrained controls.
2. **Sample size on final `bed55b4` unseen checks:** `n=1` repeat per task (2 tasks per repo) on SQLAlchemy and NestJS; single-task variance still occurs (e.g., `sqlalchemy_task2` `unguided` took `9` steps).
3. **Lazy-schema CLI tax:** `agy` CLI reads `locate_bug.json` on Turn 1 (`sch=1`). Eager MCP clients (OpenCode, Claude Code, Cursor, VS Code) inject the `1,636 B` compact schema directly at Turn 0 with zero extra turn.
4. **Anchor-protection asymmetry in frozen Phase 3:** Native LightGBM bundles use `protect_direct_anchors=False`; neural bundles use `True`.
5. **Dataset provenance & private files:** `OntoGraph-20K v1.1` carries `license_commit_verified=False` on historical upstream rows; `Corpus/` and `data/` remain private. Minimal NPZ `compact_typed_s42_full_v1` weights are bundled in `ontograph-mcp>=2.1.0` under owner authorization with `MODEL_CARD.md`, `LICENSE_MODEL`, and `NOTICE` (`docs/release/licensing_review.md`).
6. **Platform & transport scope:** Native `ubuntu-latest`, `windows-latest`, and `macos-latest` CI smoke and isolated wheel/sdist E2E passed in `publish.yml` (`52012766191`); WSL2 is still recommended on Windows for full POSIX symlink/TOCTOU parity, and interactive Windows/macOS desktop IDE sessions and remote OAuth IdP remain untested.
7. **Live Phase P.3 target gap (`PARTIAL`):** While `drizzle-orm` hit `-40.16%` total / `-47.19%` fresh / `-53.04%` wall time, `mealie` issue #2808 saved `-7.65%` total / `-14.45%` fresh at `+49.03%` mean duration, and `memos` Phase P.2 regressed `+7.22%` total due to cross-session dedup poisoning (fixed in P.3 offline, live re-run pending).
8. **Static analysis:** Static call/import resolution never proves zero dynamic/runtime callers or exhaustive cross-language RPC links.

---

## 11. Operations & Verification Commands

```bash
# Quality checks (zero-PyTorch base venv)
.venv/bin/ruff check src/ tests/ eval/ benchmarks/ scripts/run_agy_ab_eval.py
.venv/bin/mypy src/
.venv/bin/pytest -q -rs

# Automated blind headless agy A/B evaluation
.venv/bin/python scripts/run_agy_ab_eval.py --repo /path/to/repo --tasks benchmarks/unseen_nestjs_tasks.json --repeats 2

# Frozen held-out test re-evaluation (optional ML venv; read-only)
.venv-ml/bin/python scripts/evaluate_phase03_test.py

# Phase 6 R0 multi-seed & retrained controls (requires GPU)
python scripts/run_phase06_r0_r1.py --all --device cuda

# Website build & typecheck
cd website && npm run typecheck && npm run build
```

---

## 12. Repository Layout

```text
OntoGraph/
├── LICENSE                          # MIT License (source code only)
├── README.md                        # Concise overview, quickstart & verified highlights
├── pyproject.toml                   # 2.1.0 (PyPI ontograph-mcp), PEP 639 MIT, [grammars]/[mcp]/[watch]/[semantic]/[dev]
├── uv.lock                          # Locked dependencies
├── requirements-ml-cpu.txt          # Optional isolated CPU ML tier
├── .github/workflows/               # CI (ruff, mypy, pytest, website) & publish.yml PyPI matrix
├── src/ontograph/
│   ├── api.py, cli.py, config.py, errors.py, snapshots.py, workspace.py
│   ├── runtime_manager.py, setup_ux.py, tray.py, ui_server.py
│   ├── context_packing/             # budget, contracts, delivery, excerpts, expansion,
│   │                                # graph_evidence, markdown_renderer, p3_policy, packers, planner, selection
│   ├── data/models/                 # Bundled minimal NPZ compact_typed_s42_full_v1
│   ├── extractors/                  # Tree-sitter (JS/JSX/TS/TSX/Python), web, universal_tags
│   ├── graph/                       # 6/9/18 ontology, OGCSR v1 compiler, reader, traversal, validation
│   ├── index/                       # delta (importer refresh), git_cochange, hashing, incremental, inventory,
│   │                                # languages, lifecycle, pipeline (parallel), watcher (inotify)
│   ├── inference/                   # numpy_gnn (default), gnn_ranker, lightgbm_ranker, artifacts, engine
│   ├── inputs/                      # streaming diagnostic processor & ProductionRedactor
│   ├── intelligence/                # 9-intent router, adapters, architecture, context, session_ledger,
│   │                                # symbols, service, terminal, verification
│   ├── mcp/                         # mcp==2.4.0 server (compact/full), handlers, schemas, auth,
│   │                                # client_configs (13 clients + --install-rules), jsonc, workspace_resolver
│   ├── resolve/                     # calls, data, imports, literals, receivers, routes, scip, symbols
│   ├── retrieval/                   # baseline, diagnostics, discovery, features (v1), lexical,
│   │                                # policy, query_compaction, semantic, service, source_classifier
│   ├── storage/                     # SQLite WAL/FTS5, migrations, quotas, schema, source_store (CAS)
│   └── training/                    # dataset, batching, losses, LightGBM & sparse Rel-GATv2
├── benchmarks/                      # generate_repository, level_a, posthog & unseen task manifests
├── eval/, configs/, notebooks/      # Eval harnesses, Phase 3 YAML configs, Colab notebooks
├── results/                         # Archived paired live OpenCode receipts (drizzle-orm, memos, mealie)
├── scripts/                         # Installers, Phase 1–9 ops, eval_ontograph.py, run_agy_ab_eval.py
├── docs/                            # TECHNICAL_OVERVIEW (this file), ADRs, contracts, MCP, security, design
├── reports/                         # phase01–phase09, phase_p, phase_p2, phase_p3 verified receipts
├── tests/                           # Unit, property, security, parity & Phase 2–9 test suites
├── website/                         # Static Astro marketing/docs site (data-driven from metrics/manifest)
├── Corpus/, data/, artifacts/       # Private corpora, graph releases & local model bundles (gitignored)
```
