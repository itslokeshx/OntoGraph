# OntoGraph — Complete Dataset, Training & Model Documentation

Technical reference for OntoGraph v1's **`OntoGraph-20K` v1.1** open corpus, pre-fix dependency graph generation (`OntoGraph-20K-Graphs v1`), frozen `features-v1` schema, `compact_gnn` (`Rel-GATv2`) training workflow, held-out evaluation (`n = 1,892`), and provenance guarantees.

- **Open dataset (Hugging Face):** [itslokeshx/OntoGraph-20K](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K) (revision `1438dd5`, `97.5 MB` Parquet, `15,278` hosted train+validation rows)
- **Frozen Phase 3 receipts:** [`reports/phase03/phase03c_final_acceptance.md`](../reports/phase03/phase03c_final_acceptance.md) · [`reports/phase03/phase03c_schema.md`](../reports/phase03/phase03c_schema.md) · [`reports/phase03/test_final_evaluation.md`](../reports/phase03/test_final_evaluation.md)
- **Provenance & licensing:** [`docs/release/model_provenance.md`](release/model_provenance.md) · [`docs/release/licensing_review.md`](release/licensing_review.md)

---

## 1. Research Objective

OntoGraph combines lexical information retrieval, static AST and call-graph analysis, an ontology-based dependency graph (`OGCSR v1`), and a sparse relational Graph Neural Network (`Rel-GATv2`) to improve repository-level bug localization and context delivery for AI coding agents.

Rather than relying on bulk cloud text embeddings or generating code directly, OntoGraph frames machine learning strictly as **candidate-file reranking** over bounded static subgraphs. The MCP context compiler then delivers the ranked source-code evidence to the coding agent under strict inline token budgets (`<= 9,800 B` Markdown).

---

## 2. Open Dataset — `OntoGraph-20K` (v1.1)

| Property | Value |
| --- | --- |
| **Dataset name / version** | `OntoGraph-20K` (`v1.1`) |
| **Hosting platform** | [Hugging Face (`itslokeshx/OntoGraph-20K`)](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K) |
| **Uploaded revision** | `1438dd5` (`97.5 MB` hosted Apache Parquet, `52` columns) |
| **Original collection target** | `20,000` bug instances |
| **Finalized research corpus** | `17,278` bug instances (`4,724` unique repos · `4,715` repo families · `3,822` canonical owners) |
| **Hosted on Hugging Face** | `15,278` rows (`13,278` train + `2,000` validation) |
| **Internal held-out test split** | `2,000` rows (`954` repos, isolated offline — not hosted) |

> **Naming note:** `OntoGraph-20K` is the dataset's name and original collection target. After deduplication, commit verification, contamination filtering, and split isolation, the finalized research corpus contains **`17,278`** bug instances (`15,278` hosted train+validation rows plus `2,000` isolated held-out test rows).

### Original Data Sources

`OntoGraph-20K` aggregates, filters, and normalizes nine real-world software-engineering sources so evaluation is not restricted to Python-only benchmarks:

- `SWE-rebench v1`, `SWE-rebench v2`, `SWE-rebench v2.1`, and `SWE-rebench v2 PRs`
- `Multi-SWE-RL` and `Multi-SWE-RL Verified`
- `Logics-SWE-Env-2.5K`
- `BugsJS` (JavaScript bug instances)
- GitHub full-stack mining (multi-layer application bug fixes)

Filtering included repository canonicalization, rename/fork-family resolution, base-commit verification, duplicate issue and patch detection, language balancing, framework classification, ground-truth file extraction, benchmark contamination checks (`131` excluded repositories / `120` owners), repository-owner split isolation, and license/provenance tracking.

---

## 3. Dataset Splits & Language / Framework Coverage

### Corpus Splits

| Split | Original Rows | Unique Repositories | Hosted on HF | Share |
| --- | ---: | ---: | --- | ---: |
| **Training** | `13,278` | `2,802` | Yes (`train.parquet`, `75.6 MB`) | `76.85%` |
| **Validation** | `2,000` | `968` | Yes (`validation.parquet`, `13.6 MB`) | `11.58%` |
| **Held-out Test** | `2,000` | `954` | No (isolated offline) | `11.57%` |
| **Total** | **`17,278`** | **`4,724`** | **`15,278` hosted** | — |

An additional `100`-instance infrastructure pilot (`pilot_100.parquet`, `809 KB`: `80` train + `20` validation across `100` unique repos, `0` held-out test rows) was created for pipeline verification; it is a subset rather than an independent split.

### Programming-Language Distribution

| Language | Train | Validation | Test | Total |
| --- | ---: | ---: | ---: | ---: |
| **TypeScript / TSX** | `4,574` | `435` | `443` | `5,452` |
| **Python** | `3,147` | `733` | `720` | `4,600` |
| **JavaScript / JSX** | `2,822` | `191` | `213` | `3,226` |
| **Java** | `542` | `132` | `126` | `800` |
| **PHP** | `411` | `97` | `92` | `600` |
| **Go** | `273` | `64` | `63` | `400` |
| **Rust** | `273` | `64` | `63` | `400` |
| **Other languages** | `1,236` | `284` | `280` | `1,800` |
| **Total** | **`13,278`** | **`2,000`** | **`2,000`** | **`17,278`** |

Roughly `50.2%` of the corpus is JavaScript/TypeScript. Application-oriented repositories represent `29.92%` of the corpus (below the initial `40%` collection target).

### Framework Coverage (`reports/phase03/phase03c_quality_metrics.json`)

The `15,178` generated train+validation graphs span `30` tracked frameworks and ecosystems, led by:
`React` (`1,816`), `Node.js` (`1,086`), `Express` (`849`), `PostgreSQL` (`673`), `TailwindCSS` (`605`), `Zod` (`579`), `Vue` (`492`), `Redis` (`382`), `WebSocket (ws)` (`338`), `gRPC` (`333`), `MySQL` (`295`), `SQLite` (`280`), `Svelte` (`278`), `Next.js` (`278`), `Pydantic` (`243`), `Electron` (`219`), `Nuxt` (`211`), `MongoDB` (`194`), `Redux` (`190`), `React Native` (`139`), `Gorilla Mux` (`132`), `Laravel` (`130`), `SQLAlchemy` (`127`), `WebSocket (gorilla)` (`120`), `Fastify` (`120`), `Spring` (`118`), `aiohttp` (`110`), `Vuex` (`110`), `Socket.IO` (`109`), and `SvelteKit` (`108`).

### Key Schema Fields (`52` Columns)

Core fields include `instance_id`, `canonical_repo`, `original_repo`, `canonical_owner`, `repo_family_id`, `base_commit`, `problem_statement`, `gt_patch`, `gt_has_test_patch`, `source_url`, `issue_url`, `statement_origin`, `license_commit_verified`, `statement_sha256`, and `gt_patch_sha256`. Inspect the released Parquet files directly for the full 52-column definition.

---

## 4. Leakage Prevention & Known Preflight Caveats

- Repositories are checked out strictly at their pre-fix `base_commit`; ground-truth patches (`gt_patch`) are applied **post-hoc** after candidate retrieval for supervision and scoring only.
- Canonical repository owners, `repo_family_id` groups, commits, statement hashes, and patch hashes are isolated across splits (`0` train/val/test overlap under the implemented split protocol).
- Held-out test shards are blocked from training loaders; feature standardization is fitted exclusively on training graphs.
- **Known caveats from the frozen preflight audit:** Historical owner overlaps existed across distinct repository families, one validation/test fork-parent ownership relationship was noted, and one training issue contained a user-posted diff snippet (not the ground-truth patch). Claims are therefore scoped strictly to zero canonical-owner and `repo_family_id` overlap under the split protocol.

---

## 5. Pre-Fix Graph Generation (`OntoGraph-20K-Graphs v1`)

Each eligible bug instance is checked out at `base_commit`, indexed offline into SQLite/FTS5 + `OGCSR v1`, queried deterministically with `problem_statement`, projected into a bounded subgraph (`<= 512` nodes, `<= 8,192` directional edges), and serialized into pickle-free `.npz` + JSON `.tar.gz` shards (`198.83 MB` train+val release).

| Split | Original Rows | Eligible | Generated Graphs | Unresolved / Failed | Rate |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Train** | `13,278` | `13,277` | `13,227` | `50` | `99.62%` |
| **Validation** | `2,000` | `1,955` | `1,951` | `4` | `99.80%` |
| **Train + Val Release** | `15,278` | `15,232` | **`15,178`** | `54` | **`99.65%`** |
| **Isolated Held-Out Test** | `2,000` | `1,892` | `1,890` | `2` *(scored `0.0`)* | `99.89%` |
| **Total** | **`17,278`** | **`17,124`** | **`17,068`** | `56` | **`99.67%`** |

- **Integrity checks (`reports/phase03/phase03c_final_acceptance.md`):** `0` bad shards, `0` duplicate IDs, `0` audit errors, `0` train-val overlap (ID / owner / family), and `0` secret token hits.
- **Excluded eligible train+val failures (`54`):** `22` upstream HTTP 404, `20` 31K scale limit, `5` fixture backslash paths, `4` 300s monorepo watchdogs, `2` protected-anchor cap overflows, `1` surrogate unicode fixture.

### Scale of the Generated ML Training Dataset (Train + Validation)

| Metric | Value |
| --- | ---: |
| Valid train + validation graphs | `15,178` (`607` shards, `451.8 MB` mmap cache) |
| Training candidate-file rows | `1,360,688` |
| Validation candidate-file rows | `144,074` |
| **Total candidate-file rows** | **`1,504,762`** |
| Positive candidate labels | `33,110` (`319` zero-positive cases) |
| Total projected graph nodes | `3,514,960` |
| Total directional graph edges | `11,767,462` |
| Isolated held-out test shards | `91` (`20.6 MB`, `912` repo-family clusters) |

---

## 6. Ontology & Frozen 40-Slot Feature Schema (`features-v1`)

- **Canonical `6 / 9 / 18` ontology** (`SHA-256: 9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc`):
  - `6` node kinds: `PACKAGE`, `FILE`, `SYMBOL`, `ROUTE`, `DATA_ENTITY`, `UNRESOLVED`.
  - `9` forward relation families (`0..8`): `CONTAINS`, `IMPORTS`, `CALLS`, `INHERITS`, `UI_LINK`, `HTTP_LINK`, `ACCESSES_DATA`, `TESTS`, `CO_CHANGE` (disabled in v1).
  - `9` reverse edges (`9..17` = `family + 9`), yielding `18` directional relation types.
- **Frozen `features-v1`** (`FEATURE_DIM = 40`, `SHA-256: 1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`):
  - `0–7` (`8` active): BM25 lexical relevance, reciprocal rank, top-1 margin, field hits (`path`/`ident`/`literal`/`body`), query term coverage.
  - `8–15` (`8` active): Exact anchors, stack frames, explicit paths, symbols, routes, literals, ambiguity, log frame count.
  - `16–21` (`6` inactive / constant `0.0` in v1): Optional semantic embedding placeholders (`sem_t1_*`, `sem_t2_*`).
  - `22–31` (`10` active): Graph projection membership, discovery flag, inverse hop, dampened score, log degrees, relation touches.
  - `32–38` (`7` active): Log file size, parse status flags, test/doc/vendor indicators, candidate channel count.
  - `39` (`1` inactive / constant `0.0` in v1): `cochange_prebase_score`.

LightGBM consumes raw `40`-dim features; neural models (`compact_gnn`, `primary_gnn`, `mlp_control`) apply train-only standardization (preserving binary flags and inactive slots, clipped to `[-6, +6]`).

---

## 7. Model Architectures & Training Configuration

| Parameter | `compact_gnn` *(default)* | `primary_gnn` | `mlp_control` | `lgb_tuned` *(optional fast)* |
| --- | ---: | ---: | ---: | ---: |
| **Architecture** | Sparse `Rel-GATv2` | Sparse `Rel-GATv2` | Feature-only residual MLP | LambdaMART (`366` trees) |
| **Hidden dim / Layers / Heads** | `64` / `2` / `4` | `160` / `3` / `4` | `192` / `3` / — | — |
| **Trainable parameters** | `126,151` | `1,070,088` | `528,964` | `366` trees |
| **Deployable weight size** | `511.6 KB` (`.npz`: `523,908 B`) | `4.11 MiB` | `2.03 MiB` | `976.5 KB` (`999,910 B`) |
| **Graph message passing** | Yes (`18` typed relations) | Yes (`18` typed relations) | No (control) | No (tabular) |

- **Neural training setup:** PyTorch on NVIDIA T4 (Google Colab), AdamW (`lr = 1e-3`, `weight_decay = 1e-4`), warmup (`2` epochs) + cosine decay, max `50` epochs (early-stopping patience `8`; `compact_gnn` best checkpoint at **epoch 20**), dropout `0.15`, attention dropout `0.10`, gradient clipping `1.0`, dynamic batching (`<= 32` graphs, `<= 12,288` nodes, `<= 98,304` edges), FP16 AMP, random seed `42`.
- **Composite ranking objective:**

$$L = L_{\text{listwise}} + 0.2\,L_{\text{pairwise}} + 0.005\,L_{\text{residual}}$$

  Combines listwise cross-entropy, pairwise hard-negative margin loss (`margin = 0.2`, up to `16` hard negatives), and residual regularization anchoring the gated residual head (`C1 + bounded learned correction`).
- **Production deployment:** Default `--bug-mode auto` selects `compact_gnn` (Pure-NumPy float32, `max_abs_diff = 2.44e-6` vs PyTorch, `10.54 ms` cold init, `torch_imported = false`) → `lgb_tuned` → `light_c1`.

---

## 8. Frozen Held-Out Test Evaluation (`n = 1,892`, Seed `42`, UTC `2026-12-22`)

Source: [`reports/phase03/test_final_evaluation.md`](../reports/phase03/test_final_evaluation.md) (`1,890` succeeded, `2` failures scored `0.0`, `912` `repo_family_id` clusters).

| System | E2E `nDCG@10` | `MRR` | `Hit@1` | `Hit@3` | `Hit@5` | `Hit@10` | `Recall@10` | Frozen CPU p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `weighted_bm25` | `0.5487` | `0.5720` | `0.4228` | `0.6702` | `0.7574` | `0.8462` | `0.7057` | — |
| `graph_assisted_c1` (`light`) | `0.5490` | `0.5717` | `0.4218` | `0.6707` | `0.7579` | `0.8462` | `0.7070` | — |
| `lgb_default` | `0.5788` | `0.6062` | `0.4757` | `0.6882` | `0.7733` | `0.8584` | `0.7244` | `0.13 ms` |
| `lgb_tuned` (`fast`) | `0.6051` | `0.6327` | **`0.4989`** | `0.7236` | `0.8013` | `0.8774` | `0.7468` | `1.31 ms` |
| `mlp_control` | `0.6013` | `0.6262` | `0.4873` | `0.7183` | `0.7997` | `0.8795` | `0.7491` | `3.87 ms` |
| **`compact_gnn`** (`graph`, default) | **`0.6116`** | **`0.6345`** | `0.4963` | **`0.7315`** | **`0.8087`** | **`0.8916`** | **`0.7612`** | `8.20 ms` *(torch)* |
| `primary_gnn` | `0.6054` | `0.6290` | `0.4905` | `0.7225` | `0.8029` | `0.8901` | `0.7570` | `16.85 ms` |

*(Candidate pool `Any-Gold` recall: `0.9836` for C1 and all learned rerankers vs `0.9783` for `weighted_bm25`. Note: `Hit@10` means at least one relevant file appears in the top 10; `Recall@10` measures the fraction of relevant files recovered in the top 10 — do not conflate `Hit@10` with bug-fixing accuracy.)*

### Inference-Time Diagnostic Ablations *(Not Retrained Controls)*

- `compact_gnn` complete typed graph: `0.6116` (`0.6117` in Phase 6 R0 torch check)
- `compact_gnn_edge_shuffled_diag`: `0.5976` (`-0.0140`, CI `[+0.0091, +0.0191]`)
- `homogenized_infer` (Phase 6 R0): `0.5888` (`-0.0229`, CI `[+0.0163, +0.0297]`)
- `compact_gnn_graph_disabled_G`: `0.5854` (`-0.0262`, CI `[+0.0199, +0.0328]`)

### Paired Repo-Family-Clustered Bootstrap 95% CIs (`2,000` Resamples)

- `compact_gnn − weighted_bm25`: **`+0.0630`** `[+0.0550, +0.0707]` (statistically significant)
- `compact_gnn − graph_assisted_c1`: **`+0.0626`** `[+0.0548, +0.0704]` (`+11.4%` relative `nDCG@10`; statistically significant)
- `compact_gnn − mlp_control`: **`+0.0103`** `[+0.0046, +0.0159]` (statistically significant)
- `compact_gnn − lgb_tuned` *(native)*: **`+0.0065`** `[-0.0001, +0.0129]` (**not** statistically significant; matched `hard_band_on` diagnostic `+0.0068` `[+0.0003, +0.0130]`)

### Honest Scope & Caveats

1. **Single seed (`seed=42`):** Multi-seed (`>= 3` seeds) training and retrained graph-ablation controls remain pending (`scripts/run_phase06_r0_r1.py --all --device cuda`).
2. **Untyped GNN control skipped:** Because a retrained homogenized untyped GNN was intentionally skipped in Phase 3E, v1 makes **no claim** that typed relations outperform untyped GNNs.
3. **Upstream dataset licensing:** `MIT` applies to OntoGraph's source code only; `14,758 / 17,278` upstream source rows lack confirmed commit-level license verification, so trained weights stay outside the wheel pending review ([`docs/release/licensing_review.md`](release/licensing_review.md)).

---

## 9. Downloading `OntoGraph-20K` & Reproducing Training

Hosted files on [Hugging Face (`itslokeshx/OntoGraph-20K`)](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K) include `train.parquet` (`75.6 MB`), `validation.parquet` (`13.6 MB`), `pilot_100.parquet` (`809 KB`), `eligible_cases.jsonl`, `eligibility_exclusions.jsonl`, `eligibility_manifest.json`, `dataset_audit.json`, `language_distribution.json`, `framework_distribution.json`, `leakage_audit.json`, `merge_report.json`, `source_manifest.json`, and `SHA256SUMS`. *(These files contain the bug corpus and metadata; generated graph shards and the isolated held-out test split are not part of the public HF upload.)*

```python
from datasets import load_dataset

dataset = load_dataset(
    "itslokeshx/OntoGraph-20K",
    data_files={
        "train": "train.parquet",
        "validation": "validation.parquet",
    },
)
print(len(dataset["train"]), len(dataset["validation"]))  # 13278, 2000
```

Or download directly via `huggingface_hub`:

```python
from huggingface_hub import snapshot_download

snapshot_download(
    repo_id="itslokeshx/OntoGraph-20K",
    repo_type="dataset",
    local_dir="./OntoGraph-20K",
)
```

### Frozen Provenance Identifiers

- **Training code commit:** `ddcfaf36e4d2451731d166d799b989f1b950115d`
- **Training dataset digest:** `c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`
- **Feature-schema digest (`features-v1`):** `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`
- **Ontology digest (`OGCSR v1`):** `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc`
- **Training configs & notebooks:** [`configs/phase03/`](../configs/phase03/), [`notebooks/`](../notebooks/), [`src/ontograph/training/`](../src/ontograph/training/)
