# OntoGraph Phase 3 — Final Held-Out Test Evaluation Report

- **Evaluated (UTC):** `2026-12-22T10:34:31.098920+00:00`
- **Protocol:** `reports/phase03/test_evaluation_protocol.md` (`SHA-256`: `94cc6ef1fab0d55b314f640a16d6a9913ca557cd5674befffcc6d9ba3e930375`)
- **Test Release `SHA256SUMS`:** `ff299b799678a0dc6debeb0a7302b5739242a66419d47568bff2ebae3f48ea4f`
- **Denominator:** **`1892` eligible** (`1890` succeeded, `2` failed counted as `0.0` misses; `912` `repo_family_id` clusters)
- **Runtime:** Python `3.12.3`, NumPy `2.5.5`, PyTorch `2.16.0+cpu`, LightGBM `4.7.0`
- **Top Model (pre-registered tie-break):** **`compact_gnn`**
- **Deployment Recommendation:** **`PROVISIONAL_FALLBACK_LGB_TUNED_OR_C1_GNN_BAR_NOT_MET`**

> **Scope notice:** The homogenized (untyped) GNN experiment was intentionally skipped. **No claim is made that typed relations outperform untyped relations.** All five full models use a single seed (`seed=42`); Blueprint Gate G3 (`>= 3` seeds) remains open until multi-seed runs are completed.

## 1. Main Results — End-to-End (`n=1,892`, Native Exported Policies)

| System | E2E `nDCG@10` | `MRR` | `Hit@1` | `Hit@3` | `Hit@5` | `Hit@10` | `Any-Gold` | `All-Gold` | Succ `nDCG@10` | Anchor Prot |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `weighted_bm25` | `0.5487` | `0.5720` | `0.4228` | `0.6702` | `0.7574` | `0.8462` | `0.9783` | `0.8938` | `0.5492` | n/a |
| `graph_assisted_c1` | `0.5490` | `0.5717` | `0.4218` | `0.6707` | `0.7579` | `0.8462` | `0.9836` | `0.9228` | `0.5496` | `True` (band) |
| `lgb_default` | `0.5788` | `0.6062` | `0.4757` | `0.6882` | `0.7733` | `0.8584` | `0.9836` | `0.9228` | `0.5794` | `False` |
| `lgb_tuned` | `0.6051` | `0.6327` | `0.4989` | `0.7236` | `0.8013` | `0.8774` | `0.9836` | `0.9228` | `0.6057` | `False` |
| `mlp_control` | `0.6013` | `0.6262` | `0.4873` | `0.7183` | `0.7997` | `0.8795` | `0.9836` | `0.9228` | `0.6020` | `True` |
| `compact_gnn` | `0.6116` | `0.6345` | `0.4963` | `0.7315` | `0.8087` | `0.8916` | `0.9836` | `0.9228` | `0.6123` | `True` |
| `primary_gnn` | `0.6054` | `0.6290` | `0.4905` | `0.7225` | `0.8029` | `0.8901` | `0.9836` | `0.9228` | `0.6060` | `True` |

### Inference-Time Diagnostic Ablations *(NOT retrained controls)*

| Diagnostic | E2E `nDCG@10` | `MRR` | `Hit@1` | `Hit@3` | `Hit@5` | `Hit@10` | `Any-Gold` | `All-Gold` | Succ `nDCG@10` | Type |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `compact_gnn_graph_disabled_G` | `0.5854` | `0.6076` | `0.4630` | `0.7098` | `0.7865` | `0.8705` | `0.9836` | `0.9228` | `0.5860` | inference-time |
| `compact_gnn_edge_shuffled_diag` | `0.5976` | `0.6224` | `0.4836` | `0.7204` | `0.7986` | `0.8795` | `0.9836` | `0.9228` | `0.5982` | inference-time |
| `primary_gnn_graph_disabled_G` | `0.5917` | `0.6146` | `0.4709` | `0.7146` | `0.7928` | `0.8768` | `0.9836` | `0.9228` | `0.5923` | inference-time |
| `primary_gnn_edge_shuffled_diag` | `0.6041` | `0.6279` | `0.4878` | `0.7225` | `0.8007` | `0.8879` | `0.9836` | `0.9228` | `0.6047` | inference-time |

## 2. Paired Repository-Family-Clustered Bootstrap 95% CIs (`E2E n=1,892`, `2,000` resamples)

| Comparison (`A - B`) | `Δ nDCG@10` | 95% CI | Sig `+`? | `Δ MRR` [CI] | `Δ Hit@1` [CI] |
| --- | ---: | --- | --- | --- | --- |
| `compact_gnn_minus_graph_assisted_c1` | `+0.0626` | `[+0.0548, +0.0704]` | `True` | `+0.0627` `[+0.0517, +0.0731]` | `+0.0745` `[+0.0579, +0.0910]` |
| `compact_gnn_minus_weighted_bm25` | `+0.0630` | `[+0.0550, +0.0707]` | `True` | `+0.0625` `[+0.0517, +0.0730]` | `+0.0735` `[+0.0570, +0.0900]` |
| `compact_gnn_minus_lgb_tuned` | `+0.0065` | `[-0.0001, +0.0129]` | `False` | `+0.0018` `[-0.0061, +0.0097]` | `-0.0026` `[-0.0162, +0.0108]` |
| `compact_gnn_minus_mlp_control` | `+0.0103` | `[+0.0046, +0.0159]` | `True` | `+0.0083` `[+0.0006, +0.0157]` | `+0.0090` `[-0.0036, +0.0217]` |
| `compact_gnn_minus_primary_gnn` | `+0.0062` | `[+0.0015, +0.0110]` | `True` | `+0.0055` `[-0.0002, +0.0110]` | `+0.0058` `[-0.0036, +0.0152]` |
| `compact_gnn_minus_compact_gnn_graph_disabled_G` | `+0.0262` | `[+0.0199, +0.0328]` | `True` | `+0.0269` `[+0.0185, +0.0352]` | `+0.0333` `[+0.0202, +0.0466]` |
| `compact_gnn_minus_compact_gnn_edge_shuffled_diag` | `+0.0140` | `[+0.0091, +0.0191]` | `True` | `+0.0121` `[+0.0061, +0.0183]` | `+0.0127` `[+0.0039, +0.0217]` |
| `primary_gnn_minus_graph_assisted_c1` | `+0.0564` | `[+0.0480, +0.0645]` | `True` | `+0.0572` `[+0.0473, +0.0673]` | `+0.0687` `[+0.0541, +0.0842]` |
| `primary_gnn_minus_lgb_tuned` | `+0.0003` | `[-0.0056, +0.0063]` | `False` | `-0.0037` `[-0.0108, +0.0034]` | `-0.0085` `[-0.0215, +0.0036]` |
| `primary_gnn_minus_mlp_control` | `+0.0041` | `[-0.0007, +0.0086]` | `False` | `+0.0027` `[-0.0032, +0.0088]` | `+0.0032` `[-0.0083, +0.0138]` |
| `primary_gnn_minus_primary_gnn_graph_disabled_G` | `+0.0137` | `[+0.0095, +0.0186]` | `True` | `+0.0143` `[+0.0090, +0.0200]` | `+0.0196` `[+0.0105, +0.0289]` |
| `primary_gnn_minus_primary_gnn_edge_shuffled_diag` | `+0.0013` | `[-0.0005, +0.0034]` | `False` | `+0.0010` `[-0.0012, +0.0036]` | `+0.0026` `[-0.0011, +0.0069]` |
| `lgb_tuned_minus_graph_assisted_c1` | `+0.0561` | `[+0.0475, +0.0651]` | `True` | `+0.0609` `[+0.0485, +0.0735]` | `+0.0772` `[+0.0579, +0.0963]` |
| `lgb_tuned_minus_mlp_control` | `+0.0038` | `[-0.0001, +0.0076]` | `False` | `+0.0065` `[+0.0007, +0.0125]` | `+0.0116` `[+0.0015, +0.0223]` |
| `lgb_tuned_minus_lgb_default` | `+0.0263` | `[+0.0207, +0.0324]` | `True` | `+0.0265` `[+0.0178, +0.0353]` | `+0.0233` `[+0.0100, +0.0371]` |
| `mlp_control_minus_graph_assisted_c1` | `+0.0523` | `[+0.0445, +0.0605]` | `True` | `+0.0545` `[+0.0435, +0.0660]` | `+0.0655` `[+0.0487, +0.0833]` |
| `lgb_default_minus_graph_assisted_c1` | `+0.0297` | `[+0.0219, +0.0376]` | `True` | `+0.0345` `[+0.0239, +0.0452]` | `+0.0539` `[+0.0366, +0.0715]` |

## 3. Matched Anchor-Protection Sensitivity *(Diagnostic Only)*

| Model | Native `nDCG@10` | All Hard-Band `ON` | All Anchor `OFF` | `no_direct_anchor` | `has_direct_anchor` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `lgb_default` | `0.5788` | `0.5821` | `0.5788` | `0.5696` (`n=1471`) | `0.6138` (`n=419`) |
| `lgb_tuned` | `0.6051` | `0.6047` | `0.6051` | `0.5935` (`n=1471`) | `0.6487` (`n=419`) |
| `mlp_control` | `0.6013` | `0.6008` | `0.6015` | `0.5894` (`n=1471`) | `0.6463` (`n=419`) |
| `compact_gnn` | `0.6116` | `0.6115` | `0.6115` | `0.6016` (`n=1471`) | `0.6496` (`n=419`) |
| `primary_gnn` | `0.6054` | `0.6055` | `0.6053` | `0.5956` (`n=1471`) | `0.6426` (`n=419`) |

Matched anchor-protection paired bootstrap 95% CIs (`nDCG@10`, `E2E n=1,892`):
- `hard_band_on` `compact_gnn_minus_lgb_tuned`: `+0.0068` `[+0.0003, +0.0130]` (sig `+`: `True`)
- `hard_band_on` `compact_gnn_minus_mlp_control`: `+0.0107` `[+0.0052, +0.0162]` (sig `+`: `True`)
- `anchor_off` `compact_gnn_minus_lgb_tuned`: `+0.0064` `[-0.0001, +0.0128]` (sig `+`: `False`)
- `anchor_off` `compact_gnn_minus_mlp_control`: `+0.0100` `[+0.0043, +0.0156]` (sig `+`: `True`)

## 4. CPU Latency, Isolated Peak RSS & Artifact Size

| Model | Size | `< 2 MB`? | Single `mean/p50/p95/max` (ms) | `512`-node `p95` (ms) | Batched (ms/case) | Peak RSS (MiB) |
| --- | ---: | --- | --- | ---: | ---: | ---: |
| `lgb_default` | `11.1 KB` | `True` | `0.07 / 0.06 / 0.13 / 1.58` | 0.26 (`n=2`) | `0.0089` | `416.7` |
| `lgb_tuned` | `976.5 KB` | `True` | `0.54 / 0.44 / 1.31 / 2.36` | 2.35 (`n=2`) | `0.3534` | `460.4` |
| `mlp_control` | `2075.4 KB` | `False` | `2.19 / 2.00 / 3.87 / 18.00` | 4.58 (`n=2`) | `1.1181` | `533.9` |
| `compact_gnn` | `511.6 KB` | `True` | `4.54 / 4.18 / 8.20 / 26.76` | 6.19 (`n=2`) | `1.9133` | `831.3` |
| `primary_gnn` | `4204.7 KB` | `False` | `8.87 / 8.06 / 16.85 / 46.61` | 14.95 (`n=2`) | `6.5932` | `1246.9` |

## 5. Language Slices (`nDCG@10`, Succeeded `n=1,890`)

| Language | `n` | `C1` | `lgb_tuned` | `mlp_control` | `compact_gnn` | `primary_gnn` | Low `n`? |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `Go` | `57` | `0.3666` | `0.3847` | `0.3793` | `0.3861` | `0.3863` | `False` |
| `Java` | `125` | `0.4035` | `0.4628` | `0.4623` | `0.4684` | `0.4715` | `False` |
| `JavaScript/JSX` | `208` | `0.5952` | `0.6847` | `0.6772` | `0.6639` | `0.6688` | `False` |
| `Other` | `254` | `0.5136` | `0.5492` | `0.5437` | `0.5522` | `0.5528` | `False` |
| `PHP` | `92` | `0.3894` | `0.4777` | `0.4689` | `0.4719` | `0.4757` | `False` |
| `Python` | `684` | `0.6692` | `0.7178` | `0.7140` | `0.7258` | `0.7160` | `False` |
| `Rust` | `61` | `0.5247` | `0.5511` | `0.5596` | `0.5647` | `0.5734` | `False` |
| `TypeScript/TSX` | `409` | `0.4587` | `0.5248` | `0.5226` | `0.5475` | `0.5293` | `False` |

## 6. Explicit Limitations
- Single random seed (seed=42) across all 5 full models; Blueprint Gate G3 (>=3 seeds) is NOT yet satisfied.
- Homogenized (untyped) GNN experiment was intentionally skipped; DO NOT claim typed relations outperform untyped relations.
- No retrained edge-shuffled GNN control exists; edge_shuffled_diag and graph_disabled_G are inference-time diagnostics only.
- lgb_default stopped at best_iteration=2 (underfit default hyperparameters).
- Native anchor protection differs: LightGBM=False vs neural=True; matched checks reported separately.
- All 1,892 eligible test cases carry license_commit_verified=False; 1,216 lack source_url; 1,888 lack issue_url.
- Runtime skew vs Colab training: torch 2.14.1+cu130 -> 2.16.0+cpu, lightgbm 4.6.0 -> 4.7.0 (0.00e+00 parity verified).
- primary_gnn (4.31 MB) and mlp_control (2.13 MB) exceed the <2 MB weight target.
- Deep AST extractors cover Python/TS/TSX/JS/JSX (~68.8%); remaining languages use lexical/basic extraction.
