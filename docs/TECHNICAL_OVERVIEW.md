# OntoGraph — Technical Overview, Architecture & Phase Progress

This document consolidates OntoGraph's complete system architecture, technology stack, ontology and feature schema, dataset statistics, training and held-out benchmark results, validation gates (`G1`–`G5`), phase-by-phase progress (Phases 1–4G and upcoming Phase 5), known limitations, and repository layout.

For installation and day-to-day usage, see the root [`README.md`](../README.md).

- **Release Candidate:** `0.1.0rc1` on branch `phase4` (pre-merge into `main`, pre-PyPI publication)
- **License:** MIT ([`LICENSE`](../LICENSE)) for OntoGraph source code *(private `Corpus/` and `data/phase03*` datasets remain excluded; trained weights stay outside the wheel pending upstream dataset-term review — see [`release/licensing_review.md`](release/licensing_review.md))*
- **Binding specification:** [`blueprints/v1-final-architecture.pdf`](blueprints/v1-final-architecture.pdf) *(overrides earlier drafts)*
- **Documentation index:** [`README.md`](README.md) · **ADRs:** [`adr/README.md`](adr/README.md) · **Threat model:** [`security/threat_model.md`](security/threat_model.md)
- **Frozen held-out protocol:** [`../reports/phase03/test_evaluation_protocol.md`](../reports/phase03/test_evaluation_protocol.md) · **Final test report:** [`../reports/phase03/test_final_evaluation.md`](../reports/phase03/test_final_evaluation.md)
- **Interactive sprint checklist:** [`plan/implementation-plan.html`](plan/implementation-plan.html)

---

## 1. Technology Stack

| Layer | Technology | Role |
| --- | --- | --- |
| **Language & Packaging** | Python `3.11+` (`3.12.3` tested on Linux), `uv`, `hatchling>=1.27` (PEP 639) | Core package, locked dependencies, lean wheel |
| **Parsing & Extraction** | `tree-sitter` (`0.27.0`), `tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`, optional `[grammars]` (`tree-sitter-language-pack`) | Offline Level A AST extraction (`Python`, `JS/JSX`, `TS/TSX`) + Level B static extraction |
| **Storage & Search** | SQLite `WAL` + external-content `FTS5`, SHA-256 content-addressed store (`CAS`), `mmap`ped **`OGCSR v1`** binary CSR graph | Transactional lexical index, byte-exact source recovery, immutable snapshot graphs |
| **Math & Retrieval** | `numpy>=1.26`, `scipy>=1.13`, `pathspec>=0.12` | Deterministic `C1` retrieval, graph traversal, frozen 40-slot `features-v1` schema |
| **Optional Learned Rankers** | `lightgbm` (`4.7.0`), CPU `torch` (`2.16.0+cpu`), `safetensors` (`0.8.0`) | Optional bug-localization rerankers (`fast` LambdaMART / `graph` sparse `Rel-GATv2`); **not** loaded on non-bug tasks |
| **Context Packing** | `ontograph-pack-v1` (`est_utf8_div3` + hard UTF-8 byte ceiling) | Token-budgeted responses & snapshot-pinned progressive expansion |
| **MCP Server (`[mcp]`)** | Official Python SDK `mcp==2.4.0` (`2026-07-28` + `2025-11-25`), `starlette`, `uvicorn` (`proxy_headers=False`), `PyJWT`, `cryptography` | Universal read-only `stdio` and loopback `streamable-http` server |
| **Quality & Testing** | `pytest`, `hypothesis`, `ruff`, `mypy --strict`, `@modelcontextprotocol/conformance@0.2.0` | Unit, property, security, ML parity, conformance, and 50K-file scale testing |

---

## 2. System Architecture

All ranking modes and MCP tools share **one index, one candidate pool, one frozen 40-feature schema (`features-v1`), and one read-only snapshot contract**—switching rankers never requires re-indexing.

```text
Repository (indexed on demand or watched)              User Request / Error Log / Stack Trace
  WorkspaceJail (O_NOFOLLOW, O_NONBLOCK, fstat)          Phase 4B streaming input processor
  Inventory → Tree-sitter AST → Typed Resolver           UTF-8 byte caps + ProductionRedactor
  Atomic SQLite WAL/FTS5 + OGCSR v1 + SHA-256 CAS        Deterministic diagnostic distillation
                    │                                                  │
                    └───────────────────────┬──────────────────────────┘
                                            ▼
          Phase 4C: Task-Aware Intent Router (9 intents, zero ML on non-bug tasks)
            ├─ General tasks (architecture / task-context / find_symbol / trace / impact)
            │    └─ Lexical FTS5 + hub-dampened ontology graph traversal (deterministic)
            └─ Bug localization (`locate_bug` / `ontograph locate`)
                 │
                 ▼
          Stage 1: Repository-Wide Candidate Retrieval (Lanes A–D)
            • Lane A (direct):  exact paths, stack frames, symbols, routes (protected)
            • Lane B (flat):    weighted BM25 FTS5 (path 3, ident 2.5, literal 2, body 1)
            • Lane C (graph):   1–2 hop traversal on trusted edges (fanout ≤ 32, hub-dampened)
            • Lane D (recover): broadened search when initial overlap is weak
                 │
                 ▼
          Stage 2: Bounded Projection & Frozen 40-Feature Schema (features-v1)
            • Subgraph cap: ≤ 512 nodes, ≤ 8,192 directed edges (18 directional relations)
            • Pre-fix isolation for research graphs; labels attached strictly post-hoc
                 │
                 ▼
          Stage 3: Phase 4A Local CPU Ranking (single schema, pluggable scorers)
            • light (`graph_assisted_c1`, C1) — zero-ML deterministic floor
            • fast  (`lgb_tuned`, 976.5 KB)   — provisional default (no PyTorch)
            • graph (`compact_gnn`, 511.6 KB) — optional sparse Rel-GATv2 reranker
                 │
                 ▼
          Stage 4: Phase 4D Context Packer (`ontograph-pack-v1`)
            • Profiles: minimal (800) / balanced (1,600) / deep (3,200) est. tokens + byte cap
            • Snapshot-pinned verbatim excerpts, redaction, opaque expansion handles
                 │
                 ▼
          Stage 5: Phase 4E–4G Universal Read-Only MCP Server (`mcp==2.4.0`)
            • 7 read-only tools • `stdio` (default) & loopback `streamable-http`
            • Spec `2026-07-28` (+ `2025-11-25` legacy) • strict arg validation • 32/32 conformance
```

### Ranking Modes (`C1`, `C4`, `C3`)

| CLI / MCP Mode | Research ID | Model / Role | How It Scores Candidates | Runtime Deps | Status |
| --- | --- | --- | --- | --- | --- |
| **`light`** | `C1` / `graph_assisted_c1` | Deterministic fallback | Exact path/symbol/route/stack-frame anchors + weighted BM25 + 1–2 hop trusted graph discovery | Core only (offline, zero ML) | Complete & verified |
| **`fast`** *(default)* | `C4` / `lgb_tuned` | Provisional default | LightGBM LambdaMART (`366` trees) on 40 raw `features-v1` slots (`protect_direct_anchors=False` natively) | `lightgbm` | Trained (`seed=42`) & test-evaluated |
| **`graph`** | `C3` / `compact_gnn` | Optional ranker | 2-layer sparse typed `RelGATv2Reranker` (`H=64`, `4` heads, `126,151` params, `511.6 KB` `.npz`, `protect_direct_anchors=True`) | `torch` (+ optional `safetensors`) | Trained (`seed=42`) & test-evaluated |

*(Additional evaluated research controls, excluded from production routing: `lgb_default` [`best_iteration=2`, underfit], `mlp_control` [`528,964` params, feature-only residual MLP, no edges], and `primary_gnn` [`1,070,088` params, `3L, H=160, 4h`, `4.20 MiB` — outperformed by `compact_gnn`].)*

Fallback chain: `graph` → `fast` → `light`; `fast` → `light`; `light` always available. Every degradation explicitly reports `deg: true`, actual `ranker`, and `fallback_reason`.

### Key Architectural Decisions ([`adr/README.md`](adr/README.md), A1–A9)

- **A1 (Offline / Zero ML in indexing):** Pure deterministic parsing, SQLite FTS5, and graph compilation; optional bulk embeddings disabled in v1.
- **A2 (External-content FTS5):** Transactional SQLite WAL + `fts_docs` / `fts_files` full-text search with integrity checks.
- **A3 (Crash-safe snapshots):** Immutable `graph_gen_<N>/` `OGCSR v1` directories + SHA-256 content-addressed source cache (`CAS`) with reader leases.
- **A4 (Canonical 6/9/18 ontology):** `6` node kinds (`PACKAGE`, `FILE`, `SYMBOL`, `ROUTE`, `DATA_ENTITY`, `UNRESOLVED`), `9` forward relation families (`CONTAINS`, `IMPORTS`, `CALLS`, `INHERITS`, `UI_LINK`, `HTTP_LINK`, `ACCESSES_DATA`, `TESTS`, `CO_CHANGE` [disabled in v1]), and `9` reverse edges (`family + 9` = `18` directional IDs).
- **A5 (Uncertainty isolation):** Ambiguous/speculative/unresolved references remain in `refs` and are excluded from trusted message-passing arrays.
- **A6 (Pickle-free deployment artifacts):** `OGCSR v1` arrays, `.npz` (`allow_pickle=False`), `.safetensors`, and LightGBM `.txt` models (loaded from SHA-256-verified in-memory UTF-8 `model_str` to prevent TOCTOU).
- **A7 (Workspace jail & zero execution):** `WorkspaceJail` (`realpath`, `O_NOFOLLOW`, `O_NONBLOCK`, `fstat` checks), credential-file exclusions, and never executing repository code.
- **A8 (Leakage prevention):** Strict pre-fix `base_commit` graphs; post-hoc ground-truth labels; zero owner/family/commit/hash overlap across splits.
- **A9 (Evidence-driven gating):** Learned rankers promote only when paired repo-family-clustered bootstrap 95% CIs beat baselines under pre-registered protocols.

### Supported Languages (v1)

- **Deep AST extraction (`P0`):** Python, JavaScript, JSX, TypeScript, and TSX via official Tree-sitter grammars (covering `1,302 / 1,892` = **`68.8%`** of eligible held-out test cases).
- **Lexical / basic search:** Java, PHP, Rust, Go, SQL, config, and other files (`590 / 1,892` = **`31.2%`** of held-out test cases).

### Frozen 40-Feature Schema (`features-v1`)

Digest: `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2` · Ontology hash: `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc`

| Slots | Group | Count | Notes |
| --- | --- | ---: | --- |
| `0–7` | Lexical / BM25 (`bm25_raw_neg_norm`, `bm25_recip_rank`, `bm25_margin_top1`, field hits, term coverage) | `8` | Active |
| `8–15` | Exact & Diagnostics (`is_direct_anchor`, `is_stack_frame`, `is_explicit_path`, symbol/route/literal, ambiguity, frame count) | `8` | Active |
| `16–21` | Semantic (`sem_t1_*`, `sem_t2_*`) | `6` | Disabled (`0.0`) in v1 |
| `22–31` | Graph Structure (in-projection, graph-discovered, hop inverse, dampened score, log degrees, relation touches) | `10` | Active |
| `32–37` | File Properties (log size, parse status flags, test/doc/vendor flags) | `6` | Active |
| `38–39` | Meta / History (`channel_count_norm`, `cochange_prebase_score`) | `2` | Slot `39` disabled (`0.0`) in v1 |

*(Full slot math, transforms, and `.npz` array layouts: [`../reports/phase03/phase03c_schema.md`](../reports/phase03/phase03c_schema.md).)*

---

## 3. Phase-by-Phase Progress

| Phase | Commit / Branch | Summary & Key Verified Metrics | Gate / Report |
| --- | --- | --- | --- |
| **Phase 1** — Indexer & Graph Store | `main` | Tree-sitter AST (`JS/JSX/TS/TSX/Python`), typed resolver, SQLite WAL + FTS5, `OGCSR v1` binary graph, SHA-256 CAS byte-exact recovery, incremental sync & watcher, crash safety, `WorkspaceJail`. | **G1 PASS** ([`reports/phase01/`](../reports/phase01/)) |
| **Phase 2** — Diagnostic Retrieval | `main` | Streaming log distiller (`50K`-line `≤ 1.5s`), query compaction, Lanes A–D multi-channel retrieval, protected anchors, frozen `features-v1` 40-slot schema. | **G2 PASS** ([`reports/phase02/`](../reports/phase02/)) |
| **Phase 3B/3C** — Graph Corpus | `main` | Preflight, 99-case pilot, and train/val graph release: **`15,178 / 15,232` (`99.65%`)**, `1,222 / 1,222` SHA-256 verified, `0` cross-split overlap. | `PASS_WITH_WARNINGS` ([`phase03c_final_acceptance.md`](../reports/phase03/phase03c_final_acceptance.md)) |
| **Phase 3D–3F** — Training & Holdout | `ddcfaf3` / `main` | 5 full verified `seed=42` model bundles, isolated held-out test release (**`1,890 / 1,892`**, `99.89%`), and frozen E2E evaluation (`n = 1,892`). | **G3 Partial** (single seed; [`test_final_evaluation.md`](../reports/phase03/test_final_evaluation.md)) |
| **Phase 4A** — Local CPU Inference | `918544f` (`phase4`) | `src/ontograph/inference/` (`fast`/`graph`/`light`), pickle-free SHA-256 + in-memory UTF-8 `model_str` LightGBM loader (TOCTOU fix), **`1,951`-case parity `0.0`**, zero PyTorch in `fast`/`light`. | **PASS** ([`phase04a_acceptance.md`](../reports/phase04/phase04a_acceptance.md)) |
| **Phase 4B** — Input Processing | `0939638` (`phase4`) | `src/ontograph/inputs/` typed `DiagnosticInput`, UTF-8 byte caps, `ProductionRedactor`, authorized FD-based log reading, `50K`-line `< 0.5s`. | **PASS** ([`phase04b_acceptance.md`](../reports/phase04/phase04b_acceptance.md)) |
| **Phase 4C** — Codebase Intelligence | `2d9df2d` (`phase4`) | `src/ontograph/intelligence/` 9-intent task router, `get_codebase_context`, `get_task_context`, `find_symbol`, `trace_dependencies`, `analyze_change_impact`, zero ML on non-bug tasks. | **PASS** ([`phase04c_acceptance.md`](../reports/phase04/phase04c_acceptance.md)) |
| **Phase 4D** — Context Packing | `e734c08` (`phase4`) | `src/ontograph/context_packing/` (`ontograph-pack-v1`), `minimal=800` / `balanced=1600` / `deep=3200` `est_utf8_div3` + byte ceiling, `100%` budget compliance, `1.7461 ms` max p95. | **PASS** ([`phase04d_acceptance.md`](../reports/phase04/phase04d_acceptance.md)) |
| **Phase 4E** — Universal MCP Server | `1922807` (`phase4`) | `src/ontograph/mcp/` (`mcp==2.4.0`, spec `2026-07-28` + `2025-11-25`), 7 read-only tools, `stdio` + loopback `streamable-http`, 13 client config generators, `33.77 ms` max incremental overhead. | `PASS_WITH_WARNINGS` ([`phase04e_acceptance.md`](../reports/phase04/phase04e_acceptance.md)) |
| **Phase 4F** — Security & 50K Scale | `43e2846` (`phase4`) | Fixed `proxy_headers=False`, strict `additionalProperties: false` + unknown-arg rejection, UTF-8 transport caps, **`52×` concurrency speedup** (`400f` `n=8`: `2,706 ms → 51.2 ms`), `50K`-file stress test, **`32/32`** `@modelcontextprotocol/conformance@0.2.0` checks. | `PASS_WITH_WARNINGS` ([`phase04f_acceptance.md`](../reports/phase04/phase04f_acceptance.md)) |
| **Phase 4G** — Release Candidate | `43a60ab`–`8c9f5e7` (`phase4`) | `0.1.0rc1` PEP 440 alignment, `pathspec` wheel fix, `>11×` `5K`-file scan optimization, `doctor --mcp --model-dir`, OpenCode `v2.6.6` live connect/reconnect proof, Codex `0.179.0` TOML match, 5 live STDIO demos, clean wheel `light`/`fast`/`graph` verification, licensing review, MIT `LICENSE`. | **G4 `PASS_WITH_WARNINGS`** ([`phase04g_acceptance.md`](../reports/phase04/phase04g_acceptance.md)) |
| **Phase 5** *(upcoming)* | — | Controlled end-to-end paired coding-agent evaluation (task success, fix rate `LCB_0.95 > -3 pp`, provider-reported token/cost savings). | **Upcoming (G5)** |

### Validation Gates (`G1`–`G5`)

| Gate | Phase | Criteria | Status |
| --- | --- | --- | --- |
| **G1** | Phase 1 — Indexer & Graph Store | Inventory, CAS recovery, incremental equivalence, crash safety, `≥ 95%` sampled edge precision | Complete ([`reports/phase01/`](../reports/phase01/)) |
| **G2** | Phase 2 — Diagnostic Retrieval | Protected-anchor retention, `≥ 90%` any-gold dev coverage, `50K`-line log distill `≤ 1.5s`, frozen config | Complete ([`reports/phase02/`](../reports/phase02/)) |
| **G3** | Phase 3 — Ranking & Holdout | Zero leakage, `≥ 3` seeds, `.npz` parity `≤ 1e-5`, paired CI over `C4`/MLP/controls | **Partial** *(single seed `seed=42` complete; multi-seed & homogenized control pending)* |
| **G4** | Phase 4 — MCP Server | Read-only MCP tools, cancel/timeout, budget, byte-fidelity, workspace jail, conformance, `50K` scale | **`PASS_WITH_WARNINGS`** *(local Linux complete; remote OAuth IdP & Windows/macOS CI unverified; [`reports/phase04/`](../reports/phase04/))* |
| **G5** | Phase 5 — Paired Agent Eval | Non-inferior fix rate (`LCB_0.95 > -3 pp`), end-to-end token/cost savings, release candidate | **Upcoming** |

---

## 4. Dataset Statistics & Split Isolation (`OntoGraph-20K v1.1`)

All graph releases are **gitignored and kept strictly private** (never uploaded publicly).

| Split | Source Rows | Quarantined / Excluded | Eligible | Succeeded Graphs | Failed (in E2E Denom) | Shards / Compressed Size | `SHA256SUMS` Verified | Verdict |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |
| **Train** | `13,278` | `1` | `13,277` | `13,227` (`99.62%`) | `50` | Combined with val (`607` shards, `194 MB` on disk / `198.83 MB` dec.) | `1,222 / 1,222` (`91fd7a46...`) | `PASS_WITH_WARNINGS` |
| **Validation** | `2,000` | `45` | `1,955` | `1,951` (`99.80%`) | `4` | *(included above)* | *(included above)* | `PASS_WITH_WARNINGS` |
| **Held-Out Test** *(isolated)* | `2,000` | `108` | `1,892` | **`1,890` (`99.89%`)** | **`2`** | `91` shards (`20.6 MB`) | `190 / 190` (`ff299b79...`) | `PASS_WITH_WARNINGS` |
| **Total** | **`17,278`** | **`154`** | **`17,124`** | **`17,068` (`99.67%`)** | **`56`** | `698` shards | All verified | Isolated |

- **Split isolation verified (`0` overlap):** `train∩val = 0`, `train∩test = 0`, `val∩test = 0` across `instance_id`, `canonical_repo` (repo & owner), `original_repo` (repo & owner), `canonical_owner`, `repo_family_id`, `source_url` (repo & owner), `issue_url`, `base_commit`, `statement_sha256`, `gt_patch_sha256`, and cross-field union owners. All 11 shared short repo names are distinct unrelated projects.
- **Train/Val package (`dataset_digest = c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`):** `1,504,762` candidate rows (`33,110` positive, `0.0225` ratio), `319` zero-positive cases, `2` gold files lost in 512-node cap, `54` documented exclusions (`24` `open-mercato` monorepo scale limit, `22` HTTP-404 repos, `5` backslash fixture paths, `2` `>512` protected anchors, `1` FTS surrogate Unicode). Details: [`phase03c_final_acceptance.md`](../reports/phase03/phase03c_final_acceptance.md), [`phase03c_failure_report.md`](../reports/phase03/phase03c_failure_report.md).
- **Held-Out Test package (private `data/phase03_test_release_OntoGraph_20K_graphs_v1/`):** `914` unique repos (`2.07` cases/repo), `912` `repo_family_id` clusters, generated in **`52.08 min`** (`36.33 cases/min`, adaptive `2–3` workers, max `1` heavy repo, `peak_system_ram=10.20 GiB`, `0 MB` swap, `0` network outages). All `13` final `sealed_unflushed` graphs reconciled into `shard_test_0090.manifest.json` (`0` leftover staging files). `0` gold files lost in 512-node cap. `2` failures retained as `0.0` misses: `marcoplaisier__quotepad-27` (upstream GitHub `HTTP 404`) and `meshery__meshery-14095` (hard `300s` watchdog timeout; earlier commit `meshery__meshery-3412` succeeded in `8.30s`). `1` expired `2021-06-14` presigned S3 URL hit flagged in upstream issue text (`nvidia__hpc-container-maker-378/metadata.json`)—keep release strictly private. Details: [`test_release_acceptance.md`](../reports/phase03/test_release_acceptance.md), [`test_failure_report.md`](../reports/phase03/test_failure_report.md).
- **Test composition (`n = 1,892`):** `Python` `685`, `TypeScript/TSX` `409`, `Other` `254`, `JavaScript/JSX` `208`, `Java` `125`, `PHP` `92`, `Rust` `61`, `Go` `58` · `multi_file=1,056` (`55.8%`), `cross_stack=96` (`5.1%`), `mixed_language=79` (`4.2%`), `has_explicit_gold_path=304` (`16.1%`) · `new_unseen_family=963`, `preserved_v10_test=929`.

---

## 5. Training Results (Validation Split, `E2E n = 1,955`, Single Seed `seed=42`)

All five full model bundles match `dataset_digest = c48d1f6c...`, `schema_digest = 1347d8e6...`, `ontology_schema_hash = 9e4fbd6f...`, and `training_code_commit = ddcfaf36e4d2451731d166d799b989f1b950115d`. All 3 neural models share bit-identical `gnn_preprocessing.json` (`0021ca07d5310f67`). Smoke/incomplete directories are excluded.

| Model | Architecture | Params / Trees | Best Ep/Iter | Artifact Size | Anchor Prot | Val E2E `nDCG@10` | Val `MRR` | Val `Hit@1` | Val `Hit@5` | Val `Hit@10` |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `weighted_bm25` | Baseline | — | — | — | n/a | `0.5557` | `0.5833` | `0.4399` | `0.7703` | `0.8578` |
| `graph_assisted_c1` | Deterministic floor (`C1`) | — | — | — | `True` (band) | `0.5562` | `0.5834` | `0.4399` | `0.7693` | `0.8588` |
| `lgb_default` | LightGBM LambdaMART | `2` trees | `2` | `11.1 KB` | `False` | `0.5896` | `0.6252` | `0.4931` | `0.8000` | `0.8788` |
| **`lgb_tuned`** | LightGBM LambdaMART | `366` trees | `366` | `976.5 KB` | `False` | `0.6229` | `0.6572` | **`0.5274`** | `0.8302` | `0.8916` |
| `mlp_control` | `FeatureOnlyMLPReranker` | `528,964` | `20` | `2.03 MiB` `.npz` | `True` | `0.6145` | `0.6468` | `0.5130` | `0.8246` | `0.8936` |
| **`compact_gnn`** | `RelGATv2Reranker` (`2L, H=64, 4h`) | `126,151` | `20` | **`511.6 KB`** `.npz` | `True` | **`0.6274`** | **`0.6573`** | `0.5228` | **`0.8379`** | **`0.9028`** |
| `primary_gnn` | `RelGATv2Reranker` (`3L, H=160, 4h`) | `1,070,088` | `18` | `4.11 MiB` `.npz` | `True` | `0.6182` | `0.6522` | `0.5207` | `0.8297` | `0.8972` |

*(Validation `graph_disabled_G` diagnostic: `compact_gnn` `0.6274 → 0.5965`, `primary_gnn` `0.6182 → 0.6042`. `0.00e+00` reload/checkpoint parity verified offline across `19` validation + `98` test cases, and `1,951` validation cases in Phase 4A production inference.)*

---

## 6. Held-Out Test Benchmarks (`E2E n = 1,892`, Frozen Protocol)

Protocol frozen prior to test generation and scoring: [`test_evaluation_protocol.md`](../reports/phase03/test_evaluation_protocol.md) (`SHA-256: 94cc6ef1...`). Zero retraining or test-based tuning. Both failed test cases are counted as `0.0` credit in all end-to-end metrics. Full machine-readable report: [`test_final_evaluation.json`](../reports/phase03/test_final_evaluation.json).

### Main Results (Native Exported Policies)

| System | E2E `nDCG@10` | `nDCG@5` | `MRR` | `Hit@1` | `Hit@3` | `Hit@5` | `Hit@10` | `R@5` | `R@10` | `Any-Gold` | `All-Gold` | `Micro` | Succ `nDCG@10` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `weighted_bm25` | `0.5487` | `0.4998` | `0.5720` | `0.4228` | `0.6702` | `0.7574` | `0.8462` | `0.5754` | `0.7057` | `0.9783` | `0.8938` | `0.9256` | `0.5492` |
| `graph_assisted_c1` *(fallback)* | `0.5490` | `0.4994` | `0.5717` | `0.4218` | `0.6707` | `0.7579` | `0.8462` | `0.5752` | `0.7070` | **`0.9836`** | **`0.9228`** | **`0.9435`** | `0.5496` |
| `lgb_default` (`protect=False`) | `0.5788` | `0.5301` | `0.6062` | `0.4757` | `0.6882` | `0.7733` | `0.8584` | `0.5937` | `0.7244` | `0.9836` | `0.9228` | `0.9435` | `0.5794` |
| **`lgb_tuned`** *(provisional default)* | `0.6051` | `0.5606` | `0.6327` | **`0.4989`** | `0.7236` | `0.8013` | `0.8774` | `0.6267` | `0.7468` | `0.9836` | `0.9228` | `0.9435` | `0.6057` |
| `mlp_control` (`protect=True`) | `0.6013` | `0.5556` | `0.6262` | `0.4873` | `0.7183` | `0.7997` | `0.8795` | `0.6250` | `0.7491` | `0.9836` | `0.9228` | `0.9435` | `0.6020` |
| **`compact_gnn`** *(optional)* | **`0.6116`** | **`0.5677`** | **`0.6345`** | `0.4963` | **`0.7315`** | **`0.8087`** | **`0.8916`** | **`0.6405`** | **`0.7612`** | `0.9836` | `0.9228` | `0.9435` | **`0.6123`** |
| `primary_gnn` (`protect=True`) | `0.6054` | `0.5587` | `0.6290` | `0.4905` | `0.7225` | `0.8029` | `0.8901` | `0.6301` | `0.7570` | `0.9836` | `0.9228` | `0.9435` | `0.6060` |

- **Inference-time diagnostic ablations *(NOT retrained controls)*:** `compact_gnn_graph_disabled_G` **`0.5854`**, `compact_gnn_edge_shuffled_diag` **`0.5976`**, `primary_gnn_graph_disabled_G` **`0.5917`**, `primary_gnn_edge_shuffled_diag` **`0.6041`**.
- **Retrieval lift before ranking:** Graph-assisted discovery lifted `All-Gold` recall **`+2.90 pp`** (`89.38% → 92.28%`), `Gold Micro` recall **`+1.79 pp`** (`92.56% → 94.35%`), reduced zero-positive pools (`39 → 29`), and lost **`0`** gold files at the 512-node cap.

### Paired Repo-Family-Clustered Bootstrap 95% CIs (`912` Clusters, `2,000` Resamples)

| Comparison (`A − B`) | `Δ nDCG@10` | 95% CI | Sig `+`? | `Δ MRR` | `Δ Hit@1` |
| --- | ---: | --- | --- | ---: | ---: |
| `compact_gnn − graph_assisted_c1` | `+0.0626` | `[+0.0548, +0.0704]` | `True` | `+0.0627` | `+0.0745` |
| `compact_gnn − weighted_bm25` | `+0.0630` | `[+0.0550, +0.0707]` | `True` | `+0.0625` | `+0.0735` |
| **`compact_gnn − lgb_tuned`** *(native primary)* | **`+0.0065`** | **`[-0.0001, +0.0129]`** | **`False`** | `+0.0018` | `-0.0026` |
| `compact_gnn − mlp_control` | `+0.0103` | `[+0.0046, +0.0159]` | `True` | `+0.0083` | `+0.0090` |
| `compact_gnn − primary_gnn` | `+0.0062` | `[+0.0015, +0.0110]` | `True` | `+0.0055` | `+0.0058` |
| `compact_gnn − compact_gnn_graph_disabled_G` | `+0.0262` | `[+0.0199, +0.0328]` | `True` | `+0.0269` | `+0.0333` |
| `compact_gnn − compact_gnn_edge_shuffled_diag` | `+0.0140` | `[+0.0091, +0.0191]` | `True` | `+0.0121` | `+0.0127` |
| `primary_gnn − lgb_tuned` | `+0.0003` | `[-0.0056, +0.0063]` | `False` | `-0.0037` | `-0.0085` |
| `primary_gnn − mlp_control` | `+0.0041` | `[-0.0007, +0.0086]` | `False` | `+0.0027` | `+0.0032` |
| `primary_gnn − primary_gnn_edge_shuffled_diag` | `+0.0013` | `[-0.0005, +0.0034]` | `False` | `+0.0010` | `+0.0026` |
| `lgb_tuned − graph_assisted_c1` | `+0.0561` | `[+0.0475, +0.0651]` | `True` | `+0.0609` | `+0.0772` |
| `lgb_tuned − mlp_control` | `+0.0038` | `[-0.0001, +0.0076]` | `False` | `+0.0065` | `+0.0116` |
| `lgb_tuned − lgb_default` | `+0.0263` | `[+0.0207, +0.0324]` | `True` | `+0.0265` | `+0.0233` |

### Matched Anchor-Protection Sensitivity *(Diagnostic Only)*

- **`hard_band_on` (`enforce_direct_anchor_protection` on all 5):** `compact_gnn − lgb_tuned = +0.0068 [+0.0003, +0.0130]` (`98.2% > 0`, `True`); `compact_gnn − mlp_control = +0.0107 [+0.0052, +0.0162]` (`True`).
- **`anchor_off` (`protect_direct_anchors=False` on all 5):** `compact_gnn − lgb_tuned = +0.0064 [-0.0001, +0.0128]` (`97.25% > 0`, `False`); `compact_gnn − mlp_control = +0.0100 [+0.0043, +0.0156]` (`True`).
- **Inherent zero-anchor slice (`no_direct_anchor`, `n = 1,471`):** `compact_gnn = 0.6016`, `primary_gnn = 0.5956`, `lgb_tuned = 0.5935`, `mlp_control = 0.5894`, `lgb_default = 0.5696`.

### Language & Provenance Slices (`nDCG@10`, Succeeded `n = 1,890`)

| Slice | `n` | `C1` | `lgb_tuned` | `mlp_control` | `compact_gnn` | `primary_gnn` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `Python` | `684` | `0.6692` | `0.7178` | `0.7140` | **`0.7258`** | `0.7160` |
| `TypeScript/TSX` | `409` | `0.4587` | `0.5248` | `0.5226` | **`0.5475`** | `0.5293` |
| `Other` *(lexical)* | `254` | `0.5136` | `0.5492` | `0.5437` | `0.5522` | **`0.5528`** |
| `JavaScript/JSX` | `208` | `0.5952` | **`0.6847`** | `0.6772` | `0.6639` | `0.6688` |
| `Java` *(lexical)* | `125` | `0.4035` | `0.4628` | `0.4623` | `0.4684` | **`0.4715`** |
| `PHP` *(lexical)* | `92` | `0.3894` | **`0.4777`** | `0.4689` | `0.4719` | `0.4757` |
| `Rust` *(lexical)* | `61` | `0.5247` | `0.5511` | `0.5596` | `0.5647` | **`0.5734`** |
| `Go` *(lexical)* | `57` | `0.3666` | `0.3847` | `0.3793` | `0.3861` | **`0.3863`** |
| `new_unseen_family` | `961` | `0.5100` | `0.5749` | `0.5710` | **`0.5827`** | `0.5749` |
| `preserved_v10_test` | `929` | `0.5906` | `0.6376` | `0.6340` | **`0.6428`** | `0.6382` |

### CPU Latency, Cold-Eval Peak RSS & Artifact Size

| Model | Artifact Size | `< 2 MB`? | Single `mean / p50 / p95 / max` (ms) | `512`-node `p95` (`n=2`) | Batched (`ms/case`) | Cold Eval Peak RSS (MiB)* |
| --- | ---: | --- | --- | ---: | ---: | ---: |
| `lgb_default` | `11.1 KB` | `True` | `0.07 / 0.06 / 0.13 / 1.58` | `0.26 ms` | `0.0089` | `416.7` |
| **`lgb_tuned`** | **`976.5 KB`** | `True` | `0.54 / 0.44 / 1.31 / 2.36` | `2.35 ms` | `0.3534` | `460.4` |
| `mlp_control` | `2,075.4 KB` | `False` | `2.19 / 2.00 / 3.87 / 18.00` | `4.58 ms` | `1.1181` | `533.9` |
| **`compact_gnn`** | **`511.6 KB`** | `True` | `4.54 / 4.18 / 8.20 / 26.76` | `6.19 ms` | `1.9133` | `831.3` |
| `primary_gnn` | `4,204.7 KB` | `False` | `8.87 / 8.06 / 16.85 / 46.61` | `14.95 ms` | `6.5932` | `1,246.9` |

*\*Measured in an isolated subprocess holding Python + PyTorch/LightGBM + all `1,890` loaded test graphs simultaneously (not steady MCP single-query RSS).*

**Why `lgb_tuned` is the provisional default:** Under the pre-registered native primary comparison, `compact_gnn − lgb_tuned` is **`+0.0065 [-0.0001, +0.0129]`** (crosses `0` by `0.0001`). We do not retroactively swap the primary rule to `hard_band_on` (`[+0.0003, +0.0130]`). **`lgb_tuned`** (`976.5 KB`, `1.31 ms` p95, zero PyTorch) ships as default, **`compact_gnn`** (`511.6 KB`, `8.20 ms` p95) is optional, and **`graph_assisted_c1`** is the always-on deterministic floor.

---

## 7. Explicit Limitations

1. **Single training seed (`seed=42`):** Blueprint Gate G3 (`≥ 3` seeds) is **not** satisfied.
2. **Homogenized (untyped) GNN skipped:** **No claim is made that typed relations outperform untyped relations.**
3. **No retrained edge-shuffled control:** `graph_disabled_G` and `edge_shuffled_diag` are inference-time diagnostics only.
4. **Default LightGBM underfit:** `lgb_default` stopped at `best_iteration=2`.
5. **Anchor-protection asymmetry:** Native LightGBM bundles use `protect_direct_anchors=False`; neural bundles use `True`.
6. **Dataset provenance warnings:** `12,685` train/val and `1,892` test rows carry `license_commit_verified=False`; `1,216` test rows lack `source_url` and `1,888` lack `issue_url`. Inner shard `metadata.json` files retain local paths; `1` expired `2021-06-14` presigned S3 URL exists in upstream test issue text (`nvidia__hpc-container-maker-378`)—keep generated releases private.
7. **Model size target (`< 2 MB`):** Met by `lgb_default`, `lgb_tuned`, and `compact_gnn`; exceeded by `mlp_control` (`2.03 MiB`) and `primary_gnn` (`4.11 MiB`).
8. **Runtime skew vs Colab training:** `torch 2.14.1+cu130 → 2.16.0+cpu` and `lightgbm 4.6.0 → 4.7.0` (`0.00e+00` parity verified).
9. **Language & scale coverage:** Deep AST extractors cover Python/JS/JSX/TS/TSX (`68.8%` of test); only `2` test cases reached `512` nodes.
10. **Remote & OS restrictions:** Non-loopback remote HTTP / live external OAuth IdP remain disabled and unverified. CI matrix committed in `.github/workflows/mcp-compat.yml` is unexecuted on macOS and native Windows NTFS (use WSL on Windows).
11. **Token-efficiency claims:** Estimator `est_utf8_div3` is an approximate conservative bound; formal controlled end-to-end coding-agent token savings belong to Phase 5.
12. **Colab notebook formatting:** `notebooks/*.ipynb` are preserved as executed/ready Colab references and carry minor Ruff style warnings.

---

## 8. Phase 3 Operations & Evaluation Commands

```bash
# Train/val generation daemon (isolated to data/phase03/full_generation/)
python3 scripts/phase03_ctl.py status

# Held-out test generation daemon (isolated to data/phase03_test_out/)
python3 scripts/phase03_test_ctl.py status

# Verify & package isolated test release
uv run --offline --locked --extra dev python scripts/accept_and_package_phase03_test.py

# Re-run frozen held-out test evaluation (optional ML wheels; read-only)
uv run --offline --locked --extra dev \
  --extra-index-url https://download.pytorch.org/whl/cpu \
  --with pyarrow==26.0.1 --with torch==2.16.0+cpu \
  --with lightgbm==4.7.0 --with safetensors==0.8.0 \
  python scripts/evaluate_phase03_test.py
```

---

## 9. Repository Layout

```text
OntoGraph/
├── LICENSE                          # MIT License (source code only)
├── README.md                        # End-user quick start, install, MCP tools & CLI
├── pyproject.toml                   # Package metadata (0.1.0rc1, PEP 639 MIT, [mcp]/[dev]/[grammars])
├── uv.lock                          # Locked dependencies
├── .gitignore                       # Excludes Corpus/, data/, artifacts/, caches, checkpoints & secrets
├── .github/workflows/mcp-compat.yml # Cross-platform MCP CI matrix (Linux/macOS/Windows)
├── src/ontograph/
│   ├── api.py, cli.py, config.py, errors.py, snapshots.py, workspace.py
│   ├── context_packing/             # Phase 4D ontograph-pack-v1 budget packing & expansion handles
│   ├── extractors/                  # Tree-sitter AST parsers (JS/JSX/TS/TSX/Python) + web static
│   ├── graph/                       # 6-node / 18-edge ontology & OGCSR v1 binary CSR graph
│   ├── index/                       # Inventory, hashing, incremental sync, delta, git cochange, watcher
│   ├── inference/                   # Phase 4A local CPU inference (fast|graph|light, TOCTOU-safe loaders)
│   ├── inputs/                      # Phase 4B diagnostic input processor & ProductionRedactor
│   ├── intelligence/                # Phase 4C 9-intent router, architecture, task context, symbols/trace
│   ├── mcp/                         # Phase 4E–4F universal read-only MCP server (mcp==2.4.0)
│   ├── resolve/                     # Scope/binding/receiver/call/route/data/SCIP edge resolution
│   ├── retrieval/                   # Lanes A–D, diagnostics, compaction, features-v1, projection
│   ├── storage/                     # SQLite WAL + FTS5, SHA-256 CAS, quotas, migrations
│   └── training/                    # Shared loader, preprocessor, losses, LightGBM & sparse Rel-GATv2
├── configs/phase03/                 # YAML training configs & Colab requirements
├── notebooks/                       # Colab generation & training notebooks (01–03)
├── scripts/                         # Indexed in scripts/README.md (Phases 1–4 ops, eval & benchmarks)
├── eval/, benchmarks/               # Evaluation & benchmark harnesses
├── docs/                            # Technical overview, blueprints, ADRs, contracts, MCP & release docs
├── reports/
│   ├── phase01/, phase02/           # G1/G2 validation receipts
│   ├── phase03/                     # Preflight, pilot, 3C acceptance, frozen protocol & test eval
│   └── phase04/                     # Phase 4A–4G acceptance, parity, security, scale & live demo JSONs
├── tests/                           # Unit, integration, property, regression, security & phase02–04 tests
├── Corpus/                          # Frozen OntoGraph-20K-v1.1 corpus (gitignored, private)
├── data/                            # Train/val & isolated test graph releases (gitignored, private)
└── artifacts/                       # Trained model bundles & checkpoints (gitignored; see note below)
```

*Note: `artifacts/` (`~155 MB`) is excluded in `.gitignore`, though files previously committed in `208c6fc` remain tracked in Git history until explicitly untracked.*
