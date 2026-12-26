# Phase U — Controlled GNN Ablation Benchmark Protocol

## Scope & Controls
- **Primary local ablation (`U2` vs `U3`):** Identical indexed repository, identical queries, identical cache, zero paid LLM calls incurred; compares `RankingMode.LIGHT` (`U2_light_c1`) vs `RankingMode.AUTO` (`U3_bundled_gnn_auto`) inside `InferenceEngine`.
- **Held-out ranking ablation (`n = 1,892`):** Identical frozen candidate pools and graphs comparing `graph_assisted_c1` vs bundled Pure-NumPy `compact_gnn` ([phase_t_numerical_parity.json](file:///home/loki/Code/OntoGraph/reports/phase09/phase_t_numerical_parity.json)).
- **Upgrade verification:** Fresh `ontograph-mcp==2.0.0` from PyPI upgraded in-place to the `2.1.0` wheel without manual model setup.
- **Unrun live-LLM arm:** Fresh 30-task × 3-rep live coding-agent LLM trials (`U0`–`U7`) were **not** executed in this session to avoid unauthorized paid API charges and free-tier rate-limit noise (`live_llm_trials_status = UNRUN_IN_PHASE_U_NO_PAID_API_CHARGES_AUTHORIZED`). Historical Phase J/K live-LLM numbers remain clearly separated and are **not** attributed solely to the GNN (per Phase O.5).
