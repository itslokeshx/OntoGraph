# Phase T — Numerical Parity, Causal Proof & Held-Out Evaluation Report

Source receipt: [phase_t_numerical_parity.json](file:///home/loki/Code/OntoGraph/reports/phase09/phase_t_numerical_parity.json) (script: [verify_gnn_parity_and_eval.py](file:///home/loki/Code/OntoGraph/scripts/verify_gnn_parity_and_eval.py)).

## T.1 Frozen vs Bundled Numerical Parity (`atol=1e-5, rtol=1e-4`)
- **Frozen `artifacts/models/` vs Bundled `src/ontograph/data/models/`:** `max_abs_error = 0.0`, `mean_abs_error = 0.0`, `max_rel_error = 0.0`, `exact_match = true`, `torch_loaded = false`.
- **Isolated wheel / sdist / rebuilt-from-sdist vs pinned reference:** `max_abs_diff_vs_reference = 6e-08` (float32 JSON rounding tolerance), `torch_loaded = false`.

## T.2 Causal Execution Proof
- `c1_order`: `[0, 1, 2]`
- `compact_gnn` order: `[1, 0, 2]` (`max_abs_diff_gnn_vs_c1 = 1.4553049`)
- Perturbed test-only model (negated `score_head.4.weight` / `bias`): `[0, 2, 1]` (`max_abs_diff_perturbed_vs_gnn = 2.9106097`)
- Proves learned outputs causally determine final candidate ordering.

## T.3 Full Held-Out Test Reproduction (`n = 1,892`, Pure NumPy, Zero PyTorch)
Evaluated across all `91` isolated held-out test shards (`1,890` succeeded, `2` failures scored `0.0`, `44.6 s` total, `model_weights_sha256: b9be7bbd...`):

| System | nDCG@10 | MRR | Hit@1 | Hit@3 | Hit@5 | Hit@10 | Recall@10 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`compact_gnn` (bundled NumPy)** | **`0.6116`** | **`0.6345`** | **`0.4963`** | **`0.7315`** | **`0.8087`** | **`0.8916`** | **`0.7612`** |
| `graph_assisted_c1` (`light_c1`) | `0.5490` | `0.5717` | `0.4218` | `0.6707` | `0.7579` | `0.8462` | `0.7070` |
| **Delta (`GNN − C1`)** | **`+0.0626`** | **`+0.0628`** | **`+0.0745`** | **`+0.0608`** | **`+0.0508`** | **`+0.0454`** | **`+0.0542`** |

- Exact 4-decimal match to the frozen Phase 3 PyTorch receipt (`0.6116 / 0.6345 / 0.4963 / 0.7315 / 0.8087 / 0.8916 / 0.7612`).
- `top1_agreement_gnn_vs_c1 = 0.7095` (GNN alters top-1 on `29.05%` of test cases).
- Pure-NumPy inference latency across 1,890 real graphs: `p50 = 8.3449 ms`, `p95 = 61.6281 ms`, `max = 163.6701 ms`.
- **Note:** PyTorch (`T0`) is not installed in the production CPU venv; frozen Phase 3 PyTorch metrics serve as the historical T0 reference.
