# OntoGraph

**A local-first, read-only code-intelligence engine for bug localization across full-stack codebases.**

When you give an AI coding agent a bug report or a noisy error log, it normally wastes turns and tokens grepping blindly across your repository—and still misses indirect links (for example, a React component calling an API route handled in Express or FastAPI that queries a database model). OntoGraph indexes a repository locally into SQLite/FTS5 plus an immutable binary dependency graph (`OGCSR v1`), runs deterministic multi-channel retrieval (`C1`), and extracts a frozen 40-feature schema (`features-v1`) for learned reranking (`LightGBM` LambdaMART or sparse `Rel-GATv2-Res`).

> **Current Status (2026-12-22 — Release Candidate `0.1.0rc1` on `phase4`):**
> - **Completed (Phases 1–3):** Phase 1 (indexer, SQLite/FTS5 & `OGCSR v1` graph store), Phase 2 (diagnostic retrieval & frozen 40-feature schema), Phase 3C (train/val graph release: **`15,178 / 15,232`**, `99.65%`), Phase 3D–3F training & **held-out test evaluation** (**`1,890 / 1,892`**, `99.89%`; `E2E n = 1,892`).
> - **Completed (Phase 4A–4G on branch `phase4`, pre-merge / pre-publication):**
>   - **4A** local CPU inference (`src/ontograph/inference/`, `fast`/`graph`/`light`, TOCTOU-hardened pickle-free loaders, `1,951`-case parity `0.0` drift).
>   - **4B** deterministic diagnostic distillation (`src/ontograph/inputs/`, UTF-8 byte limits, `ProductionRedactor`, `50K`-line `< 0.5s`).
>   - **4C** general codebase intelligence (`src/ontograph/intelligence/`, 9-intent router, architecture/task/symbol/trace/impact, zero ML on non-bug tasks).
>   - **4D** `ontograph-pack-v1` token-budgeted context packing (`src/ontograph/context_packing/`, `minimal=800` / `balanced=1600` / `deep=3200` conservative `est_utf8_div3` estimates + byte caps).
>   - **4E–4F** universal read-only MCP server (`src/ontograph/mcp/`, **`mcp==2.4.0`**, spec `2026-07-28` + `2025-11-25`, **`stdio`** default + loopback **`streamable-http`**, **`32/32`** applicable `@modelcontextprotocol/conformance@0.2.0` checks, `proxy_headers=False`, `additionalProperties: false`, `52×` concurrency speedup, `50,000`-file stress test).
>   - **4G** release candidate polish, `pathspec` core wheel fix, clean wheel/`uvx`/`pipx` install checks, `>11×` `5K`-file metadata-scan optimization, `doctor --mcp` bundle integrity checks, OpenCode v2.6.6 `mcp.servers` schema fix, workflow eval, and release docs.
> - **Provisional Ranking Hierarchy (single seed `seed=42`, pending multi-seed Gate G3):**
>   - **Provisional default learned ranker:** **`lgb_tuned`** (`lightgbm_lambdamart_s42_tuned`, `366` trees, `976.5 KB`, `1.31 ms` p95, zero PyTorch dependency, held-out E2E `nDCG@10 = 0.6051`).
>   - **Optional graph ranker:** **`compact_gnn`** (`compact_typed_s42_full_v1`, `126,151` params, `511.6 KB` `.npz`, `8.20 ms` p95, #1 overall held-out E2E `nDCG@10 = 0.6116`, missed native 95% CI vs `lgb_tuned` by `0.0001`: `[-0.0001, +0.0129]`).
>   - **Deterministic fallback:** **`graph_assisted_c1`** (`C1`, zero ML dependency, always available, held-out E2E `nDCG@10 = 0.5490`).
> - **Upcoming:** **Phase 5** end-to-end paired agent evaluation (**Gate G5**).
> - **Key scientific & release caveats:** Single-seed `seed=42` models (Gate G3 `≥ 3` seeds pending); homogenized GNN ablation skipped; remote non-loopback OAuth IdP & native Windows/macOS runners unverified (use WSL on Windows); not published to PyPI yet; repository source code is MIT-licensed ([`LICENSE`](LICENSE)) while `Corpus/` and `data/phase03*` remain private.

- **Binding specification:** [`docs/blueprints/v1-final-architecture.pdf`](docs/blueprints/v1-final-architecture.pdf) *(overrides earlier drafts)*
- **Documentation index:** [`docs/README.md`](docs/README.md) · **ADRs:** [`docs/adr/README.md`](docs/adr/README.md) · **Threat model:** [`docs/security/threat_model.md`](docs/security/threat_model.md)
- **Frozen held-out protocol:** [`reports/phase03/test_evaluation_protocol.md`](reports/phase03/test_evaluation_protocol.md) · **Final test report:** [`reports/phase03/test_final_evaluation.md`](reports/phase03/test_final_evaluation.md)
- **Interactive sprint checklist:** [`docs/plan/implementation-plan.html`](docs/plan/implementation-plan.html)

---

## Ranking Modes (`C1`, `C4`, `C3`)

All ranking modes share **one index, one candidate pool, one 40-feature schema (`features-v1`), and one output contract**—switching rankers never requires re-indexing.

| Mode | Model / Role | How It Scores Candidates | Runtime Deps | Status |
| --- | --- | --- | --- | --- |
| **`C1`** | **`graph_assisted_c1`** *(deterministic fallback)* | Exact path/symbol/route/stack-frame anchors + weighted BM25 + 1–2 hop trusted graph discovery | Core only (offline, zero ML) | Complete & verified |
| **`C4`** | **`lgb_tuned`** *(provisional default)* | LightGBM LambdaMART (`366` trees) on the 40 raw `features-v1` slots (`protect_direct_anchors=False` natively) | `lightgbm` | Trained (`seed=42`) & test-evaluated |
| **`C3`** | **`compact_gnn`** *(optional ranker)* | 2-layer sparse typed `RelGATv2Reranker` (`H=64`, `4` heads, `126,151` params, `511.6 KB` `.npz`, `protect_direct_anchors=True`) | `torch` (or future pure-NumPy exporter) | Trained (`seed=42`) & test-evaluated; strongest multi-seed candidate |

*(Additional evaluated controls: `lgb_default` [`best_iteration=2`, underfit], `mlp_control` [`528,964` params, feature-only residual MLP, no edges], and `primary_gnn` [`1,070,088` params, `3L, H=160, 4h`, `4.20 MiB` — outperformed by `compact_gnn`].)*

---

## Architecture Overview

```text
Repository (indexed on demand or watched)             Query / Bug Report / Error Log
  Inventory → Tree-sitter AST → Typed Resolver          Bounded streaming log distiller
  Immutable atomic generation (SQLite + OGCSR v1)       Secret redaction + query compaction
                    │                                                │
                    └───────────────────────┬────────────────────────┘
                                            ▼
          Stage 1: Repository-Wide Candidate Retrieval (Lanes A–D)
            • Lane A (direct):  exact paths, stack frames, symbols, routes (protected)
            • Lane B (flat):    weighted BM25 FTS5 (path 3, ident 2.5, literal 2, body 1)
            • Lane C (graph):   1–2 hop traversal on trusted edges (fanout <= 32, hub-dampened)
            • Lane D (recover): broadened search when initial overlap is weak
                                            │
                                            ▼
          Stage 2: Bounded Projection & Frozen 40-Feature Schema (features-v1)
            • Subgraph cap: <= 512 nodes, <= 8,192 directed edges (18 directional relations)
            • Never shrinks the ranked candidate pool outside the 512-node cap
            • Pre-fix isolation: base_commit only; labels attached strictly post-hoc
                                            │
                                            ▼
          Stage 3: Ranking (single schema, pluggable scorers)
            • C1 (rule-based floor)        — offline fallback
            • C4 (lgb_tuned, 976.5 KB)     — provisional default
            • C3 (compact_gnn, 511.6 KB)   — optional graph reranker
                                            │
                                            ▼
          Stage 4 (Upcoming — Phase 4): Context Packer & Read-Only MCP Server (stdio)
            • Snapshot-pinned verbatim code spans, secret redaction, untrusted framing
```

### Key Architectural Decisions (`docs/adr/README.md`, A1–A9)
- **A1 (Offline / Zero ML in indexing):** Pure deterministic parsing, SQLite FTS5, and graph compilation; optional bulk embeddings disabled in v1.
- **A2 (External-content FTS5):** Transactional SQLite WAL + `fts_docs` / `fts_files` full-text search with integrity checks.
- **A3 (Crash-safe snapshots):** Immutable `graph_gen_<N>/` `OGCSR v1` directories + SHA-256 content-addressed source cache (`CAS`) with reader leases.
- **A4 (Canonical 6/9/18 ontology):** `6` node kinds (`PACKAGE`, `FILE`, `SYMBOL`, `ROUTE`, `DATA_ENTITY`, `UNRESOLVED`), `9` forward relation families (`CONTAINS`, `IMPORTS`, `CALLS`, `INHERITS`, `UI_LINK`, `HTTP_LINK`, `ACCESSES_DATA`, `TESTS`, `CO_CHANGE` [disabled in v1]), and `9` reverse edges (`family + 9` = `18` directional IDs).
- **A5 (Uncertainty isolation):** Ambiguous/speculative/unresolved references remain in `refs` and are excluded from trusted message-passing arrays.
- **A6 (Pickle-free deployment artifacts):** `OGCSR v1` arrays, `.npz` (`allow_pickle=False`), `.safetensors`, and LightGBM `.txt` models only.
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

*(Full slot math, transforms, and `.npz` array layouts: [`reports/phase03/phase03c_schema.md`](reports/phase03/phase03c_schema.md).)*

---

## Dataset Statistics & Split Isolation (`OntoGraph-20K v1.1`)

All graph releases are kept **gitignored and private** (never uploaded publicly).

| Split | Source Rows | Quarantined / Excluded | Eligible | Succeeded Graphs | Failed (in E2E Denom) | Shards / Compressed Size | `SHA256SUMS` Verified | Verdict |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |
| **Train** | `13,278` | `1` | `13,277` | `13,227` (`99.62%`) | `50` | Combined with val (`607` shards, `194 MB` on disk / `198.83 MB` dec.) | `1,222 / 1,222` (`91fd7a46...`) | `PASS_WITH_WARNINGS` |
| **Validation** | `2,000` | `45` | `1,955` | `1,951` (`99.80%`) | `4` | *(included above)* | *(included above)* | `PASS_WITH_WARNINGS` |
| **Held-Out Test** *(isolated)* | `2,000` | `108` | `1,892` | **`1,890` (`99.89%`)** | **`2`** | `91` shards (`20.6 MB`) | `190 / 190` (`ff299b79...`) | `PASS_WITH_WARNINGS` |
| **Total** | **`17,278`** | **`154`** | **`17,124`** | **`17,068` (`99.67%`)** | **`56`** | `698` shards | All verified | Isolated |

- **Split isolation verified (`0` overlap):** `train∩val = 0`, `train∩test = 0`, `val∩test = 0` across `instance_id`, `canonical_repo` (repo & owner), `original_repo` (repo & owner), `canonical_owner`, `repo_family_id`, `source_url` (repo & owner), `issue_url`, `base_commit`, `statement_sha256`, `gt_patch_sha256`, and cross-field union owners. All 11 shared short repo names are distinct unrelated projects.
- **Train/Val package (`dataset_digest = c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`):** `1,504,762` candidate rows (`33,110` positive, `0.0225` ratio), `319` zero-positive cases, `2` gold files lost in 512-node cap, `54` documented exclusions (`24` `open-mercato` monorepo scale limit, `22` HTTP-404 repos, `5` backslash fixture paths, `2` `>512` protected anchors, `1` FTS surrogate Unicode). Details: [`reports/phase03/phase03c_final_acceptance.md`](reports/phase03/phase03c_final_acceptance.md), [`reports/phase03/phase03c_failure_report.md`](reports/phase03/phase03c_failure_report.md).
- **Held-Out Test package (private `data/phase03_test_release_OntoGraph_20K_graphs_v1/`):** `914` unique repos (`2.07` cases/repo), `912` `repo_family_id` clusters, generated in **`52.08 min`** (`36.33 cases/min`, adaptive `2–3` workers, max `1` heavy repo, `peak_system_ram=10.20 GiB`, `0 MB` swap, `0` network outages). All `13` final `sealed_unflushed` graphs reconciled into `shard_test_0090.manifest.json` (`0` leftover staging files). `0` gold files lost in 512-node cap. `2` failures retained as `0.0` misses: `marcoplaisier__quotepad-27` (upstream GitHub `HTTP 404`) and `meshery__meshery-14095` (hard `300s` watchdog timeout; earlier commit `meshery__meshery-3412` succeeded in `8.30s`). `1` expired `2021-06-14` presigned S3 URL hit flagged in upstream issue text (`nvidia__hpc-container-maker-378/metadata.json`)—keep release strictly private. Details: [`reports/phase03/test_release_acceptance.md`](reports/phase03/test_release_acceptance.md), [`reports/phase03/test_failure_report.md`](reports/phase03/test_failure_report.md).
- **Test composition (`n = 1,892`):** `Python` `685`, `TypeScript/TSX` `409`, `Other` `254`, `JavaScript/JSX` `208`, `Java` `125`, `PHP` `92`, `Rust` `61`, `Go` `58` · `multi_file=1,056` (`55.8%`), `cross_stack=96` (`5.1%`), `mixed_language=79` (`4.2%`), `has_explicit_gold_path=304` (`16.1%`) · `new_unseen_family=963`, `preserved_v10_test=929`.

---

## Training Results (Validation Split, `E2E n = 1,955`, Single Seed `seed=42`)

All five full model bundles match `dataset_digest = c48d1f6c...`, `schema_digest = 1347d8e6...`, `ontology_schema_hash = 9e4fbd6f...`, and `training_code_commit = ddcfaf36e4d2451731d166d799b989f1b950115d`. All 3 neural models share bit-identical `gnn_preprocessing.json` (`0021ca07d5310f67`). Smoke/incomplete directories (`lightgbm_lambdamart_s42_smoke`, `primary_typed_s42` [`val_denom=68`], empty `primary_typed_s42_smoke`) are excluded.

| Model | Architecture | Params / Trees | Best Ep/Iter | Artifact Size | Anchor Prot | Val E2E `nDCG@10` | Val `MRR` | Val `Hit@1` | Val `Hit@5` | Val `Hit@10` |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `weighted_bm25` | Baseline | — | — | — | n/a | `0.5557` | `0.5833` | `0.4399` | `0.7703` | `0.8578` |
| `graph_assisted_c1` | Deterministic floor (`C1`) | — | — | — | `True` (band) | `0.5562` | `0.5834` | `0.4399` | `0.7693` | `0.8588` |
| `lgb_default` | LightGBM LambdaMART | `2` trees | `2` | `11.1 KB` | `False` | `0.5896` | `0.6252` | `0.4931` | `0.8000` | `0.8788` |
| **`lgb_tuned`** | LightGBM LambdaMART | `366` trees | `366` | `976.5 KB` | `False` | `0.6229` | `0.6572` | **`0.5274`** | `0.8302` | `0.8916` |
| `mlp_control` | `FeatureOnlyMLPReranker` | `528,964` | `20` | `2.03 MiB` `.npz` | `True` | `0.6145` | `0.6468` | `0.5130` | `0.8246` | `0.8936` |
| **`compact_gnn`** | `RelGATv2Reranker` (`2L, H=64, 4h`) | `126,151` | `20` | **`511.6 KB`** `.npz` | `True` | **`0.6274`** | **`0.6573`** | `0.5228` | **`0.8379`** | **`0.9028`** |
| `primary_gnn` | `RelGATv2Reranker` (`3L, H=160, 4h`) | `1,070,088` | `18` | `4.11 MiB` `.npz` | `True` | `0.6182` | `0.6522` | `0.5207` | `0.8297` | `0.8972` |

*(Validation `graph_disabled_G` diagnostic: `compact_gnn` `0.6274 → 0.5965`, `primary_gnn` `0.6182 → 0.6042`. `0.00e+00` reload/checkpoint parity verified offline across `19` validation + `98` test cases.)*

---

## Held-Out Test Benchmarks (`E2E n = 1,892`, Frozen Protocol)

Protocol frozen prior to test generation and scoring: [`reports/phase03/test_evaluation_protocol.md`](reports/phase03/test_evaluation_protocol.md) (`SHA-256: 94cc6ef1...`). Zero retraining or test-based tuning. Both failed test cases are counted as `0.0` credit in all end-to-end metrics. Full machine-readable report: [`reports/phase03/test_final_evaluation.json`](reports/phase03/test_final_evaluation.json).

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

Because native policies differ (`LightGBM=False`, `neural=True`), we ran diagnostic matched checks without changing the primary native verdict:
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

### Why `lgb_tuned` Is the Provisional Default (and `compact_gnn` Is Optional)
Under the pre-registered native primary comparison, `compact_gnn − lgb_tuned` is **`+0.0065 [-0.0001, +0.0129]`** (crosses `0` by `0.0001`). We do not retroactively swap the primary rule to `hard_band_on` (`[+0.0003, +0.0130]`). Therefore, **`lgb_tuned`** (`976.5 KB`, `1.31 ms` p95, zero PyTorch dependency) ships as the provisional default learned ranker, **`compact_gnn`** (`511.6 KB`, `8.20 ms` p95, #1 on `nDCG@10`, `MRR`, `Hit@3/5/10`, beats `C1`/`mlp_control`/`primary_gnn`/`graph_disabled_G`/`edge_shuffled_diag`) is available as an optional graph reranker and top candidate for multi-seed Gate G3 reruns, and **`graph_assisted_c1`** remains the always-on deterministic floor.

---

## Explicit Limitations

1. **Single training seed (`seed=42`):** All 5 full models were trained once; Blueprint Gate G3 (`≥ 3` seeds) is **not** satisfied.
2. **Homogenized (untyped) GNN skipped:** **No claim is made that typed relations outperform untyped relations.**
3. **No retrained edge-shuffled control:** `graph_disabled_G` and `edge_shuffled_diag` are inference-time diagnostics only.
4. **Default LightGBM underfit:** `lgb_default` stopped at `best_iteration=2`.
5. **Anchor-protection asymmetry:** Native LightGBM bundles use `protect_direct_anchors=False`; neural bundles use `True` (matched diagnostic checks are reported separately above).
6. **Dataset provenance warnings:** `12,685` train/val and `1,892` test rows carry `license_commit_verified=False`; `1,216` test rows lack `source_url` and `1,888` lack `issue_url`. Inner shard `metadata.json` files retain local paths; `1` expired `2021-06-14` presigned S3 URL exists in upstream test issue text (`nvidia__hpc-container-maker-378`)—keep generated releases private.
7. **Model size target (`< 2 MB`):** Met by `lgb_default`, `lgb_tuned`, and `compact_gnn`; exceeded by `mlp_control` (`2.03 MiB`) and `primary_gnn` (`4.11 MiB`).
8. **Runtime skew vs Colab training:** `torch 2.14.1+cu130 → 2.16.0+cpu` and `lightgbm 4.6.0 → 4.7.0` (`0.00e+00` parity verified on real val & test cases).
9. **Language & scale coverage:** Deep AST extractors cover Python/JS/JSX/TS/TSX (`68.8%` of test); only `2` test cases reached `512` nodes.
10. **Colab notebook formatting:** `notebooks/*.ipynb` are preserved as executed/ready Colab references and carry minor Ruff style warnings (including intentional runtime import-check cells).

---

## Phase 4 — Read-Only Universal MCP Server (`mcp==2.4.0`, Spec `2026-07-28`)

OntoGraph exposes **7 focused read-only MCP tools** (`read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False`), all passing through Phase 4D `ontograph-pack-v1` budget packing (`balanced` default = `1,600` conservative `est_utf8_div3` tokens; zero duplication between `structured_content` and `content` on `2026-07-28`).

| Tool | Purpose |
| --- | --- |
| `get_codebase_context` | Compact architecture overview (languages, manifest-verified frameworks, entry points, modules, routes, boundaries) |
| `get_task_context` | Task-aware relevant files, symbols, integration points, dependencies & tests (zero ML imports on non-bug tasks) |
| `locate_bug` | Diagnostic distillation + lazy `fast`/`graph`/`light` ranking with explicit `deg`/`ranker` fallback reporting |
| `find_symbol` | Exact/partial symbol definitions with explicit ambiguity metadata |
| `trace_dependencies` | Bounded cycle-safe `trace` (neighborhood) or `impact` (incoming blast radius & related tests) |
| `expand_context` | Progressive expansion of opaque TTL/workspace/snapshot/principal-bound handles |
| `get_index_status` | Readiness, freshness, revision, coverage, and available inference modes (`caps.modes`) |

- **Transports:** `stdio` (default, zero open ports) and loopback `streamable-http` (`127.0.0.1:8765/mcp`; non-loopback refused without `--allow-non-loopback --tls-terminated` + OAuth/JWT RS/ES config).
- **Docs & guides:** [`docs/mcp/README.md`](docs/mcp/README.md) (compatibility matrix), [`docs/mcp/clients.md`](docs/mcp/clients.md) (setup guides), [`docs/mcp/AGENT_INSTRUCTIONS.md`](docs/mcp/AGENT_INSTRUCTIONS.md) (optional `AGENTS.md` snippet), [`docs/contracts/phase04e_mcp.md`](docs/contracts/phase04e_mcp.md), [`docs/contracts/phase04f_production_hardening.md`](docs/contracts/phase04f_production_hardening.md), [`docs/contracts/phase04g_release.md`](docs/contracts/phase04g_release.md), [`docs/release/model_provenance.md`](docs/release/model_provenance.md), and [`docs/release/release_notes_v0.1.0.md`](docs/release/release_notes_v0.1.0.md).

---

## Installation & Quick Start

Requires Git, Python `3.11+` (`3.12` tested on Linux; WSL recommended on Windows), and [`uv`](https://docs.astral.sh/uv/) (or `pip` / `pipx`).

```bash
# Development checkout (core + MCP server, zero GPU / PyTorch / LightGBM required)
git clone https://github.com/itslokeshx/OntoGraph.git OntoGraph
cd OntoGraph
uv sync --locked --python 3.12 --extra dev --extra mcp
uv run --locked --extra dev --extra mcp ontograph doctor --mcp --model-dir artifacts/models

# First-run MCP workflow
ontograph index /path/to/repo
ontograph mcp-config --client vscode --workspace /path/to/repo
ontograph serve --workspace /path/to/repo --transport stdio
```

- **Local wheel / `uvx` / `pipx` (not yet published to PyPI):** build via `uv build`, then install `dist/ontograph-0.1.0rc1-py3-none-any.whl[mcp]` with `pip`, `pipx`, or `uvx --from`.
- **Zero `.env`, API key, GPU, or external LLM call required.** Learned bug-localization bundles live outside the lean wheel (`docs/release/model_provenance.md`). Verified installed-wheel `light`, `fast`, and `graph` modes with `lightgbm==4.7.0`, `torch==2.16.0+cpu`, `safetensors==0.8.0`, and `artifacts/models/` (`degraded=False`).

### Key Implemented CLI Commands

```bash
ontograph doctor --mcp --model-dir artifacts/models --json      # runtime, SDK, bundles & hints
ontograph index <repo>                                          # build / incremental sync
ontograph stats <repo> --budget minimal                         # bounded index status
ontograph context <repo> --budget balanced --json               # architecture overview
ontograph task-context <repo> --query "<task>" --budget 1600    # task-aware context
ontograph find-symbol <repo> --symbol <name> --json             # symbol lookup
ontograph trace <repo> --symbol <name> --depth 2 --json         # dependency trace
ontograph impact <repo> --target <path> --json                  # incoming blast radius
ontograph locate <repo> --query "<bug>" --log-stdin --mode fast # fast|graph|light localization
ontograph mcp-config --client opencode --workspace <repo>       # safe snippet generator (13 clients)
ontograph serve --workspace <repo> --transport stdio            # default local MCP server
```

*(Also available: `watch`, `search`, `symbol`, `neighbors`, `audit`, `verify-source`, `sample-edges`, `handcheck`, `storage`, `export`, `retrieve`, `retrieve-page`, `retrieve-broaden`, `retrieve-eval`.)*

### Troubleshooting & Contributing
- Run `ontograph doctor --mcp --workspace <repo> --model-dir artifacts/models` for actionable setup hints.
- If `ontograph serve` reports missing index, run `ontograph index <repo>` first (read-only afterward).
- If `locate_bug` shows `deg: true`, check optional `lightgbm`/`torch` packages and bundle SHA-256 checksums.
- Contributions: work on a feature branch, run `ruff check`, `mypy src/ontograph`, `pytest -q`, and preserve frozen Phase 1–3 digests.

### License & Artifact Provenance
- **License:** **MIT License** ([`LICENSE`](LICENSE)) for OntoGraph source code. Core/MCP dependencies are permissive; `Corpus/` and `data/phase03*` remain private and trained weights stay outside the wheel pending upstream dataset-license review — see [`docs/release/licensing_review.md`](docs/release/licensing_review.md).
- **Model & Dataset Provenance:** [`docs/release/model_provenance.md`](docs/release/model_provenance.md).

### Phase 3 Operations & Evaluation Commands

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

## Validation Gates (`G1`–`G5`) & Roadmap

| Gate | Phase | Criteria | Status |
| --- | --- | --- | --- |
| **G1** | Phase 1 — Indexer & Graph Store | Inventory, CAS recovery, incremental equivalence, crash safety, `≥95%` sampled edge precision | Complete ([`reports/phase01/`](reports/phase01/)) |
| **G2** | Phase 2 — Diagnostic Retrieval | Protected-anchor retention, `≥90%` any-gold dev coverage, `50K`-line log distill `≤1.5s`, frozen config | Complete ([`reports/phase02/`](reports/phase02/)) |
| **G3** | Phase 3 — Ranking & Holdout | Zero leakage, `≥3` seeds, `.npz` parity `≤1e-5`, paired CI over `C4`/MLP/controls | **Partial (single seed `seed=42` complete; multi-seed & homogenized control pending)** |
| **G4** | Phase 4 — MCP Server | Read-only MCP tools, cancel/timeout, budget, byte-fidelity, workspace jail, conformance, 50K scale | **`PASS_WITH_WARNINGS`** *(local Linux complete; remote OAuth IdP & Windows/macOS CI unverified; [`reports/phase04/`](reports/phase04/))* |
| **G5** | Phase 5 — Paired Agent Eval | Non-inferior fix rate (`LCB_0.95 > -3 pp`), end-to-end token/cost savings, release candidate | **Upcoming** |

### Roadmap
- [x] **Phase 1:** Indexer, SQLite/FTS5, Tree-sitter AST extractors (`JS/JSX/TS/TSX/Python`), typed resolver, `OGCSR v1`, atomic snapshots (**G1**).
- [x] **Phase 2:** Streaming log distiller, query compaction, Lanes A–D retrieval, frozen `features-v1` schema (**G2**).
- [x] **Phase 3B/3C:** Preflight, 99-case pilot, and `15,178 / 15,232` train/val graph release (`PASS_WITH_WARNINGS`).
- [x] **Phase 3D–3F (single seed):** Training infrastructure, Colab notebooks, 5 verified full model bundles (`seed=42`), isolated held-out test release (`1,890 / 1,892`), and frozen test evaluation.
- [ ] **Phase 3 (multi-seed follow-up, optional):** `≥ 3` seeds for `compact_gnn` vs `lgb_tuned`, retrained edge-shuffled control, and optional homogenized GNN ablation to close **G3**.
- [x] **Phase 4A–4G (branch `phase4`, `v0.1.0-rc1`):** Local CPU inference, diagnostic distillation, general codebase intelligence, `ontograph-pack-v1` budget packing, universal read-only MCP server (`mcp==2.4.0`, `stdio` + loopback `streamable-http`, `32/32` applicable conformance checks), security audit, `50,000`-file scaling, clean wheel/`uvx`/`pipx` install verification, and release docs (**G4 `PASS_WITH_WARNINGS`**).
- [ ] **Phase 5 (upcoming):** Full paired agent benchmark, regression checks, release candidate (**G5**).

---

## Repository Layout

```text
OntoGraph/
├── pyproject.toml                   # Package metadata; lean runtime + [dev] / [grammars] extras
├── uv.lock                          # Locked dependencies
├── .gitignore                       # Excludes Corpus/, data/, artifacts/, caches, checkpoints & secrets
├── src/ontograph/
│   ├── api.py, cli.py, config.py, errors.py, snapshots.py, workspace.py
│   ├── extractors/                  # Tree-sitter parsers (JS/JSX/TS/TSX/Python)
│   ├── graph/                       # 6-node / 18-edge ontology & OGCSR v1 binary graph
│   ├── index/                       # Inventory, incremental sync, delta, watcher
│   ├── inference/                   # Phase 4A local CPU inference (fast|graph|light, safe loaders)
│   ├── resolve/                     # Scope/binding/route/data edge resolution
│   ├── retrieval/                   # Lanes A–D, diagnostics, compaction, features-v1, projection
│   ├── storage/                     # SQLite WAL + FTS5, SHA-256 CAS
│   └── training/                    # Shared loader, preprocessor, losses, LightGBM & sparse Rel-GATv2
├── configs/phase03/                 # YAML training configs & Colab requirements
├── notebooks/                       # Colab generation & training notebooks (01–03)
├── scripts/
│   ├── phase03_resilience.py        # Shared network, thermal, swap, power & atomic helpers
│   ├── build_phase03_eligibility_manifest.py
│   ├── prepare_phase03_graphs.py, run_phase03_batch.py
│   ├── phase03_ctl.py, phase03_test_ctl.py
│   ├── finalize_phase03_full.py, accept_and_package_phase03c.py
│   ├── accept_and_package_phase03_test.py, evaluate_phase03_test.py
│   └── generate_phase01_reports.py, run_*.py, recover_pilot_to_full.py  # historical reproducibility
├── eval/, benchmarks/               # Evaluation & benchmark harnesses
├── docs/                            # Binding spec, earlier drafts, ADRs, contracts & threat model
├── reports/
│   ├── phase01/, phase02/           # G1/G2 validation receipts
│   └── phase03/                     # Preflight, pilot, 3C acceptance, frozen protocol & test eval
├── tests/                           # Unit, integration, property, regression, security & phase02/03 tests
├── Corpus/                          # Frozen OntoGraph-20K-v1.1 corpus (gitignored)
├── data/                            # Train/val & isolated test graph releases (gitignored)
└── artifacts/                       # Trained model bundles & checkpoints (gitignored; see note below)
```

*Note: `artifacts/` (`~155 MB`) is now excluded in `.gitignore`, though files previously committed in `208c6fc` remain tracked in Git history until explicitly untracked.*
