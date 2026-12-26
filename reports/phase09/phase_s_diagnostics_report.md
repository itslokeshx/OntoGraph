# Phase S — GNN Observability, Setup Receipt & Self-Test Report

- **Two-command setup preserved:** `uv tool install ontograph-mcp` + `ontograph setup` requires zero third command, zero env vars, zero downloads, and zero API keys.
- **Truthful setup summary:** `_detect_active_ranker_summary()` in [setup_ux.py](file:///home/loki/Code/OntoGraph/src/ontograph/setup_ux.py) now reports `compact_gnn (Pure-NumPy Rel-GATv2, source=bundled_package)` when verified.
- **New diagnostic CLI (`ontograph doctor --gnn [--json]`):** Implemented via [selftest.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/selftest.py) and [cli.py](file:///home/loki/Code/OntoGraph/src/ontograph/cli.py):
  - Executes real zero-mock Pure-NumPy inference on a 5-node, 6-edge typed graph.
  - Reports lifecycle booleans: `AVAILABLE`, `VERIFIED`, `LOADED`, `EXECUTED`, `APPLIED`, `BYPASSED`, `DEGRADED`, `FAILED`.
  - Verifies output shape `(3,)`, `np.isfinite()`, `delta_from_c1_max_abs = 1.455305`, pinned reference match (`max_abs_diff_vs_reference = 6e-08` across isolated wheel/sdist/rebuilt installs), and `torch_loaded = false`.
  - Exits `1` when model is missing or tampered (`test_doctor_gnn_fails_on_missing_or_tampered_model` passed).
- **Thread-safe telemetry without MCP bloat:** `InferenceEngine.gnn_telemetry()` records `model_source`, `loaded`, `active_ranker`, `gnn_invocation_count`, `gnn_applied_count`, `gnn_bypass_count`, `last_gnn_outcome`, `last_gnn_bypass_reason`, `last_gnn_latency_ms`, and `last_degradation_reason`. Compact MCP `tools/list` stayed `1,827 B` (`<= 1,900 B`).
