# Phase U — Ablation Results & Failure Analysis

Source receipt: [phase_u_benchmarks.json](file:///home/loki/Code/OntoGraph/reports/phase09/phase_u_benchmarks.json).

## Measured `U2` (`light_c1`) vs `U3` (`bundled compact_gnn`)
- **Local multi-file vague bug (`"unexpected tax miscalculation when subtotal fails check"`):**
  - `U2` (`light_c1`): returned **`checkout.py`** at `#1` (`2.9 ms`, missed `billing.py`).
  - `U3` (`compact_gnn`, `bundled_package`): returned **`billing.py`** at `#1` (`7.45 ms` total, `1.4957 ms` GNN latency, `degraded=false`, `gnn_applied_count=2`).
- **Frozen held-out test (`n = 1,892`):** `U3` beat `U2` by `+0.0626` `nDCG@10` (`0.6116` vs `0.5490`), `+0.0745` `Hit@1` (`0.4963` vs `0.4218`), and `+0.0454` `Hit@10` (`0.8916` vs `0.8462`).
- **Upgrade `2.0.0 -> 2.1.0`:** Upgraded cleanly in place (`ontograph 2.0.0` → `ontograph 2.1.0`), `doctor --gnn` immediately reported `APPLIED` (`bundled_package`, `torch_loaded=false`).

## Observed Gaps & Regressions
1. **Cold first-call SciPy import cost:** On `U3` query 1 (`exact_symbol`), calling `InferenceEngine.locate_input` directly (without MCP's adaptive router) ran `compact_gnn` and hit `198.19 ms` because the first `_gelu` call lazily imports `scipy.special.erf`. Subsequent warm GNN calls drop to `0.84–1.50 ms`. In MCP `serve`, adaptive routing bypasses GNN on exact lookups.
2. **Real-LLM end-to-end token attribution:** Still `UNVERIFIED` specifically for `U2` vs `U3` because no paid/new live-LLM 30-task matrix was authorized here.
