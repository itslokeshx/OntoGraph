<!-- ontograph:rules:start -->
## Local Code Intelligence (ontograph MCP)
- For bug localization, symptom tracing, or multi-file analysis, call `ontograph` `locate_bug(query=..., budget="deep")` ONCE first before broad `grep`/`rg`/`find` commands. (If your client lazy-loads MCP schemas, read ONLY `locate_bug.json` first — do NOT pre-read all tool schemas upfront.)
- **Stopping rule:** Trust every `[COMPLETE FILE]` and `[COMPLETE]` block returned — do NOT re-read delivered line ranges natively or re-query delivered symbols.
- **Single-batch gap fill:** If additional symbols or missing lines are still needed after `locate_bug`, fetch ALL of them in ONE parallel batch (via batched `inspect_symbol(symbols=[...])` or targeted line-ranged `read_file`), never loop symbol-by-symbol, and do NOT read test files unless the user explicitly asks about tests.
- Answer immediately once the root cause, execution path, and fix are verified.
<!-- ontograph:rules:end -->
