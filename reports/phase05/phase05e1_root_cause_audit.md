# Phase 5E.1 Root Cause Audit: Titan Polyglot Vague-Query Failure

Date: `2026-12-23`
Diagnostic repository (development diagnostic only, **not** held-out): `/home/loki/Desktop/testing/ontograph_500k_suite/titan-polyglot` (`165,000` indexed files, snapshot `gen:1:7dc8aec0f42f`)
Original vague query: `"Some requests are silently routed incorrectly even though the input appears valid."`
Target file: `java/src/main/java/io/titan/TenantRouter.java` (`if (regionHeader == "eu-west")`)

## 1. Real Manual Session Exports Audited

All four local session exports were found and parsed directly from `/home/loki/Desktop/`:

| File | Session ID | Fresh In | Total In | Output | Span (s) | First `TenantRouter.java` Source | `NO_MATCH` Count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `silent-misrouting-of-valid-requests-without1.json` | `ses_d5e380db1ffdLQDkhs8Ajxj0wX` | `68,201` | `544,361` | `2,577` | `91.156` | `28.721s` (`shell`) | `0` |
| `silently-misrouted-requestswithout2.json` | (parsed from file) | `67,347` | `644,627` | `2,078` | `78.529` | `18.008s` (`read`) | `0` |
| `ontograph-mcp-silent-misrouting.json` | (parsed from file) | `24,498` | `186,546` | `3,022` | `99.862` | `40.705s` (`read`) | `2` |
| `ontograph-mcp-request-misrouting-2.json` | (parsed from file) | `34,063` | `328,207` | `3,845` | `169.760` | `90.727s` (`read`) | `4` |

*(Minor differences vs user-reported token/time figures reflect client envelope metadata vs message-level `tokens`/`time` sums; exact parser totals are shown above.)*

Key trace events verified:
- `ontograph-mcp-request-misrouting-2.json` at `t=5.45s`: `locate_bug({ query: "requests silently routed incorrectly even though input appears valid routing misrouted wrong route" })` returned **`st: "NO_MATCH"`**.
- `ontograph-mcp-silent-misrouting.json` at `t=14.238s` and `ontograph-mcp-request-misrouting-2.json` at `t=32.099s`: the agent pasted `logs/titan_rust_panic.log` alongside the silent-routing symptom query, producing a verified `stack_frame` anchor (`rust/src/frame_decoder.rs:2`, `pool=1`, `ev_str="strong"`) with zero warning that the symptom query had `0` overlap with the Rust panic file.
- `ontograph-mcp-silent-misrouting.json` at `t=28.276s`: `find_symbol({ symbol: "decode_frame_len" })` returned `NO_MATCH` (Rust is Level C lexical-only, zero AST symbol nodes).
- `ontograph-mcp-request-misrouting-2.json` at `t=55.377s`: `get_task_context` returned `st: "NO_MATCH"` alongside confusing `paths: ["go.mod"]`, `cfg: [0]`.
- `ontograph-mcp-silent-misrouting.json` at `t=49.615s`: `find_symbol({ query: "TenantRouter" })` succeeded only via `partial` substring match against the `FILE` node (`line=[0, 0]`).

## 2. Stage-by-Stage Replay of Original Vague Query (BEFORE Fixes)

| Stage | Input / Output | `TenantRouter.java` Present? | Notes |
| --- | --- | --- | --- |
| 1. Input compaction | `was_compacted=False` (79 chars) | n/a | Short query, untouched |
| 2. Tokenization | `('requests', 'silently', 'routed', 'incorrectly', 'though', 'input', 'appears', 'valid')` | n/a | `though` not in `_STOPWORDS` |
| 3. Morph expansion | `requests->request`, `appears->appear`; `routed`, `silently`, `incorrectly` unchanged | n/a | Plural-only rules; no `-ed`/`-ing`/`-er`/`-ly` |
| 4. FTS5 expression | `"requests" OR "request" OR "silently" OR "routed" OR "incorrectly" OR "though" OR "input" OR "appears" OR "appear" OR "valid"` | No | Every single term has `0` hits in all `165,000` files |
| 5. BM25 retrieval | `hits=0`, `exhausted=True`, `257.7ms` cold / `0.25ms` warm | No | Zero matches |
| 6. Auto-broaden / recovery | Skipped (`should_auto_broaden` returned `(False, None)` because `fts_exhausted=True`) | No | Blocked all `pool=0` recovery |
| 7–9. Graph / Projection / Features | Not reached (`pool=0`) | No | Empty pool |
| 10. Ranking (`light`/`fast`/`graph`) | `NO_MATCH` (`pool=0`); `fast` spent `174.19ms` cold-loading LightGBM, `graph` spent `1,304.72ms` cold-loading PyTorch/GNN | No | Pure wasted cold-load latency |
| 11–12. Evidence / Packing | `NO_MATCH`, `degraded=('no_matching_files',)` | No | Did not warn `NO_MATCH != no defect` |

### Per-Term Corpus Hits in `titan-polyglot` (`165,000` files)
- `0` hits: `requests`, `request`, `silently`, `silent`, `routed`, `route`, `routing`, `misrouted`, `wrong`, `incorrectly`, `incorrect`, `though`, `input`, `appears`, `appear`, `valid`, `region`, `header`
- `2` hits: `router` (`go.mod`, `java/src/main/java/io/titan/TenantRouter.java`)
- `1` hit: `tenant`, `tenantrouter`, `cluster` (all `TenantRouter.java`), `verifysignature`, `ring_buffer`
- `2` hits: `decode_frame_len`, `frame_decoder`
- Inside `TenantRouter.java`: `"resolve"` = `0` hits, `"region"` = `0` hits, `"header"` = `0` hits, `"resolveCluster"` = `1`, `"regionHeader"` = `1` (because `fts_docs.identifiers` and `fts_docs.literals` are `''` and raw `body` keeps unsplit CamelCase tokens under SQLite FTS5 `unicode61`).
- Prefix `"rout"*`: **`2` hits total** (`go.mod`, `TenantRouter.java`).

## 3. Controlled 5-Ranker Ablation

### Experiment A: Full Pipeline (BEFORE Fixes)

| Query | Mode | Ranker | Status | Pool | `TenantRouter` Rank | Ranker ms | Total ms |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `Q_ORIG` | `light` / `fast` / `graph` | `light_c1` / `lgb_tuned` / `compact_gnn` | `NO_MATCH` | `0` | `None` | `0.02` / `174.19` / `1304.72` | `425.96` / `376.84` / `1532.31` |
| `Q_RUN2` | `light` / `fast` / `graph` | `light_c1` / `lgb_tuned` / `compact_gnn` | `NO_MATCH` | `0` | `None` | `0.04` / `0.03` / `0.03` | `209.39` / `222.26` / `209.38` |
| `Q_PRECISE` | `light` / `fast` / `graph` | `light_c1` / `lgb_tuned` / `compact_gnn` | `OK` | `2` | **`1`** | `0.07` / `0.73` / `2.73` | `232.22` / `215.94` / `201.76` |

### Experiment B: Fixed Candidate Pools (Same Pool Passed to All 5 Rankers)

On `Q_MIX_NON_ANCHORED_POOL` (`"router header signature frame ring service component"`, `pool_n=500`, `proj_nodes=467`, `proj_edges=19`, zero explicit anchors):

| Ranker | `TenantRouter.java` Rank | Inference ms | Notes |
| --- | --- | --- | --- |
| `weighted_bm25` (slot 0) | `4` | `0.00` | Lexical tie below PHP/Rust/C++ |
| `c1_det` | `4` | `0.00` | Deterministic baseline |
| `lgb_tuned` | `3` | `3.64` | Improved over C1 |
| `compact_gnn` | **`2`** | `18.08` | Best overall ranker on mixed pool |
| `compact_gnn_no_graph` | **`2`** | `3.36` | `max_graph_delta=0.0026` (sparse Level C edges) |

On `Q_PRECISE_NATURAL` (`pool_n=2`, `proj_edges=0`) and `Q_PRECISE_7FILE_POOL` (`pool_n=7`, `proj_edges=1`), **all 5 rankers** ranked `TenantRouter.java` **#1** (`max_graph_delta=0.0000`).

**Verdict:** The Compact GNN weights are **not** the cause of the Titan miss. The miss occurred entirely upstream in lexical/morphological normalization, zero-pool recovery, and Level C FTS/AST indexing.

## 4. Polyglot Extraction Audit (`titan-polyglot` + Installed Grammars)

| Language | Installed Tree-sitter Grammar | Registry Level | `titan-polyglot` Files | `parse_status` | Symbol Nodes | Static Edges | FTS `identifiers`/`literals` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Python | `tree-sitter-python@0.25.0` | A | `0` | — | — | — | Populated |
| JavaScript/JSX | `tree-sitter-javascript@0.25.0` | A | `0` | — | — | — | Populated |
| TypeScript/TSX | `tree-sitter-typescript@0.23.2` | A | `27,498` | `PARSED` | `27,498` | `192,498` (fam 0) | Populated |
| Java | **None** | C | `27,499` | `SKIPPED` | `0` | `0` | Empty (`''`) |
| Go | **None** | C | `27,498` | `SKIPPED` | `0` | `0` | Empty (`''`) |
| Rust | **None** | C | `27,499` | `SKIPPED` | `0` | `0` | Empty (`''`) |
| C++ | **None** | C | `27,499` | `SKIPPED` | `0` | `0` | Empty (`''`) |
| PHP | **None** | C | `27,499` | `SKIPPED` | `0` | `0` | Empty (`''`) |

`TenantRouter.java` is indexed as a single `FILE` node (`node_id=82503`, `kind=1`, `parse_status='SKIPPED'`, `edges=[]`). Checking `java/src/main/java/io/titan/g000/` confirmed zero callers of `TenantRouter`/`resolveCluster` in the synthetic fixture (though Level C would also miss static callers if any existed). Adding tree-sitter grammars for Java, Go, Rust, C++, and PHP requires 5 new runtime dependencies and 5 AST extractors, so it is proposed as a separate **Phase 5F** rather than destabilizing Phase 5E.1.

## 5. Semantic Feature Slots Audit (`16..21`)

- In `src/ontograph/training/schema.py`, `DISABLED_FEATURE_INDICES = (16, 17, 18, 19, 20, 21, 39)` explicitly zeros `sem_t1_score`, `sem_t1_recip_rank`, `sem_t1_available`, `sem_t2_score`, `sem_t2_recip_rank`, and `sem_t2_available`.
- `src/ontograph/retrieval/semantic.py` already provides an isolated optional `EncoderAdapter` / `SemanticVectorCache` / `DisabledAdapter` interface (zero ML imports on default Tier 0), noting unconfigured model IDs `blink-code-16M-int8` and `bge-small-en-v1.5`. No real semantic encoder is currently installed or active.
- On our independent 40-query polyglot dev suite, **6/40 (`15%`)** queries still missed after morphological + Level C subtoken fixes — **every single one** is a zero-lexical-overlap paraphrase (e.g., `"unsynchronized shared balance lookup and decrement causes race"` vs `TokenLedger.Take` using `quotas`; `"non-constant-time equality allows magic hash validation bypass"` vs `TokenMatcher.verifyDigest`).
- **Recommendation (no model installed or downloaded in Phase 5E.1):** Evaluate lightweight local CPU embeddings strictly as an **independent candidate-generation channel** (leaving frozen slots `16..21` zero until a separate retraining & compatibility study):
  - Candidate: `bge-small-en-v1.5` (INT8/ONNX, ~33–133 MB disk, Apache-2.0, CPU-only, 384-dim vectors) or a compact code-aware encoder with verified license.
  - Estimated storage for `165,000` files × `384` float32 dims = `~253 MB` raw (`~63 MB` uint8/int8 quantized) plus batched cold-embed compute cost (minutes on i5-1135G7 CPU; fast incremental per-file updates via content-addressed `SemanticVectorCache`).
  - Do **not** activate frozen GNN slots `16..21` without separate retraining and held-out validation.
