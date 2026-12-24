# OntoGraph `v1.0.0` Release Notes

First stable `1.0.0` release on `main` (source code licensed under [MIT](../../LICENSE); not yet published to PyPI because the bare name `ontograph` is occupied by an unrelated package).

## Highlights

- **Zero-PyTorch Pure-NumPy `compact_gnn`:** Executes the 126,151-param sparse `Rel-GATv2` reranker natively in float32 NumPy/SciPy (`10.54 ms` cold init, `8.58 ms` warm `locate_bug` median, `115.04 MiB` MCP RSS, max abs diff `2.44e-6` vs PyTorch across `1,951` validation graphs, `torch_imported = false`).
- **Universal Cross-IDE Context Compiler:**
  - `compact` 3-tool MCP profile (`locate_bug`, batched `inspect_symbol`, `expand_context`): **`2,101 B`** (`-58.1%` vs `full` 7-tool **`5,017 B`**).
  - Token-Native Markdown wire renderer capped at **`<= 9,800 B`** inline (eliminating `10 KiB` client disk-spill extra turns).
  - Behavioral `<anon>` closure selection, 3-pass stopword-aware AST branch folding, lossless docstring compaction, concave knapsack (`cost**0.35`), 1-hop caller/callee bundling, strict `include_tests=False` suppression, and cross-tool anti-churn session memory.
  - Universal `--install-rules` generator across all 13 supported MCP clients.
- **Fast Indexing & Polyglot Resolution:** Parallel Tree-sitter parsing, directory-Merkle + git dirty-path sync (`50K` cold **`13.70 s`**, 1-file body dirty-path **`61.6–107.3 ms`**), Linux `ctypes` `inotify` watcher, Universal Tags `@reference.call` resolution (`poly10k`: **`5,000`** trusted call edges), mounted-router & rare shared-literal cross-boundary linking, and passive SCIP auto-discovery.
- **Live Headless `agy` A/B Validation (`.git`-stripped):** `100%` unguided Call-1 adoption and `1.000` correctness across unseen `sqlalchemy/sqlalchemy` (`697` Py files), unseen `nestjs/nest` (`2,761` TS files: `-37.0%` guided / `-15.7%` unguided cumulative, `-27%` to `-33%` faster), and `PostHog/posthog` (`73,771` files: `-24.0%` guided fresh / `-4.4%` cumul, Task 1 inline `-45.7%` cumul).
- **MCP Conformance & Security:** `32/32` applicable `@modelcontextprotocol/conformance@0.2.0` checks, read-only `WorkspaceJail`, strict argument validation, loopback HTTP DNS-rebinding protection, and `proxy_headers=False`.

## Known Scope Notes

- Historical Phase 4G release notes remain at [`release_notes_v0.1.0.md`](release_notes_v0.1.0.md).
- Retrained multi-seed Gate G3 (`>= 3` seeds) awaits GPU execution (`scripts/run_phase06_r0_r1.py --all --device cuda`).
- Final `bed55b4` unseen A/B runs use `n=1` repeat per task (2 tasks per repo).
- Tested on local Linux (`stdio` default, loopback HTTP); macOS CI, native Windows NTFS security parity, and non-loopback OAuth remain unverified.
- Trained model weights remain outside the wheel pending upstream dataset licensing review ([`licensing_review.md`](licensing_review.md)).
