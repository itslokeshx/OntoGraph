# Phase 6 R0: Multi-Seed Gate G3 & Retrained Causal Controls

Test set: `n=1892` (`1890` succeeded, `2` failed), `914` repo-family clusters, 2,000 paired bootstrap resamples.

| Model | Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 | Anchor Ret. |
|---|---:|---:|---:|---:|---:|---:|
| `bm25` | 0.4228 | 0.7574 | 0.8462 | 0.5720 | 0.5487 | 1.0000 |
| `graph_assisted_c1` | 0.4218 | 0.7579 | 0.8462 | 0.5717 | 0.5490 | 1.0000 |
| `lgb_tuned` | 0.4968 | 0.8018 | 0.8774 | 0.6319 | 0.6047 | 1.0000 |
| `mlp_control` | 0.4873 | 0.7997 | 0.8795 | 0.6262 | 0.6013 | 0.9482 |
| `compact_typed_s42_full_v1` | 0.4963 | 0.8087 | 0.8922 | 0.6345 | 0.6117 | 0.9446 |
| `primary_typed_s42_full_v1` | 0.4905 | 0.8029 | 0.8901 | 0.6290 | 0.6054 | 0.9434 |
| `compact_v1_homogenized_infer` | 0.4715 | 0.7891 | 0.8742 | 0.6110 | 0.5888 | 0.9867 |
| `compact_v1_edge_shuffled_infer` | 0.4820 | 0.8013 | 0.8832 | 0.6222 | 0.5977 | 0.9373 |
| `compact_v1_drop_edges_infer` | 0.4752 | 0.7801 | 0.8658 | 0.6120 | 0.5833 | 0.9614 |

## Paired nDCG@10 95% Cluster Bootstrap CIs

- `v1_full_vs_lgb_tuned`: delta=+0.0069 [+0.0003, +0.0130]
- `v1_full_vs_mlp_control`: delta=+0.0103 [+0.0044, +0.0160]
- `v1_full_vs_c1`: delta=+0.0626 [+0.0547, +0.0703]
- `v1_full_vs_homogenized_infer`: delta=+0.0229 [+0.0163, +0.0297]
- `v1_full_vs_edge_shuffled_infer`: delta=+0.0139 [+0.0085, +0.0190]
- `v1_full_vs_drop_edges_infer`: delta=+0.0284 [+0.0217, +0.0354]

## Retrained Multi-Seed & Causal Control Status

- **Status:** `PENDING_GPU_TRAINING` (Gate G3 multi-seed PASS is **not** claimed until all 3 retrained typed seeds complete).
- **Local CPU 1-epoch timing probe (i5-1135G7, 8 threads):** `99.1 s/epoch` → projected `33.03 min/model` (20 epochs) / `49.55 min/model` (30 epochs) — ~4–5 hours total for 5 full `v2` models.
- **Note on `anchor_retention`:** `enforce_direct_anchor_protection` was applied on `lgb_tuned` and `R1` `fused`, whereas raw neural scores above reflect unprotected logits (matches Phase 3 evaluation).
- **Single-command GPU run:** `python scripts/run_phase06_r0_r1.py --all --device cuda` (~6–10 minutes on a T4 GPU).
