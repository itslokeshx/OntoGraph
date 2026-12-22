# OntoGraph

**A local-first, read-only code-intelligence engine (MCP server) that helps AI coding agents locate bugs faster across full-stack codebases.**

When you give an AI coding agent a bug report or a noisy error log, it normally wastes time and tokens grepping blindly across your repository—and still misses indirect links (for example, a React button calling an API route handled in Express or FastAPI that queries a database model). OntoGraph indexes your repository once on your own laptop, extracts its code structure into a searchable database and dependency graph, and returns a compact set of exact, cited source-code spans. Your coding agent still owns editing files, running tests, and verifying fixes.

> **Current Status (2026-12-22):**
> - **Completed:** Phase 1 (code indexer & graph store), Phase 2 (bug-report/log retrieval & frozen 40-feature extractor), and Phase 3C (generated & audited **`15,178 / 15,232` (`99.65%`)** training/validation graph examples; verdict **`PASS_WITH_WARNINGS`**).
> - **Checks:** `130 / 130` tests passing, `mypy` `0` errors, Ruff clean.
> - **Not done yet:** **No machine-learning model (LightGBM or GNN) has been trained yet**, the MCP server (Phase 4) is not built yet, and no dataset has been uploaded publicly. **`1,892` held-out test cases** remain strictly isolated for final evaluation.
> - Jump to: [How the 3 Ranking Modes Work](#how-the-3-ranking-modes-work-c1-c4-c3) · [Current Progress & Results](#current-progress--measured-phase-3c-results) · [Plain-English Glossary](#plain-english-glossary)

- **Full binding specification:** [`docs/blueprints/v1-final-architecture.pdf`](docs/blueprints/v1-final-architecture.pdf) *(27 pages — overrides older drafts)*
- **Sprint checklist:** [`docs/plan/implementation-plan.html`](docs/plan/implementation-plan.html) *(interactive 21-day, 5-phase tracker)*
- **Documentation index:** [`docs/README.md`](docs/README.md) *(includes [`ontograph-research.pdf`](docs/research/ontograph-research.pdf) and earlier blueprints)*
- **Archived prototype:** earlier Phase 1–2 experiments live in git history under `archive/v1/` (before `c604527`).

---

## How the 3 Ranking Modes Work (`C1`, `C4`, `C3`)

In the architecture docs and reports, you will see three mode labels—**`C1`**, **`C4`**, and **`C3`**. They come from the original architecture study ([`v1-final-architecture.pdf`](docs/blueprints/v1-final-architecture.pdf)) and are listed in the order we build and promote them, **not** numerically:

| Label | Plain-English Name | How It Ranks Candidate Files | Needs ML Training? | When It Is Used |
| --- | --- | --- | --- | --- |
| **`C1`** | **Rule-based floor** *(built)* | Exact file/symbol/route/stack-trace matches + weighted keyword search (BM25) + optional 1–2 hop code-graph expansion | **No** — runs offline immediately | Always available as the safe baseline and fallback |
| **`C4`** | **Tabular ML baseline** *(next)* | Takes the exact same candidate files and 40 numeric features per file, and scores them with **LightGBM** (`LambdaMART`, a tree-based learning-to-rank model) | **Yes** — trained offline, exported without pickle | Strong learned fallback; ships if the GNN does not clearly beat it |
| **`C3`** | **Graph Neural Network** *(research mode)* | Takes the exact same candidate files **plus** the typed dependency edges between them, and runs a small 2-layer **relational graph attention network (`Rel-GATv2-Res`)** | **Yes** — trained offline in PyTorch, exported to pure NumPy/SciPy `.npz` | Promoted to default **only** if benchmarks prove it beats `C4`, a parameter-matched plain neural network (MLP), and an edge-shuffled control |

**Why build all three on top of the exact same pipeline?**
1. Switching modes never requires re-indexing your repository—all three share **one index, one candidate pool, one 40-feature schema, and one output format**.
2. Comparing `C1` vs `C4` vs `C3` on the exact same candidate files ensures fair, honest evaluation: if graph message passing (`C3`) does not genuinely beat flat tabular ML (`C4`), we ship `C4` or `C1` instead of keeping unnecessary complexity.
3. Exact evidence (like a file path named directly in a stack trace) is **protected** so a learned ranker can reorder weaker candidates without silently dropping obvious direct hits.

---

## Quick Start (Fresh Clone)

Install Git and [`uv`](https://docs.astral.sh/uv/). Verified on Linux with Python 3.12. On Windows, run inside WSL because OntoGraph uses the Unix-only `fcntl` module for file locking.

```bash
git clone https://github.com/itslokeshx/OntoGraph.git OntoGraph
cd OntoGraph
uv sync --locked --python 3.12 --extra dev
uv run --locked --extra dev ontograph doctor --json
uv run --locked --extra dev pytest -q
```

- `uv sync` creates a local `.venv` from the locked dependency graph (`uv.lock`).
- `ontograph doctor --json` checks SQLite FTS5 full-text search and Tree-sitter parser availability.
- No `.env` file, API key, GPU, or internet connection is required after cloning.

### Optional: Back up local branches and tags

```bash
git bundle create ../OntoGraph.bundle --all
git bundle verify ../OntoGraph.bundle
```

To restore offline from a bundle:

```bash
git clone /path/to/OntoGraph.bundle OntoGraph
```

---

## How OntoGraph Works (End-to-End Request Flow)

```text
Your Repository (watched or indexed on demand)       AI Coding Agent (in your IDE)
  Find files → Parse AST → Resolve code links           Bug report, hints, or log file path
  Publish immutable, crash-safe snapshot                Owns editing, tests & fix verification
                    │                                                   │
                    ▼                                                   ▼
  Local Snapshot Store (outside your repo)           Request & Log Distiller (MCP stdio in Phase 4)
    • SQLite database (WAL + FTS5 text search)         • Stream-reads huge logs safely
    • Compressed source-file snapshots (SHA-256)       • Extracts stack frames, errors, routes & symbols
    • Binary code graph (OGCSR v1 CSR/CSC arrays)      • Redacts secrets before returning anything
                    │                                                   │
                    └────────────────────────┬──────────────────────────┘
                                             ▼
                  Step 1: Repository-Wide Candidate Retrieval (Lanes A–D)
                    • Lane A (direct): exact paths, stack frames, symbols, routes (protected)
                    • Lane B (flat):   weighted BM25 keyword search across the whole repo
                    • Lane C (graph):  1–2 hop traversal along trusted dependency edges
                    • Lane D (recover): broadened search if initial hits look weak
                                             │
                                             ▼
                  Step 2: Candidate Scoring & Reranking (shared 40 features)
                    • C1 (rule-based) always ready
                    • C4 (LightGBM) or C3 (Rel-GATv2-Res) reranks the ≤512-node subgraph
                    • Files outside the 512-node cap keep their normalized base score
                                             │
                                             ▼
                  Step 3: Compact Response (default 1,600 tokens, snapshot-pinned)
                    • Ranked file paths + verbatim line-numbered code slices
                    • Clear reasons, uncertainty flags, and cursor to expand further
```

---

## Design Principles & Key Decisions

Every engineering rule in OntoGraph is recorded as a binding **Architecture Decision Record (ADR, A1–A9)** in `docs/adr/`:

| Area | Decision | Plain-English Reason |
| --- | --- | --- |
| **Offline-first (A1)** | No mandatory cloud LLM, API key, or transformer download | First useful search works immediately after indexing on a normal laptop CPU |
| **Full-text search (A2)** | SQLite WAL + external-content FTS5 | Fast, transactional keyword search with safe updates and deletes |
| **Crash-safe snapshots (A3)** | Immutable `graph_gen_N/` directories + SHA-256 content-addressed source cache | Readers never see half-written indexes or stale line numbers after a crash |
| **One graph schema (A4)** | 6 node kinds, 9 forward relation families (`0–8`), reverse edges = `family + 9` | One consistent schema for indexing, traversal, training, and inference |
| **Safe reranking (A5)** | Protect direct anchors and flat candidates; bound learned reranking | ML can surface indirect bugs without hiding obvious stack-trace hits |
| **Zero-pickle ML runtime (A6)** | Train offline in PyTorch/LightGBM; run pure NumPy/SciPy `.npz` (`allow_pickle=False`) | Tiny, fast, safe runtime with zero heavy ML dependencies required |
| **Security & privacy (A7)** | Single-root workspace jail, never execute repo code, redact secrets | Safe to point at untrusted repositories and noisy production logs |
| **Data hygiene (A8)** | Audit licenses & repo/fork overlap before training; isolate held-out test split | Prevents memorization and dishonest benchmark numbers |
| **Evidence-based promotion (A9)** | Ship `C3` (GNN) only if paired benchmarks beat `C4`, MLP, and edge-shuffled controls | No "AI for the sake of AI"—every layer must earn its place |

### Supported Languages (v1)
- **Primary (`P0`):** JavaScript, JSX, TypeScript, TSX, and Python (including React, Express, Next.js API routes, and FastAPI patterns) parsed via official Tree-sitter grammars.
- **Basic / lexical:** SQL and config files get lexical search plus basic structural facts; other languages get best-effort lexical/symbol search. Deep structural extractors for Go/Java/Rust/C++ are deferred past v1 gates.

### Optional Semantic Embeddings (All Disabled in v1)
- **Tier 0 *(active, required)*:** None — exact lookup + BM25 keyword search + structural graph work completely offline without embeddings.
- **Tier 1 *(optional future)*:** Lightweight background static code cards (`blink-code-16M-int8`, 256-dim).
- **Tier 2 *(optional future)*:** CPU ONNX reranker (`bge-small-en-v1.5`) on the top 32–64 cards with a hard timeout.

---

## Architecture Details by Phase

### Phase 1 — Code Indexer, Storage & Graph Store *(Complete)*

OntoGraph converts a repository into **6 persistent node kinds**:
- `PACKAGE` (project/package root), `FILE`, `SYMBOL` (class, function, hook, component, test), `ROUTE` (normalized HTTP/API endpoint), `DATA_ENTITY` (database table, ORM model, column, config key, DOM/CSS identity — never secret values), and `UNRESOLVED` (ambiguous references kept honestly without guessing false edges).

And **9 forward relation families (`0–8`)**. Every forward edge also gets a reverse edge with ID `family + 9`, giving **18 directional edge types (`0–17`)** so graph traversal and GNN message passing know which direction a dependency flows:

| Forward ID | Reverse ID | Relation Family | What It Connects |
| ---: | ---: | --- | --- |
| `0` | `9` | `CONTAINS` | `PACKAGE → FILE → SYMBOL` |
| `1` | `10` | `IMPORTS` | `FILE/SYMBOL → FILE/SYMBOL` |
| `2` | `11` | `CALLS` | `SYMBOL → SYMBOL` |
| `3` | `12` | `INHERITS` | `SYMBOL → SYMBOL` |
| `4` | `13` | `UI_LINK` | Component → handler, hook, or child component |
| `5` | `14` | `HTTP_LINK` | Frontend caller → `ROUTE` → backend handler |
| `6` | `15` | `ACCESSES_DATA` | `SYMBOL → DATA_ENTITY` (table, model, config) |
| `7` | `16` | `TESTS` | Test file/symbol → source file/symbol |
| `8` | `17` | `CO_CHANGE` | Historical file co-change *(optional; disabled in v1)* |

- **Storage format:** SQLite database (single writer, Write-Ahead Logging) with weighted FTS5 search (`path` weight 3, `identifiers` 2.5, `literals` 2, `body` 1), SHA-256 compressed source snapshots (so returned code lines always match the exact bytes indexed), and an immutable binary graph folder (`graph_gen_N/` in **OGCSR v1** CSR/CSC format with `manifest.json` checksums).
- **Resolution & incremental sync:** Resolves explicit bindings/types first, then file/package scope, and only unique safe plain calls—speculative guesses are excluded from trusted traversal. Re-indexing checks SHA-256 hashes so unchanged files are skipped (falls back to full rebuild when `> 30%` of files change).

---

### Phase 2 — Diagnostic Retrieval Engine *(Complete)*

- **Streaming log distiller:** Safely reads huge logs in `256 KiB` chunks (capped at `64 MiB` / `500K` lines) to pull out Python/JS/V8/browser stack traces, chained exceptions, failing test names, and HTTP routes while redacting secrets.
- **Query compaction:** For long bug reports (e.g., pasted logs), deterministically keeps the problem statement, error lines, stack frames, file paths, and key evidence from both the start and end without calling an LLM.
- **Four retrieval lanes:**
  1. **Lane A (`direct`):** Exact file paths, stack frames, symbol names, and API routes — protected so they cannot be pushed out by noisy text.
  2. **Lane B (`flat`):** Weighted BM25 keyword search across the entire workspace.
  3. **Lane C (`graph`):** 1–2 hop forward and reverse traversal across trusted edges (fanout `≤ 32`, dampened on giant "hub" files like `utils.ts` so they don't flood results).
  4. **Lane D (`recovery`):** Widens search depth when initial overlap is weak.
- **Hard caps for speed & determinism:** Subgraph sent to a learned ranker is bounded to **`≤ 512` nodes** and **`≤ 8,192` directed edges**. Default runtime latency target is `1,500 ms` total (`200 ms` log distill, `100 ms` exact/BM25, `500 ms` optional semantic, `200 ms` graph/features, `150 ms` rank/pack, `350 ms` reserve).

---

### Phase 3 — The 40 Features (`features-v1`), Dataset & Upcoming Models

Both **LightGBM (`C4`)** and **`Rel-GATv2-Res` (`C3`)** receive the exact same **40 `float32` numbers per candidate file** (schema `features-v1`, digest `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`). Seven slots are intentionally constant `0` in v1 because semantic embeddings and git co-change history are turned off.

| Slots | Group | Plain-English Meaning | Exact Slot Names |
| --- | --- | --- | --- |
| `0–7` | **Text / Keyword Match** | How strongly the bug report matches the file via BM25, its rank, gap from #1, where terms hit (path, identifiers, strings, body), and fraction of query terms matched | `bm25_raw_neg_norm`, `bm25_recip_rank`, `bm25_margin_top1`, `path_field_hit`, `ident_field_hit`, `literal_field_hit`, `body_field_hit`, `query_term_coverage` |
| `8–15` | **Exact & Error Signals** | Whether the file was named directly in the query, a stack frame, an explicit path, exact symbol/route, literal error string, or is ambiguous | `is_direct_anchor`, `is_stack_frame`, `is_explicit_path`, `is_exact_symbol`, `is_exact_route`, `is_literal_anchor`, `anchor_ambiguous`, `log_frame_count_norm` |
| `16–21` | **Semantic *(off in v1)*** | Reserved for optional Tier-1/Tier-2 embedding similarity scores and availability flags (all `0` in v1) | `sem_t1_score`, `sem_t1_recip_rank`, `sem_t1_available`, `sem_t2_score`, `sem_t2_recip_rank`, `sem_t2_available` |
| `22–31` | **Code Graph Structure** | Whether the file is in the 512-node subgraph, was discovered via graph traversal, distance from anchors, hub-dampened score, in/out/total degree, and which edge families touch it | `in_projected_graph`, `graph_discovered`, `graph_hop_inv`, `graph_dampened_score`, `graph_out_deg_log`, `graph_in_deg_log`, `graph_total_deg_log`, `rel_calls_touch`, `rel_http_ui_touch`, `rel_import_data_touch` |
| `32–37` | **File Properties** | File size, whether parsing succeeded cleanly or partially, and flags for test, doc, or vendor/example files | `log_file_size_norm`, `is_parsed_ok`, `is_partial_parse`, `is_test_file`, `is_doc_file`, `is_vendor_example` |
| `38–39` | **Meta / History** | Fraction of retrieval channels that agreed on the file, plus pre-fix git co-change score *(disabled in v1 = `0`)* | `channel_count_norm`, `cochange_prebase_score` |

*(Exact math transforms, null handling, value ranges, and `.npz` array layouts are documented in [`reports/phase03/phase03c_schema.md`](reports/phase03/phase03c_schema.md).)*

- **Upcoming `Rel-GATv2-Res` (`C3`) architecture** uses 2 layers, a hidden size of `96`, and `4` attention heads of dimension `24` each. Attention uses `18` directional edge types and a log-confidence prior. Gated residual updates refine the base scores `base_i`. The targets are `< 2 MB` for exported weights and `p95 < 50 ms` for CPU inference at `512` nodes.

  ```math
  H_0 = \mathrm{LayerNorm}(\mathrm{GELU}(XW_{\mathrm{in}} + b_{\mathrm{in}}))
  ```

  ```math
  z_{ij}^{(h)} = Q_{i,h} + K_{j,h} + R_{r,h}, \quad
  a_{ij}^{(h)} = a_h^\top \mathrm{LeakyReLU}(z_{ij}^{(h)}) + \log(\mathrm{conf}_{ij} + \varepsilon)
  ```

  ```math
  H \leftarrow \mathrm{LayerNorm}\!\left(H + \sigma(G([H, M])) \odot \mathrm{GELU}(M)\right), \quad
  s_i = \mathrm{base}_i + \eta \cdot \mathrm{gate}_i \cdot \tanh(\delta_i)
  ```

- **Planned training and fairness controls** use at least `3` random seeds for offline training with multi-positive listwise cross-entropy, a hard-negative margin (`0.2`), and no-gold abstention (`0.1`). To test whether real code relationships improve ranking, compare **`C1`**, **`C4` (LightGBM)**, a **parameter-matched MLP** (no edges), **real-edge `C3`**, and **edge-shuffled `C3`** (same degrees and edge types, randomized wiring).
- **Safe deployment:** Export to plain NumPy `.npz` (`allow_pickle=False`) and require numerical parity within `1e-5` against PyTorch/LightGBM across `≥ 100` cases before shipping.
- **Leakage prevention:** Every graph is built strictly from the repository state **before** the bug fix (`base_commit`). Fix patches, PR descriptions, added tests, and gold file labels are attached **only after** retrieval and feature extraction finish—never fed into model inputs. Train, validation, and held-out test splits share **zero** repository owners or fork families.

---

### Phase 4 — Planned MCP Server & Security *(Not Started)*

Once a ranker passes Gate G3, OntoGraph will expose **5 read-only tools** over standard MCP stdio (`stdout` reserved strictly for JSON-RPC; logs on `stderr`; one locked workspace root per process):

| Planned Tool | What the Coding Agent Asks | What It Gets Back |
| --- | --- | --- |
| `locate_bug` | "Where is this bug?" (query + optional log/hints/file path, default `1,600`-token budget) | Ranked files with line-numbered verbatim code spans, reasons, `snapshot_id`, confidence, and degraded/truncated flags |
| `expand_context` | "Show more of this file, symbol, or widen the search" | Additional exact spans or broadened candidate rankings tied to the same `snapshot_id` |
| `find_symbol` | "Where is symbol `X` defined?" | Exact definitions and locations (explicitly flagging ambiguity if multiple match) |
| `trace_dependencies` | "What calls/imports/serves `X`?" (up to 2 hops) | Typed dependency paths with confidence and provenance |
| `get_index_status` | "Is the index ready and healthy?" | Indexed/failed/excluded counts, generation ID, schema/model versions, and any warnings |

Security guardrails: file-descriptor workspace jail (blocks `..` traversal and symlink escapes), zero execution of indexed code, skips credential files, redacts secret patterns, wraps retrieved code/logs as untrusted data, and verifies artifact hashes.

---

## Current Progress & Measured Phase 3C Results

| Phase | Status | What Was Delivered | Evidence |
| --- | --- | --- | --- |
| **Phase 1** — Indexer & Graph Store (`v1.1.1`) | **Complete** | Inventory, SQLite/FTS5, JS/TS/TSX/Python Tree-sitter extractors, typed resolver, OGCSR v1 binary graph, crash-safe atomic snapshots | [`docs/phase01.md`](docs/phase01.md), [`reports/phase01/`](reports/phase01/) |
| **Phase 2** — Diagnostic Retrieval | **Complete** | Streaming log distiller, deterministic query compaction, Lanes A–D retrieval, frozen 40-feature `features-v1` schema | [`reports/phase02/`](reports/phase02/) |
| **Phase 3B** — Preflight & 99-Case Pilot | **Complete** | Dataset integrity check, rank-preserving dedup & anchor-protection fixes, 99/99 valid pilot graphs | [`preflight.md`](reports/phase03/preflight.md), [`final_pilot_validation.md`](reports/phase03/final_pilot_validation.md) |
| **Phase 3C** — Full Train/Val Graph Dataset | **`PASS_WITH_WARNINGS`** | **`15,178 / 15,232` (`99.65%`)** validated, checksummed, release-packaged graphs on disk (`194 MB` compressed) | [`phase03c_final_acceptance.md`](reports/phase03/phase03c_final_acceptance.md), [`phase03c_quality_metrics.json`](reports/phase03/phase03c_quality_metrics.json) |
| **Phase 3D** — Train `C4` (LightGBM) & `C3` (GNN) | **Pending** | Next step: train, run MLP/edge-shuffle ablations, export `.npz` parity, pass Gate G3 | — |
| **Phase 4 / 5** — MCP Server & End-to-End Agent Eval | **Pending** | 5 read-only MCP tools, IDE smoke tests (G4), paired agent benchmark (G5) | — |

### What Is Inside the Packaged Phase 3C Dataset

- **Source & splits:** Frozen `OntoGraph-20K v1.1` dataset → **`13,227 / 13,277`** train graphs + **`1,951 / 1,955`** validation graphs = **`15,178 / 15,232` (`99.65%`)** valid graphs (`54` unresolved/excluded). **`1,892` held-out test cases** were never touched or generated into this package.
- **Why `PASS_WITH_WARNINGS` (not unconditional `PASS`)?** Zero integrity errors, zero leakage, and `100%` checksum verification — the warnings are strictly honest documentation of: (1) `54` unresolved/excluded cases, (2) `12,685` upstream cases without commit-level license re-verification (`license_commit_verified=False`), and (3) local `/home/loki/...` build paths retained in inner shard `metadata.json` files.
- **Release folder:** `data/phase03/release_OntoGraph_20K_graphs_v1/` *(gitignored, `194 MB` on disk / `198.83 MB` decimal across `607` compressed `.tar.gz` shards, `1,222 / 1,222` `SHA256SUMS` entries verified; raw `data/phase03/full_generation/` left untouched).*
- **Audit checks passed:** `0` corrupted shards, `0` duplicate IDs, `0` train/validation overlap (by ID, repo owner, or fork family), single `schema_digest` across all `15,178` graphs, `0` `NaN`/`Inf` values, `0` secret tokens found, and all `99` reused pilot graphs audited with verified numerical parity ([`phase03c_pilot_provenance.json`](reports/phase03/phase03c_pilot_provenance.json)).
- **The `54` excluded cases (honestly kept in metric denominators as misses):**
  - `24` — `open-mercato/open-mercato` (`31,243`-file monorepo exceeding single-laptop RAM/watchdog limits)
  - `22` — upstream GitHub repos now returning `HTTP 404` (`10` deleted/private repos)
  - `5` — Phase 1 security filter rejecting backslashes in fixture paths
  - `2` — `copilotkit` cases with `> 512` exact protected anchor files
  - `1` — Phase 1 FTS5 surrogate-Unicode case (`direct-phonology__dphon-366`)
  - Full list & root causes: [`phase03c_failure_report.md`](reports/phase03/phase03c_failure_report.md).
- **Scale & label balance:** `1,504,762` candidate file rows (`33,110` buggy/positive, `1,471,652` non-buggy/negative; positive-to-negative ratio `0.0225`; `319` cases have zero retrieved positives). Median graph size is `258` nodes (`max 512`) and `792` directed edges (`max 5,166`), with exact forward/reverse edge symmetry.

### Retrieval Baseline Before Any ML Training (`n = 15,232`, `54` Failures Counted as Misses)

> **How to read this table:** Because **no ML ranker has been trained yet**, both rows below use the initial unlearned ranking order—that is why `Hit@1`, `MRR`, and `nDCG@10` look nearly identical right now. What Graph-Assisted retrieval **already** proves is **higher candidate recall**: it pulls more of the real buggy files into the candidate pool (**All-Gold recall jumps `+2.98` percentage points, `85.83% → 88.81%`**; on validation **`88.95% → 91.97%`**), giving the upcoming `C4` (LightGBM) and `C3` (GNN) models more real positives to rank up to #1.

| Arm / Scope | Any-Gold Recall | All-Gold Recall | In 512-Node Graph | Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Weighted BM25 (all `15,232`) | `97.04%` | `85.83%` | — | `40.98%` | `71.95%` | `81.57%` | `0.5473` | `0.5192` |
| Graph-Assisted (all `15,232`) | **`97.55%`** | **`88.81%`** | **`97.55%`** | `40.93%` | `71.90%` | `81.56%` | `0.5469` | `0.5188` |
| Graph-Assisted (succeeded `15,178`) | `97.90%` | `89.12%` | `97.90%` | `41.07%` | `72.16%` | `81.85%` | `0.5489` | `0.5207` |
| Validation (`1,955`: Graph vs BM25) | `98.41%` vs `97.80%` | `91.97%` vs `88.95%` | `98.41%` | `43.99%` | `76.93%` vs `77.03%` | `85.88%` vs `85.78%` | `0.5834` vs `0.5833` | `0.5562` vs `0.5557` |

Only **`2` gold files** were lost when capping graphs to `512` nodes across all `15,178` cases (micro gold recall `91.73%` candidate pool → `91.72%` projected graph).

### Phase 3C Local Graph Generation Run (Dec 21–22, 2026)

Generated end-to-end on a single laptop (**Acer TravelMate P214-53**, local CPU, no GPU) in **~12h 56m** (average full-run throughput **~19.4 graphs/min**, peaking at **56 graphs/min** early on), accounting for all **15,232** eligible train/validation cases (**15,178 succeeded / 99.65%**, **54 documented exclusions**).

**Major milestones**

| Milestone | First Observed (IST) | Elapsed Since Daemon Launch |
| --- | --- | ---: |
| `10%` | Dec 21, 7:17 PM | `43m` |
| `25%` | Dec 21, 8:51 PM | `2h 17m` |
| `33%` | Dec 21, 9:55 PM | `3h 21m` |
| `50%` | Dec 22, 12:02 AM | `5h 28m` |
| `75%` | Dec 22, 2:37 AM | `8h 03m` |
| `99.65%` | Dec 22, 7:30 AM | `12h 56m` |

<details>
<summary><strong>Full timestamped run log (Dec 21–22, 2026)</strong></summary>

| Date & Time (IST) | Saved Graphs | Progress | Event |
| --- | ---: | ---: | --- |
| Dec 21 — Initial | `0` | `0.00%` | Generation preparation |
| Pilot stage | `99` | `0.65%` | Pilot validation completed |
| 6:34 PM | `149` | `0.98%` | Full local generation launched |
| 6:42 PM | `503` | `3.30%` | Generation progressing |
| 6:48 PM | `867` | `5.69%` | Throughput improving |
| 6:53 PM | `1,171` | `7.69%` | `56` graphs/min |
| 7:17 PM | `1,722` | `11.31%` | Initial slowdown |
| 7:20 PM | `1,884` | `12.37%` | Validation approaching completion |
| 7:54 PM | `2,938` | `19.29%` | Training split generation active |
| 8:35 PM | `3,431` | `22.52%` | Thermal throttling |
| 8:40 PM | `3,461` | `22.72%` | Stuck at two workers |
| 8:51 PM | `3,911` | `25.68%` | Adaptive recovery implemented |
| 9:22 PM | `4,782` | `31.39%` | Four workers active |
| 9:31 PM | `4,807` | `31.56%` | Heavy swap activity |
| 9:34 PM | `4,832` | `31.72%` | Throughput slowdown |
| 9:39 PM | `4,832` | `31.72%` | Stale progress telemetry |
| Recovery | `4,864` | `31.93%` | Memory-aware scheduling implemented |
| 9:49 PM | `4,956` | `32.54%` | Stable three-worker configuration |
| 9:55 PM | `5,179` | `34.00%` | Speed recovering |
| 9:58 PM | `5,246` | `34.44%` | `33.6` graphs/min |
| 10:01 PM | `5,351` | `35.13%` | `37.2` graphs/min |
| 10:03 PM | `5,414` | `35.54%` | Stable generation |
| 10:07 PM | `5,504` | `36.13%` | Temperature reduced to `66°C` |
| 10:10 PM | `5,569` | `36.56%` | Temperature reduced to `61°C` |
| 10:23 PM | `5,872` | `38.55%` | Continued generation |
| 10:30 PM | `5,891` | `38.68%` | Temporary I/O slowdown |
| 11:01 PM | `6,966` | `45.73%` | Recovered to `41.3` graphs/min |
| 11:22 PM | `7,405` | `48.61%` | Approaching halfway |
| Dec 22 — 12:02 AM | `8,234` | **`54.06%`** | Halfway milestone crossed |
| 12:28 AM | `8,499` | `55.80%` | Overnight generation |
| 2:37 AM | `12,132` | **`79.65%`** | Final 20% remaining |
| 7:30 AM | `15,178` | **`99.65%`** | Final repository scale limit |
| Final acceptance | `15,178` | **`100%` accounted for** | Integrity audit and packaging completed |

*Note: The 6:34 PM daemon launch time is approximate; other timestamped entries come from monitoring screenshots. The exact final audit completion timestamp was not recorded.*

</details>

**Problems overcome during the run**

| Problem | Solution Implemented |
| --- | --- |
| Colab CPU bottleneck (`2` cores) | Migrated generation to local laptop CPU |
| Slow repeat Git downloads | Pinned local commit refs for delta `depth=1` exact-commit fetches |
| Orphaned Git subprocesses | Process-group (`killpg`) watchdog cleanup |
| Stale `.git/*.lock` files | Automatic lock detection and cleanup |
| CPU reaching `95°C` | Adaptive thermal concurrency throttling |
| Workers permanently stuck at `2` | Cooldown reset & sustained-cool recovery logic |
| Multiple large monorepos running at once | Memory-aware repository scheduling (max `1` heavy repo concurrently) |
| Stale progress reporting | Live `15`-second telemetry updates |
| Network interruptions | Shared `NetworkController` with exponential backoff & recovery |
| Risk of losing hours of work | Atomic `20`-case / `60s` fsynced checkpoints and resume support |
| Final monorepo exceeding laptop capacity | Documented exclusion (`open-mercato`) without weakening integrity checks |

**End-to-end dataset & ML pipeline checklist**

- [x] Corpus collection & dataset construction (`OntoGraph-20K v1.1`)
- [x] Leakage prevention & benchmark isolation
- [x] Graph generation pipeline & 99-case pilot validation
- [x] Full-scale local graph generation (`15,178 / 15,232`, `99.65%`)
- [x] Failure investigation (`54` documented exclusions)
- [x] Dataset integrity verification (`0` critical errors, `1,222 / 1,222` checksums, `130 / 130` tests)
- [x] Final release packaging (`198.83 MB` compressed across `607` shards)
- [ ] Google Drive upload *(for cloud training)*
- [ ] LightGBM (`C4`) training
- [ ] `Rel-GATv2-Res` (`C3`) GNN training *(blueprint starting target `~0.1M` params; final count recorded at training time)*
- [ ] Independent model evaluation (held-out `1,892` test split)
- [ ] Production MCP integration

---

## Validation Gates (`G1`–`G5`) & Targets

A phase only counts as done after passing a human-reviewed gate with reproducible receipts:

| Gate | Stage | Pass Criteria | Status |
| --- | --- | --- | --- |
| **G1** | Indexer (Phase 1) | 100% file inventory reconciliation, SHA-256 byte recovery, incremental == fresh rebuild, crash safety, `≥ 95%` sampled edge precision, 100–50K timings | Complete ([`reports/phase01/`](reports/phase01/)) |
| **G2** | Retrieval (Phase 2) | 100% protected-anchor retention, `≥ 90%` any-gold coverage on repo-disjoint dev set, `50K`-line log distill `≤ 1.5 s`, zero secret leaks, frozen config | Complete ([`reports/phase02/`](reports/phase02/)) |
| **G3** | Ranking (Phase 3) | Zero leakage, `C4`/MLP/`C3`/edge-shuffle trained over `≥ 3` seeds, `.npz` parity `≤ 1e-5` across `≥ 100` cases; `C3` promoted **only** if paired CI beats `C4`, MLP, and shuffled-edge controls | Dataset ready (`PASS_WITH_WARNINGS`); training next |
| **G4** | MCP Server (Phase 4) | All 5 tools pass schema, stdio, cancel/timeout, budget, exact-span, and workspace-jail tests + live IDE smoke test | Pending |
| **G5** | Release (Phase 5) | Paired real-agent benchmark proving non-inferior fix rate (`LCB_0.95 > -3 pp`) and significant efficiency/token savings (`20–40%` token reduction aspiration) | Pending |

**Engineering performance targets (still to be re-measured end-to-end on Phase 4/5):** cold index `< 15 s` (`5K` files) / `< 120 s` (`50K` files); warm MCP `p95 < 1 s`; GNN CPU inference `p95 < 50 ms` at `512` nodes with `< 2 MB` weights; steady RSS `< 500 MB` at `50K` files.

---

## Commands You Can Run Today

### Implemented `ontograph` CLI (Phases 1–2)

```bash
uv run --locked --extra dev ontograph doctor --json            # check Python, SQLite FTS5 & parsers
uv run --locked --extra dev ontograph index <repo>             # build or incrementally update index
uv run --locked --extra dev ontograph stats <repo>             # show file, node, edge & failure counts
uv run --locked --extra dev ontograph search <repo> "<query>"  # weighted FTS5 keyword search
uv run --locked --extra dev ontograph symbol <repo> "<name>"   # look up a function/class/hook
uv run --locked --extra dev ontograph neighbors <repo> <node>  # inspect 1-hop graph links
uv run --locked --extra dev ontograph trace <repo> <node>      # bounded multi-hop graph traversal
uv run --locked --extra dev ontograph retrieve <repo> --query "<bug report>"  # Phase 2 retrieval
uv run --locked --extra dev ontograph audit <repo>             # verify DB, FTS5, graph & CAS integrity
```

*(Other available subcommands: `watch`, `verify-source`, `sample-edges`, `handcheck`, `storage`, `export`, `retrieve-page`, `retrieve-broaden`, `retrieve-eval`.)*

### Phase 3C Graph Generation & Packaging Scripts

```bash
python3 scripts/phase03_ctl.py status              # live progress, RAM/CPU/temp, ETA
python3 scripts/phase03_ctl.py pause               # graceful drain & lock-safe pause
python3 scripts/phase03_ctl.py resume              # resume pending cases from verified shards
python3 scripts/phase03_ctl.py recover-failures    # retry transient/stale-lock failures
uv run --offline --locked --extra dev --with pyarrow==26.0.1 python scripts/accept_and_package_phase03c.py
```

Key reliability features built into the Phase 3C runner: pinned local `refs/ontograph/c/<sha>` refs for delta `depth=1` Git fetches (**`38×` faster / `265×` smaller** repeat-commit fetches on large repos), stale `.git/*.lock` and `tmp_pack_*` cleanup, process-group watchdog kills, atomic `20`-case / `60s` fsynced checkpoints with crash recovery, automatic network-outage pause/backoff (`5–120s` + `Retry-After`), memory-aware repo scheduling (max `1` heavy monorepo at a time), thermal/swap adaptive concurrency, and `systemd-inhibit` sleep protection.

### Planned CLI / MCP Interface (Phase 4 — Not Built Yet)

```bash
ontograph locate <repo> --query "..." --mode light
ontograph serve --workspace <repo>
```

---

## Roadmap

### 21-Day Research Prototype Sprint (~126 h)

- [x] **Day 1:** Freeze ADRs, verify toolchain/licenses, pin fixtures, and record baseline measurements.
- [x] **Days 2–5:** Phase 1 — file inventory, SQLite/FTS5, JS/TS/TSX/Python extractors, typed resolver, UI/HTTP links, atomic snapshots, incremental/crash tests.
- [x] **Days 6–7:** **Gate G1** — real-repo precision sample, 100+/5K benchmarks, synthetic stress tests ([`reports/phase01/`](reports/phase01/)).
- [x] **Days 8–10:** Phase 2 — streaming log distiller, protected exact/BM25 lanes, graph traversal, deterministic query compaction, dev validation (**Gate G2**, [`reports/phase02/`](reports/phase02/)).
- [~] **Days 11–14:** Phase 3 — `15,178`-graph train/val dataset generated & accepted (**`PASS_WITH_WARNINGS`**); training `C4` (LightGBM), MLP, `C3` (`Rel-GATv2-Res`), edge-shuffle control, and `.npz` export parity (**Gate G3**) next.
- [ ] **Days 15–17:** Phase 4 — context packer, 5 read-only MCP tools, live IDE demo, security/timeout suite (**Gate G4**).
- [ ] **Days 18–20:** Phase 5 — full benchmark reruns, paired agent evaluation, regression & reproducibility checks.
- [ ] **Day 21:** Final demo, model card, report, pinned release candidate, explicit **Gate G5** verdict (`PASS | FAIL | EXPLORATORY`).

### 16-Week Production Hardening (Post-Prototype)

- **Weeks 1–3:** Research prototype sprint (above).
- **Weeks 4–6:** Fault injection for DB/graph/CAS, 20-commit incremental fuzzing, expanded resolver gold & 5K/50K tuning.
- **Weeks 7–8:** SBOM/license audit, lockfile, Windows/macOS/Linux installs, watcher/`mmap` stress, input fuzzing & egress guards.
- **Weeks 9–12:** Scale audited datasets (`15K+` graphs already generated), repo/fork-disjoint holdout, calibration & latency parity.
- **Weeks 13–16:** Real agent pilot, powered non-inferiority study, billing/cache receipts, host compatibility, reproducible release.

---

## Plain-English Glossary

| Term | Meaning |
| --- | --- |
| **MCP (`stdio`)** | *Model Context Protocol* over standard input/output — the plug-in protocol IDEs (like Antigravity, VS Code, or Claude Code) use to call local tools without running a web server |
| **AST / Tree-sitter** | Abstract Syntax Tree parser library that reads code structure (functions, imports, JSX handlers, routes) without executing the code |
| **BM25 / FTS5** | Classic keyword-search relevance scoring built into SQLite's `FTS5` full-text search module |
| **Direct Anchor / Protected Candidate** | A file matched by concrete evidence (e.g., an exact path in a stack trace) that the retrieval pipeline refuses to drop |
| **OGCSR v1 (CSR / CSC)** | *OntoGraph Compressed Sparse Row / Column* — compact binary array format for fast forward and reverse graph traversal without loading Python dicts |
| **SHA-256 CAS** | *Content-Addressed Storage* — stores compressed copies of source files keyed by their SHA-256 hash so returned line numbers always match the indexed file bytes |
| **Any-Gold / All-Gold Recall** | Fraction of bug reports where **at least one** (`Any-Gold`) or **every** (`All-Gold`) truly modified file appears in the candidate list |
| **Hit@K** | Fraction of bug reports where at least one truly modified file is ranked in the top `K` results (`Hit@1`, `Hit@5`, `Hit@10`) |
| **MRR / nDCG@10** | *Mean Reciprocal Rank* (`1 / rank` of the first right file) and *Normalized Discounted Cumulative Gain* (rewards putting **all** right files high in the top 10). Closer to `1.0` is better |
| **LambdaMART (LightGBM)** | A gradient-boosted decision-tree algorithm designed specifically to rank items in a list (`C4` baseline) |
| **`Rel-GATv2-Res`** | *Relational Graph Attention Network v2 with Residual gating* — a small GNN that lets files share signals along typed dependency edges (`C3` mode) |
| **Edge-shuffle control** | Sanity-check test that randomly rewires graph edges while keeping node degrees and edge types identical; if `C3` doesn't beat it, the real code links aren't actually helping |

---

## Repository Layout

```text
OntoGraph/
├── pyproject.toml                  # Package metadata; runtime + [dev] extras
├── uv.lock                         # Locked dependency versions
├── README.md
├── src/ontograph/
│   ├── py.typed                    # Type-checking marker (PEP 561)
│   ├── api.py, cli.py, config.py, errors.py, snapshots.py, workspace.py
│   ├── extractors/                 # Tree-sitter parsers (JS/JSX/TS/TSX/Python)
│   ├── graph/                      # 6-node / 18-edge ontology & OGCSR v1 binary graph
│   ├── index/                      # Inventory, incremental sync, delta, file watcher
│   ├── resolve/                    # Scope/binding/route/data edge resolution
│   ├── retrieval/                  # Lanes A–D, query compaction, features-v1, projection
│   └── storage/                    # SQLite WAL + FTS5, SHA-256 source cache
├── scripts/                        # Validation, Phase 3C batch/daemon/resilience/acceptance
├── notebooks/
│   └── 01_generate_graph_dataset.ipynb  # Colab fallback generator notebook
├── eval/                           # Evaluation helpers
├── benchmarks/                     # Benchmark harnesses
├── docs/
│   ├── README.md                   # Docs index
│   ├── phase01.md, architecture.md
│   ├── adr/, blueprints/, contracts/, plan/, research/, security/
├── reports/
│   ├── phase01/                    # Indexer, Gate G1 & v1.1.1 validation reports
│   ├── phase02/                    # Diagnostic retrieval v1.1 validation reports
│   └── phase03/                    # Preflight, pilot, schema, quality, failure & acceptance reports
├── tests/                          # 130 passing unit, integration & regression tests
├── Corpus/                         # Frozen raw & OntoGraph-20K-v1.1 dataset (gitignored)
└── data/                           # Generated graphs, shards & release package (gitignored)
```
