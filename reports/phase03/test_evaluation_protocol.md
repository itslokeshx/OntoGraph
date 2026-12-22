# OntoGraph Phase 3 — Pre-Registered Held-Out Test Evaluation Protocol

- **Frozen Before:** Test graph generation launch and **before** any test predictions or test labels are scored
- **Protocol Version:** `phase03-test-eval-v1`
- **Frozen Date (UTC):** `2026-12-22`
- **Code Revision (`HEAD`):** `208c6fcb0972cf965392d6ebfb842ac8503922aa` *(Phase 1/2 `src/ontograph` excluding `training/` is bit-identical to Phase 3C `968c889ef0`; training commit is `ddcfaf36e4d2451731d166d799b989f1b950115d`)*
- **Source Corpus:** `Corpus/OntoGraph-20K-v1.1/test.parquet` (`2,000` source rows; `108` quarantined; **`1,892` eligible** across `914` unique repositories, `0` owner/family/repo/commit/statement/patch-hash overlap with train or validation)
- **Dataset Digest (all 5 frozen models):** `c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`
- **Feature Schema Digest:** `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2` (`features-v1`, `40` slots; disabled slots `16–21, 39` fixed at `0.0`)
- **Ontology Schema Hash:** `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc` (`6` node kinds, `18` directional relations)

---

## 1. Frozen Systems Under Evaluation (No Retraining / No Test Tuning)

All systems are evaluated strictly frozen on the **exact same `1,892` eligible held-out test cases**:

### Baselines
1. **`weighted_bm25`** — Saved Phase 2 weighted BM25 baseline from `metadata.json` (`bm25_baseline.gold_ranks`).
2. **`graph_assisted_c1`** — Saved deterministic `C1` floor from `metadata.json` (and reproduced exact-order baseline score `2.0 * is_direct_anchor + 1.0 / (1.0 + 0.1 * c1_rank)`).

### Five Frozen Trained Model Bundles (`artifacts/models/`, `seed=42`)
| ID | Bundle Path | Architecture | Params / Trees | Best Ep/Iter | Artifact Size | Anchor Protection |
| --- | --- | --- | ---: | ---: | ---: | --- |
| `lgb_default` | `artifacts/models/lightgbm_lambdamart_s42` | LightGBM LambdaMART | `2` trees | `2` | `11.3 KB` | `False` |
| `lgb_tuned` | `artifacts/models/lightgbm_lambdamart_s42_tuned` | LightGBM LambdaMART | `366` trees | `366` | `999.9 KB` | `False` |
| `mlp_control` | `artifacts/models/mlp_control_typed_s42_full_v1` | `FeatureOnlyMLPReranker` | `528,964` | `20` | `2.13 MB` `.npz` | `True` |
| `compact_gnn` | `artifacts/models/compact_typed_s42_full_v1` | `RelGATv2Reranker` (`2L, H=64, 4h`) | `126,151` | `20` | `523.9 KB` `.npz` | `True` |
| `primary_gnn` | `artifacts/models/primary_typed_s42_full_v1` | `RelGATv2Reranker` (`3L, H=160, 4h`) | `1,070,088` | `18` | `4.31 MB` `.npz` | `True` |

*Excluded non-full directories:* `lightgbm_lambdamart_s42_smoke`, `primary_typed_s42` (both `val_denom=68`, `dataset_digest=b443e949...`), and empty `primary_typed_s42_smoke`.

### Inference-Time Diagnostic Ablations *(NOT retrained controls)*
- `compact_gnn_graph_disabled_G` — frozen `compact_gnn` evaluated with `disable_graph=True`.
- `primary_gnn_graph_disabled_G` — frozen `primary_gnn` evaluated with `disable_graph=True`.
- Optional: deterministic degree- and relation-type-preserving edge-shuffled forward pass on frozen `compact_gnn` and `primary_gnn`, explicitly labeled **inference-time edge-shuffle diagnostic** (not a retrained edge-shuffle control).

---

## 2. Primary Metric, Denominators & Failure Accounting

- **Primary metric:** **End-to-end `nDCG@10`** over all **`1,892`** eligible test cases. Any case that fails during test graph generation is retained in the end-to-end denominator with **zero credit (`0.0`)** across all ranking and recall metrics.
- **Succeeded-only metrics** are reported side-by-side (denominator = `n_succeeded`).
- **Secondary metrics:** `nDCG@5`, `MRR`, `Hit@1`, `Hit@3`, `Hit@5`, `Hit@10`, `Recall@5`, `Recall@10`, `Any-Gold Recall`, `All-Gold Recall`, `All-Gold Top-10 Coverage`, `Gold Micro Recall`, projection gold loss, zero-positive pool count, and mean first-gold rank when hit.
- **Deterministic tie-break for model ranking:** `(E2E nDCG@10 DESC, E2E MRR DESC, E2E Hit@1 DESC, single_case_p95_ms ASC)`.
- **Score tie-breaking within each case:** `(-score, original_candidate_index)` using stable mergesort, preserving `C1` order on exact ties.

---

## 3. Statistical Comparisons (Paired Cluster Bootstrap 95% CIs)

- Method: `paired_cluster_bootstrap_ci()` (`2,000` resamples, `seed=42`, clustered by `repo_family_id` / canonical owner family to account for intra-repo correlation).
- Metrics tested: `ndcg@10`, `mrr`, `hit@1`, `hit@5`, `hit@10`.
- Pre-registered pairs:
  1. Every trained model vs `graph_assisted_c1` and `weighted_bm25`
  2. `compact_gnn` vs `lgb_tuned`, `mlp_control`, and `primary_gnn`
  3. `primary_gnn` vs `lgb_tuned` and `mlp_control`
  4. `lgb_tuned` vs `mlp_control` and `lgb_default`
  5. `compact_gnn` vs `compact_gnn_graph_disabled_G` (and `primary_gnn` vs `primary_gnn_graph_disabled_G`)

---

## 4. Pre-Registered Selection & Claim Rules

1. **Zero test-based tuning:** No retraining, hyperparameter modification, threshold adjustment, post-hoc ensemble blending, or feature changes based on test results.
2. **Evidence over `C1`:** A learned ranker improves over `C1` only if the paired 95% CI lower bound for `E2E nDCG@10(model - C1)` is strictly `> 0`.
3. **GNN promotion bar (provisional, single-seed):** A GNN (`compact_gnn` or `primary_gnn`) beats tabular/non-graph learned baselines only if the paired 95% CI lower bound for `E2E nDCG@10` is strictly `> 0` against **both** `lgb_tuned` and `mlp_control`, and beats its own `disable_graph=True` diagnostic (`CI_low > 0`).
4. **Prohibited claim (homogenized GNN skipped):** The homogenized (untyped) GNN experiment was **intentionally skipped**. Reports MUST NOT claim that typed relations outperform untyped relations.
5. **Single-seed Gate G3 limitation:** Because all 5 full models were trained with a single seed (`seed=42`), Gate G3's `≥ 3`-seed criterion is **not** satisfied; any winning result from this evaluation is **provisional / single-seed**.
6. **Latency & size constraints:** Report single-case CPU `mean`, `p50`, `p95`, `max` latency (ms), batched throughput, peak RSS memory (MiB), and deployment artifact size against the `< 2 MB` weight target and `p95 < 50 ms` CPU inference target.

---

## 5. Required Slices & Operational Telemetry

- Slices: `language` (`primary_language_bucket`), `framework`, `issue_structure` (`cross_stack`, `single_stack`, `multi_file`, `single_file`), `query_regime`, `anchor_presence`, `repo_role`, `verification_tier`, `statement_origin`, `graph_density`, `candidate_pool_size`, plus `held_out_provenance` (`new_unseen_family` vs `preserved_v10_test`). Flag slices with `n < 20` as `low_sample_warning=True`.
- Operational: exact accounting of all `1,892` eligible cases (`succeeded + failed = 1,892`), failure class breakdown, shard SHA-256 verification, zero duplicate `instance_id`s, generation wall time, peak RAM/swap, and thermal/network events.

---

## 6. Pre-Registered Limitations & Asymmetries

1. Single training seed (`seed=42`) across all 5 bundles.
2. Homogenized GNN experiment intentionally skipped (no typed vs untyped claim).
3. No retrained edge-shuffled GNN control (inference-time diagnostics only).
4. `lgb_default` (`lightgbm_lambdamart_s42`) early-stopped at iteration `2` (underfit default config).
5. Anchor-protection asymmetry: `protect_direct_anchors=False` for LightGBM vs `True` (`anchor_safe_max_residual=0.9`, `max_residual=1.5`) for neural models.
6. All `1,892 / 1,892` eligible test rows carry `license_commit_verified=False`; `1,216` lack `source_url`; `1,888` lack `issue_url`.
7. Runtime skew vs Colab training: `torch 2.14.1+cu130` → `2.16.0+cpu`, `lightgbm 4.6.0` → `4.7.0` (verified `0.00e+00` parity on 19 real validation cases before launch).
8. Artifact sizes: `primary_gnn` (`4.31 MB`) and `mlp_control` (`2.13 MB`) exceed the `< 2 MB` target; `compact_gnn` (`523.9 KB`), `lgb_tuned` (`999.9 KB`), and `lgb_default` (`11.3 KB`) meet it.
9. Deep AST extractors cover `Python`, `TypeScript/TSX`, and `JavaScript/JSX` (`1,302 / 1,892`, `68.8%`); remaining `590` cases (`Other`, `Java`, `PHP`, `Rust`, `Go`) rely on lexical/basic extraction.
10. Test-split guard in `src/ontograph/training/schema.py` remains intact; final test evaluation will use a dedicated read-only standalone evaluator script reading strictly from `data/phase03_test_out/`.
