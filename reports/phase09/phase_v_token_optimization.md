# Phase V — Targeted Token Optimization Review

No speculative token-compiler rewrites were introduced during `v2.1.0` GNN restoration because existing Phase F–I ceilings remain strictly enforced and verified:
- **Compact MCP surface:** 3 read-only tools (`expand_context`, `inspect_symbol`, `locate_bug`), `1,827 B` serialized `tools/list` (`<= 1,900 B` ceiling).
- **Inline Markdown responses:** Verified `880 B` (`locate_bug` with `compact_gnn`) and `133 B` (`inspect_symbol`) on isolated E2E installs — strictly `<= 9,800 B` ceiling.
- **Zero telemetry bloat:** `InferenceEngine.gnn_telemetry()` and `doctor --gnn` keep diagnostic metadata out of MCP tool responses, preserving prompt-cache stability.
- **Terminal compression:** Isolated `ontograph run` compressed `180` passed + `1` failed lines to `629 B` while preserving exit code `3` and diagnostic evidence.
- **Deferred item (non-blocking):** Pre-importing `scipy.special.erf` on background prewarm (only if `compact_gnn` is already loaded) could shave ~`180 ms` off the first cold vague-bug call; not changed here to keep `v2.1.0` strictly minimal.
