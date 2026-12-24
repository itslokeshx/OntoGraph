# Phase 6 R1: Rank-Fused `compact_gnn + lgb_tuned` Ablation

Validation-selected weight (`n=1951`): `w_gnn=0.35`, `w_lgb=0.65`.

| System (Test E2E, n=1,892) | Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 |
|---|---:|---:|---:|---:|---:|
| `compact_gnn` (NumPy) | 0.4963 | 0.8087 | 0.8916 | 0.6345 | 0.6116 |
| `lgb_tuned` | 0.4968 | 0.8018 | 0.8774 | 0.6319 | 0.6047 |
| `fused` | 0.4979 | 0.8039 | 0.8874 | 0.6354 | 0.6117 |

- Direct anchor retention (fused): `1.0000`
- Paired nDCG@10 vs `compact_gnn`: `+0.0001` `[-0.0039, +0.0038]`
- Paired nDCG@10 vs `lgb_tuned`: `+0.0070` `[+0.0030, +0.0108]`
- Promote to production default: **`False`**
