<!-- ontograph:rules:start -->
## Local Code Intelligence (ontograph MCP)
- For bug localization, symptom tracing, or multi-file analysis, call `ontograph` `locate_bug(query=...)` ONCE first before broad `grep`/`rg`/`find` commands (skip for trivial single-file reads when the exact path is already known; pass `budget="deep"` only when multi-file investigation needs wider coverage). If your client lazy-loads MCP schemas, read ONLY `locate_bug.json` first.
- **OpenCode Code Mode:** Call directly via `execute` without extra discovery: `return await tools.ontograph.locate_bug({ query: "..." })` (also `tools.ontograph.inspect_symbol({ symbol: "..." })` and `tools.ontograph.expand_context({ handle: "..." })`).
- **Evidence contract:** Reuse verified `[COMPLETE FILE]`, `[COMPLETE]`, and `[EDIT-READY]` spans without re-reading delivered line ranges. Do NOT stop or edit blindly on `[PARTIAL]`, `[FOLDED]`, `[COMPACTED]`, `[REDACTED]`, `[STALE]`, or `[PROVISIONAL_UNINDEXED]` — fetch missing lines via `expand_context` or targeted reads in ONE parallel batch.
- **Additional modes:** `locate_bug(log_path=...)` for large logs (<=64 MiB), `inspect_symbol(mode="impact"|"skeleton"|"diff")` for blast radius/outlines, and `ontograph run -- <cmd>` when native terminal output compression is unavailable (recover omitted lines via `ontograph recover <handle>` without rerunning).
- Answer once the root cause, execution path, and fix are verified from evidence.
<!-- ontograph:rules:end -->
