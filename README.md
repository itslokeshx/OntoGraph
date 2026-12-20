# OntoGraph

**Binding Specification: v1.0 Final Architecture & Implementation Plan** — a local-first, read-only, MCP code intelligence engine built around **C1 (deterministic floor) → C4 (LightGBM learned baseline) → C3 (gated residual relational GNN)**.

OntoGraph indexes a repository once, distills bug reports or large local logs, retrieves relevant code across the entire workspace, applies a compact CPU-only ranker only where it adds validated value, and returns compact, cited, snapshot-pinned source spans over MCP stdio. The IDE coding agent owns editing, running tests, and verifying fixes.

> **Status:** Implementation baseline (Revision 1.0). All thresholds, latency budgets, and accuracy targets below are **engineering targets**, not measured results. No trained model, benchmark win, or production claim is made until reproduced under Gates G1–G5.

- **Binding spec:** [`docs/blueprints/v1-final-architecture.pdf`](docs/blueprints/v1-final-architecture.pdf) *(27 pp. — supersedes prior contracts)*
- **Sprint checklist:** [`docs/plan/implementation-plan.html`](docs/plan/implementation-plan.html) *(interactive 21-day, 5-phase tracker)*
- **Documentation index:** [`docs/README.md`](docs/README.md) *(includes [`ontograph-research.pdf`](docs/research/ontograph-research.pdf) and earlier blueprints)*
- **Archived prototype:** prior Phase 1–2 code is preserved in git history under `archive/v1/` (before `c604527`).

---

## Set up OntoGraph from a fresh clone

Install Git and `uv`. This setup was verified on Linux with Python 3.12. On Windows, run the commands inside WSL because OntoGraph uses the Unix-only `fcntl` module.

GitHub opens `main` by default. Clone the Phase 2 branch to use the diagnostic retrieval implementation.

```bash
git clone --branch phase02/diagnostic-retrieval-v1 \
  https://github.com/itslokeshx/project-x-benchmarks.git OntoGraph
cd OntoGraph
uv sync --locked --python 3.12 --extra dev
uv run --locked --extra dev ontograph doctor --json
uv run --locked --extra dev pytest -q
```

`uv sync` creates a new `.venv` from the committed `uv.lock`. The doctor command checks SQLite FTS5 and parser availability. This setup requires no `.env` file or API key.

### Back up local branches and tags before reinstalling

From the existing repository, create and verify a Git bundle to preserve any local branches or tags, such as `v0.1.0-indexer`.

```bash
git bundle create ../OntoGraph.bundle --all
git bundle verify ../OntoGraph.bundle
```

Copy the bundle to a USB drive or private cloud storage before wiping the disk. Commit any local changes you want the bundle to preserve. For an offline copy of the code, clone directly from the saved bundle and then follow the setup commands above starting with `cd OntoGraph`.

```bash
git clone --branch phase02/diagnostic-retrieval-v1 /path/to/OntoGraph.bundle OntoGraph
```

---

## Executive Decisions

Three operating modes share **one corpus, one protected candidate union, one 40-feature extractor, and one MCP response schema** — switching modes never requires rebuilding unrelated indexes.

| Area | Binding v1 Choice |
| --- | --- |
| **Product modes** | **C1** = exact + BM25 + optional graph traversal (no ML required); **C4** = same pool with LightGBM LambdaMART (production fallback); **C3** = same pool with gated residual `Rel-GATv2-Res` (promoted only after gates). |
| **Host & runtime** | Python 3.11/3.12+ (`uv` lock after clean install), `sqlite3`, NumPy/SciPy, CPU laptop; no training deps in core; MCP stdio only (no localhost HTTP required); no mandatory LLM preprocessor. |
| **Storage** | SQLite WAL + external-content FTS5; immutable `graph_gen_N/` OGCSR v1 CSR/CSC binaries; content-addressed compressed source snapshots (SHA-256 CAS) and embedding cache. |
| **Languages** | **P0:** JS/JSX/TS/TSX and Python (Express, React, Next API routes, FastAPI) via official Tree-sitter grammar wheels. SQL/config lexical + basic structural facts. Other languages lexical/symbol best-effort; Go/Java/Rust/C++ enrichment deferred past v1 gates. |
| **Graph schema** | **6 persistent node kinds**, **9 forward relation families (`0–8`)**, **18 directional message types** (reverse = `family + 9`). Query evidence is query-local, not a durable graph node. |
| **Ranking policy** | Protect exact anchors and strong flat candidates; graph contributes discoveries, never automatic boosts. Compare rankers on identical pools; candidates outside the 512-node subgraph retain normalized base scores. |
| **ML** | Offline PyTorch/PyG training (`Rel-GATv2-Res`, ~0.1M param target, 2 layers, hidden 96, 4 heads); LightGBM LambdaMART baseline; parameter-matched MLP + degree/type-preserving edge-shuffle controls; pure NumPy/SciPy `.npz` (`allow_pickle=False`) runtime after parity checks. |
| **Embeddings** | **Tier 0** mandatory (none). **Tier 1** optional (`blink-code-16M-int8` 256-dim static cards, background cache-misses only). **Tier 2** optional (CPU ONNX `bge-small-en-v1.5`, top 32–64 cards, hard deadline). No required full-repo transformer encoding. |
| **Security** | Single-root workspace jail via file-handle checks; never execute indexed code; secrets redacted from responses; untrusted data delimiters; explicit opt-in for telemetry/config writes. |

### Binding ADRs (A1–A9)

- **A1:** No mandatory transformer or cloud service; first useful query works as soon as the lexical index is ready.
- **A2:** External-content FTS5 with transactional delete/update handling and reconciliation tests.
- **A3:** Immutable graph generation directories and source CAS pinning; never overwrite live `mmap` mappings.
- **A4:** One canonical graph schema with typed reverse IDs (`family + 9`).
- **A5:** Protect exact evidence and flat candidates; bounded graph reranking only.
- **A6:** Optional semantic channels and pure-array learned runtime enabled only after parity validation.
- **A7:** Source code, logs, and prompts treated as untrusted data; workspace scope enforced by file-descriptor checks.
- **A8:** Dataset license and leakage audit before training; no tuning on held-out sets.
- **A9:** Ranker promotion requires comparative quality and end-to-end verified-patch evidence.

---

## Architecture & Request Flow

```text
Repository / Watcher                      IDE Coding Agent
  Inventory • AST • Facts                   Bug report, hints, or local log path
  Atomic generation publish                 Owns edits, tests, and fix verification
            │                                            │
            ▼                                            ▼
Persistent Snapshot (outside repo)        MCP stdio & Diagnostic Compiler
  SQLite WAL + FTS5 + exact lookups         Validated request; bounded streaming distill
  SHA-256 source CAS + OGCSR v1 CSR/CSC     Stack frames, exceptions, routes, symbols
            │                                            │
            └─────────────────────┬──────────────────────┘
                                  ▼
             Repository-Wide Retrieval (Lanes A–D)
               Protected exact anchors + global BM25 (all eligible files)
               Optional Tier-1/2 semantics + bounded 1–2 hop trusted traversal
                                  │
                                  ▼
        C1 (deterministic) ── C4 (LightGBM LTR) ── C3 (Rel-GATv2-Res, gated)
        Shared 40-feature schema • ≤512-node subgraph • outside pool keeps base score
                                  │
                                  ▼
        Progressive Context Packer (1,600-token default, snapshot-pinned)
          Ranked paths • verbatim cited spans • explicit uncertainty & expand cursor
```

| Stage | What Happens | Output |
| --- | --- | --- |
| **Background index** | Inventory → parse changed files → resolve → FTS5 → compile CSR/CSC → atomic publish | Pinned searchable snapshot |
| **1. Agent call** | Agent sends raw query, optional file/symbol hints, and optional local log path | `locate_bug` request |
| **2. Diagnostic compiler** | Stream-parse frames, chained exceptions, routes, identifiers, failing tests, and template counts | Compact redacted evidence bundle |
| **3. Global retrieval** | Exact path/symbol/route lookups + weighted FTS5 across entire repo; optional semantic cards | Protected & flat candidate lanes |
| **4. Structural discovery** | Bounded 1–2 hop forward/reverse traversal over trusted edges with hub dampening | Expanded candidate union |
| **5. Rerank** | C1 scores always available; C4/C3 rerank the bounded ≤512-node subgraph; outside files keep base score | Ranked files with provenance |
| **6. Pack** | Verbatim source slices, 1-indexed lines, reasons, `snapshot_id`, redaction/degraded flags | Compact MCP response |
| **7. Verify** | Agent reads, edits, runs tests, and calls `expand_context` or IDE tools if needed | Verified patch or honest failure |

---

## Subsystem Specification

### Phase 1 — Canonical Ontology, Storage & Extraction

**6 persistent node kinds:** `PACKAGE`, `FILE`, `SYMBOL` (subtypes: class, function, hook, component, test), `ROUTE` (namespaced by service/protocol/method/normalized template), `DATA_ENTITY` (table, ORM model, column, config, DOM/CSS identity — never secret values), and `UNRESOLVED` (retains ambiguous raw references without fabricating edges).

**9 forward relation families (`0–8`)** — reverse adjacency derives message type **`family + 9`**, yielding **18 directional types (`0..17`)**:

| ID | Family | Source → Target |
| --- | --- | --- |
| `0` | `CONTAINS` | `PACKAGE → FILE → SYMBOL` |
| `1` | `IMPORTS` | `FILE/SYMBOL → FILE/SYMBOL` |
| `2` | `CALLS` | `SYMBOL → SYMBOL` |
| `3` | `INHERITS` | `SYMBOL → SYMBOL` |
| `4` | `UI_LINK` | `component → handler/hook/component` (bind/render) |
| `5` | `HTTP_LINK` | `caller → ROUTE → handler` (request/handle) |
| `6` | `ACCESSES_DATA` | `SYMBOL → DATA_ENTITY` (db/config/read/write) |
| `7` | `TESTS` | `test FILE/SYMBOL → FILE/SYMBOL` |
| `8` | `CO_CHANGE` | `FILE → FILE` (historical, optional; stored unordered) |

- **SQLite tables (single writer, WAL, FKs enabled):** `workspaces`, `generations`, `files`, `nodes`, `refs`, `edges`, `fts_docs` + external-content `fts_files` (`bm25(fts_files, 3, 2.5, 2, 1)` over `path, identifiers, literals, body`), `cards`, and `inventory` (`indexed | partial | failed | excluded`).
- **OGCSR v1 binary artifact (`graph_gen_N/`):** `manifest.json` (magic, generation, schema hash, little-endian byte order, `N`, directed `E`, dtype/shape/SHA-256 per array) plus `indptr.u64`, `indices.u32`, `edge_type.u8`, `conf.f32`, and `reverse_*`.
- **Atomic generation & CAS:** stage DB rows, source CAS blobs (SHA-256 compressed UTF-8 text), and FTS updates in one SQLite transaction; write temp graph files, `fsync`/checksum, rename to immutable `graph_gen_N/`, then commit `ready_gen`. Readers hold leases before `mmap`; crashes fall back to the last committed generation. Never mix generations or pair stale line numbers with changed bytes.
- **Offsets:** UTF-8 half-open byte offsets internally; 1-indexed inclusive line bounds on output.
- **Extraction & resolution (P0):** JS/TS/TSX/Python via Tree-sitter (relative imports, alias maps/JSONC, barrels, CommonJS, React JSX handlers, `fetch`/`axios` literals, mounted Express routers, Next.js & FastAPI routes, static SQL/ORM/config). Resolution order: explicit binding/declared receiver type → lexical/file/package scope & arity → unique safe plain call. Speculative member guesses stay out of trusted message passing.
- **Incremental sync:** SHA-256 confirms changed bytes; reparse/invalidate affected edges & refs, reconcile renames/moves/aliases, or choose full rebuild when cost dictates (starting heuristic: `> 30%` changed).

### Phase 2 — Diagnostic Retrieval & Embedding Policy

- **Streaming diagnostic compiler:** `256 KiB` chunks; caps at `64 MiB` / `500K` lines, `64 KiB` per line, `1,024` LRU templates, `64` evidence records. Parses Python, JS/V8/TS, and browser stacks, local source maps, chained exceptions, failing tests, and HTTP method/path. Preserves exception order and raw offsets; redacts secrets before storage/return.
- **Four retrieval lanes:**
  - **Lane A (`direct`):** all exact file/symbol/stack/route matches protected (paginated with overflow count if oversized).
  - **Lane B (`flat`):** global weighted FTS5 + exact path/symbol dict across the whole repo; optional static semantic quota.
  - **Lane C (`graph`):** 1–2 hop trusted forward/reverse expansion (`hops <= 2`, `fanout <= 32`, hub dampening `1 / sqrt((1 + deg u)(1 + deg v))`).
  - **Lane D (`recovery`):** relaxes query tokens, invokes optional static/lazy semantics, or broadens flat `K` to `500–1,000`.
- **Query-regime defaults:**

  | Query Regime | Flat `K` | Graph Additions | Lazy Encoder |
  | --- | ---: | ---: | --- |
  | Exact trace / path | 48 | 32 | Off |
  | Strong lexical / error | 96 | 48 | Usually off |
  | Normal natural language | 160 | 64 | Conditional |
  | Vague / zero overlap | 256 | 96 | Conditional |
  | Broaden | 500–1,000 | Capped | If useful |

- **Scoring & bounds:** BM25-first for exactness; weighted RRF (`k = 60`, absent channels = `0`) for mixed queries. Semantic extra `≤ 128`, graph additions `≤ 96`, GNN subgraph `≤ 512` nodes and `≤ 8,192` directed edges.
- **Default `1,500 ms` latency budget:** diagnostic `200 ms`, exact/BM25 `100 ms`, optional semantic `500 ms`, graph/features `200 ms`, rank/pack `150 ms`, reserve `350 ms`.
- **Tiered embeddings:**
  - **Tier 0 (mandatory):** none — exact + BM25 + graph work offline without ML.
  - **Tier 1 (optional):** static semantic cards (`path`, kind, top signatures, doc first line, imports/calls, route/data literals) — evaluate `blink-code-16M-int8` (256-dim; `50K × 256 int8 = 12.8 MB` raw vectors excluding scales/metadata) encoded in background on cache misses only.
  - **Tier 2 (optional):** CPU ONNX `bge-small-en-v1.5` (or compact code alternative) on query + top `32–64` recovered cards with hard deadline, cached by exact input; skipped safely if late.

### Phase 3 — Learned Ranking (`C4` & `C3`), 40-Feature Schema & Data

- **Frozen 40-feature schema v1 (`float32`, shared between training and runtime):**

  | Slots (0-based) | Group | Definitions |
  | --- | --- | --- |
  | `0–7` | Exact + lexical | `0` explicit path, `1` stack frame, `2` exact symbol, `3` exact route, `4` BM25 normalized score, `5` reciprocal BM25 rank, `6` identifier overlap, `7` literal/error overlap |
  | `8–15` | Semantic | `8` static file cosine, `9` static best-symbol cosine, `10` static reciprocal rank, `11` static available, `12` lazy cosine, `13` lazy reciprocal rank, `14` lazy available, `15` channel agreement count normalized |
  | `16–23` | Structure | `16` log in-degree, `17` log out-degree, `18` min hops to anchor (capped), `19` anchor reachable flag, `20` trusted anchor neighbor count, `21` route/UI bridge count, `22` max incident confidence, `23` mean incident confidence |
  | `24–31` | Type + metadata | `24` file, `25` symbol, `26` route, `27` data, `28` test flags, `29` log file size, `30` symbol count log, `31` parse partial flag |
  | `32–39` | Baseline + context | `32` base score normalized, `33` base percentile rank, `34` protected flag, `35` graph-discovered flag, `36` lexical query coverage, `37` base top1/top2 margin, `38` query has anchors, `39` pre-base co-change max weight (`0` if disabled) |

  *(Age/churn omitted to avoid history leakage; `UNRESOLVED` and `PACKAGE` nodes excluded from the learned graph in v1 unless ablated.)*

- **`Rel-GATv2-Res` (C3) starting contract:** input `X ∈ ℝ^{N×40}`, hidden `96`, `L = 2` layers, `H = 4` heads of dim `24`, `18` directional relation types, rank-4 relation adapters (ablate), and confidence log-prior:
  $$H_0 = \operatorname{LayerNorm}(\operatorname{GELU}(XW_{\text{in}} + b_{\text{in}}))$$
  $$z_{ij}^{(h)} = Q_{i,h} + K_{j,h} + R_{r,h}, \quad a_{ij}^{(h)} = a_h^\top \operatorname{LeakyReLU}(z_{ij}^{(h)}) + \log(\text{conf}_{ij} + \varepsilon)$$
  $$H \leftarrow \operatorname{LayerNorm}\!\left(H + \sigma(G([H, M])) \odot \operatorname{GELU}(M)\right), \quad s_i = \text{base}_i + \eta \cdot \text{gate}_i \cdot \tanh(\delta_i)$$
  Actual parameter count is derived from exported tensors (target artifact `< 2 MB`, CPU `p95 < 50 ms` at `512` nodes). Files outside the 512-node subgraph keep `base_i` on the same scale.
- **Training & controls:** offline PyTorch/PyG (`AdamW lr=3e-4`, `wd=1e-4`, clip `1.0`, dropout/edge dropout `0.1`, `≥ 3` seeds, early stop on dev `nDCG@10`). Loss = multi-positive listwise CE + hard-negative pairwise margin (`0.2`) + no-gold abstention (`0.1`). Compare C1, **C4 LightGBM LambdaMART**, parameter-matched residual MLP, real-edge C3, and type/degree-preserving edge-shuffled C3 on identical candidate pools.
- **Export parity:** non-executable `model.npz` (`allow_pickle=False`) + `manifest.json` (schema hash, relation map, shapes, split hashes, SHA-256, `eta`). Verify PyTorch-vs-NumPy and LightGBM-vs-exporter scores within `atol = 1e-5, rtol = 1e-5` across `≥ 100` random, isolated, and realistic cases.
- **Datasets & leakage prevention:** pre-fix `base_commit` snapshots only (no patches, post-fix summaries, or added tests); repo/fork-family disjoint dev/holdout + temporal audit; never inject oracle positives into retrieval. Candidate sources (verify versions/licenses first): `BeetleBox`/`BLAZE`, permitted issue-fix corpora, self-mined permissive full-stack repos; prototype target `100–500` real train examples, scaling toward `1K–10K` later.

### Phase 4 — MCP Surface, Context Packing & Security

Five **read-only** tools over **stdio** (verified official MCP Python SDK; all logs on `stderr`; one configured workspace root per process; CLI `distill` handles standalone logs without expanding the tool surface):

| Tool | Inputs | Returns |
| --- | --- | --- |
| `locate_bug` | `query`, optional `log_text` / `log_file_path`, `explicit_files`, `symbols`, `active_file`, `token_budget=1600`, `latency_budget_ms=1500` | `snapshot_id`, `index_state`, `ranker`, `confidence`, ranked `results[]` (path/symbol/lines/source/score/reasons/protected), `evidence_id`, `degraded[]`, `missing_evidence[]`, `truncated`, `can_expand`, `timing_ms`, `token_estimate` |
| `expand_context` | `snapshot_id`, `targets` (path/symbol/line range/evidence ID), `level`, `budget`, optional `mode=broaden_candidates` | Exact requested spans or broader ranked results |
| `find_symbol` | `name`, optional `kind` / `path` hint, `limit` | Definitions and locations with explicit ambiguity |
| `trace_dependencies` | `path` / `symbol` / `route`, `direction`, `depth<=2`, node cap | Typed paths with confidence and provenance |
| `get_index_status` | *(no args)* | Indexed/failed/excluded counts, generation, readiness, index/feature/model versions, degraded state |

- **Progressive packer:** compact pointers + 1–3 verbatim spans (`1,600`-token default; evaluate `500 / 1,200 / 1,600 / 3,000 / 6,000`), never rewrites prior turns, reports token estimator and redactions/truncation, returns drift error on stale source bytes.
- **Security checklist:** file-descriptor workspace jail (reject traversal, symlink escapes, outside-root paths); zero repo-code execution or writes; skip sensitive credential files; secret patterns + conservative entropy redaction; untrusted evidence delimiters; strict byte/line/parse/graph/token caps & cancellation; private DB/CAS permissions with artifact hash verification; JSON-RPC-only `stdout`.
- **Minimal optional host rule:** *"For multi-file bug investigations, call `locate_bug` first; validate results using normal read/grep/test tools."*

---

## Validation Protocol, Gates & Acceptance Targets

| Level | Scope & Metrics |
| --- | --- |
| **A / System** | Pinned real repos (`requests`, `flask`, `express`, `fastapi`, `django`, `react`, `next.js`, `TypeScript`, `vscode`, + 2 larger) and synthetic `100 / 500 / 1K / 5K / 10K / 50K` fixtures on ~4-core / 8–16 GB SSD laptop. Cold, partial-ready, warm, no-op, 1/100-file edits, rename, delete, branch switch, crash recovery, log storms; `≥ 5` expensive runs, `≥ 100` warm queries. |
| **B / Localization** | Frozen candidate union for reranker comparison (C1/C4/C3, matched MLP, shuffled-edge C3) plus channel ablations across `K = 10 / 25 / 50 / 100 / 200 / 500 / 1000`. Report Any/All-Gold, Recall@K (macro/micro), Hit@K, MRR, nDCG@10 (primary), no-gold behavior, repo-clustered paired bootstrap CIs, `≥ 3` seeds. |
| **C / Agent outcome** | Paired runnable pre-fix issues (baseline vs `+C1` / `+C4` / `+C3`), identical model/tools/oracle, randomized order, isolated caches. Report fail-to-pass & pass-to-pass fix rate, total input/output/cache tokens, billed cost, wall time, tool calls, and **cost per successful fix**. |

### Initial Acceptance Targets (Unmeasured)

| Metric | Target |
| --- | --- |
| Cold indexing (`5K` / `50K` files) | `< 15 s` / `< 120 s` (partial-ready before optional semantic jobs) |
| Warm MCP fast path | `p95 < 1 s` (fallback/timeout reported separately) |
| GNN CPU inference / artifact | `p95 < 50 ms` at `512` nodes; weights `< 2 MB` |
| Memory at `50K` files (excl. agent) | Steady RSS `< 500 MB`; index peak `< 1.5 GB` |
| Session efficiency | `20–40%` total token reduction aspiration; lower cost or faster verified fixes |

### Phase Gates (Human Review Required)

- **G1 (Index):** 100% inventory reconciliation & SHA-256 byte recovery; fresh-vs-incremental canonical equality (+ 20 historical commits where available); crash/concurrency safety; `≥ 100` independently adjudicated real `CALL`/`UI`/`HTTP` edges targeting `≥ 95%` point precision (report CI & recall); 100–50K timings.
- **G2 (Retrieval):** 100% protected-anchor retention, zero flat displacement; repo-disjoint dev comparison targeting `≥ 90%` any-gold coverage at declared `K`; `50K`-line log distill `≤ 1.5 s`, zero synthetic secret leakage; freeze retrieval config before Phase 3.
- **G3 (Ranking):** Leakage audit & deterministic shard hashes; C4/MLP/C3/edge-shuffle across `≥ 3` seeds; `.npz` parity `≤ 1e-5` across `≥ 100` cases; C3 becomes default **only** if paired CI beats C4, matched MLP, and shuffled-edge control (and passes G5). Otherwise C4 or C1 ships as default.
- **G4 (MCP):** All 5 tools pass schema, stdio, timeout/cancel, budget, exact-span fidelity, and adversarial workspace tests; live IDE smoke test (target Antigravity or VS Code). Unverified clients remain labeled `UNTESTED`.
- **G5 (Release):** Pre-registered non-inferiority margin (`-3 pp` proposed; `LCB_0.95 > margin`) and at least one primary efficiency metric with CI excluding zero. Underpowered pilots are labeled `EXPLORATORY`.

---

## Roadmap

### 21-Day Research Prototype Sprint (~126 h)

- [ ] **Day 1:** Freeze ADRs, verify toolchain/licenses, pin fixtures, CI, and baseline measurements.
- [ ] **Days 2–5:** Phase 1 — inventory, SQLite/FTS5, JS/TS/TSX/Python extractors, typed resolver, UI/HTTP links, atomic generations, incremental/crash tests.
- [ ] **Days 6–7:** **Gate G1** — real-repo precision sample, 100+/5K benchmarks, 50K synthetic stress test.
- [ ] **Days 8–10:** Phase 2 — streaming distiller, protected exact/BM25 lanes, graph additions, optional cards, dev benchmark (**Gate G2**).
- [ ] **Days 11–14:** Phase 3 — audited manifests, 100–500 issues if feasible, C4/MLP/C3 + edge-shuffle training, export parity (**Gate G3**).
- [ ] **Days 15–17:** Phase 4 — context packer, 5 MCP tools, live IDE demo, security/timeout suite (**Gate G4**).
- [ ] **Days 18–20:** Phase 5 — Level A/B reruns, paired agent test, regression & reproducibility checks.
- [ ] **Day 21:** Viva demo, model card, report, pinned RC, explicit **Gate G5** verdict (`PASS | FAIL | EXPLORATORY`).

### 16-Week Production Hardening

- **Weeks 1–3:** Research prototype sprint (above).
- **Weeks 4–6:** Fault injection for DB/graph/CAS, 20-commit incremental fuzzing, expanded resolver gold & 5K/50K tuning.
- **Weeks 7–8:** SBOM/license audit, lockfile, Windows/macOS/Linux installs, watcher/`mmap` stress, input fuzz & egress guards.
- **Weeks 9–12:** Scale audited datasets (`1K–10K`), repo/fork-disjoint holdout, calibration & latency parity.
- **Weeks 13–16:** Real agent pilot, powered non-inferiority study, billing/cache receipts, host compatibility, reproducibility release.

---

## Repository Layout

Current workspace layout:

```text
OntoGraph/
├── pyproject.toml                  # Hatch build; runtime + [onnx], [train], [dev] extras
├── README.md
├── src/ontograph/
│   ├── py.typed                    # PEP 561 typing marker
│   ├── core/                       # Config, workspace jail, snapshot pinning
│   ├── indexer/                    # Inventory, Tree-sitter extractors, resolver, sync
│   ├── storage/                    # SQLite WAL + FTS5, source CAS, OGCSR v1 CSR/CSC
│   ├── diagnostics/                # Streaming log distiller, stack parsers, redactor
│   ├── embeddings/                 # Optional Tier-1 static & Tier-2 lazy ONNX encoders
│   ├── retrieval/                  # Lanes A–D, bounded CSR expansion, query routing
│   ├── ranking/                    # C1 baseline, C4 LightGBM, C3 NumPy/SciPy Rel-GATv2-Res
│   ├── context/                    # Progressive span packer, drift check, untrusted framing
│   ├── mcp_server/                 # 5 read-only MCP stdio tools
│   └── cli/                        # CLI entry points
├── training/                       # Offline training (excluded from core runtime)
├── benchmarks/                     # Level A/B/C benchmark harnesses
├── docs/
│   ├── README.md                   # Docs index
│   ├── adr/                        # Binding ADRs (A1–A9) & threat model
│   ├── blueprints/                 # v1-final-architecture.pdf (binding) + earlier blueprints
│   ├── plan/                       # implementation-plan.html (21-day sprint tracker)
│   └── research/                   # ontograph-research.pdf
├── manifests/                      # SHA-256 checksummed repo/dataset split manifests
├── receipts/                       # Phase gate receipts (G1–G5)
└── tests/                          # Unit, fixture, property, integration, and security tests
```

### Planned CLI Acceptance Interface

```bash
ontograph doctor
ontograph index <repo> | ontograph stats <repo>
ontograph locate <repo> --query "..." --mode light
ontograph serve --workspace <repo>
python -m eval.audit --manifest <manifest.json>
python -m benchmarks.level_a --manifest <repos.json>
pytest -q
```
