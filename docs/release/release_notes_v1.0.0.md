# OntoGraph `v1.0.0` Release Notes

First stable `1.0.0` release on `main` (source code licensed under [MIT](../../LICENSE); not yet published to PyPI because the bare name `ontograph` is occupied by an unrelated package).

## Highlights

- **Zero-PyTorch Pure-NumPy `compact_gnn`:** Executes the 126,151-param sparse `Rel-GATv2` reranker natively in float32 NumPy/SciPy (`10.54 ms` cold init, `8.58 ms` warm `locate_bug` median, `115.04 MiB` MCP RSS, max abs diff `2.44e-6` vs PyTorch across `1,951` validation graphs, `torch_imported = false`).
- **Universal Cross-IDE Context Compiler:**
  - `compact` 3-tool MCP profile (`locate_bug`, batched `inspect_symbol`, `expand_context`): **`1,754 B`** wire `tools/list` (`1,613 B` compact JSON vs `4,380 B` compact / `4,753 B` wire for `full`).
  - Token-Native Markdown wire renderer capped at **`<= 9,800 B`** inline (`clamp_inline_markdown` across `locate_bug`, single/batched `inspect_symbol`, and `expand_context`), preventing `10 KiB` client disk-spill turns.
  - Behavioral `<anon>` closure selection, executable-body vs docstring hit weighting, 3-pass stopword-aware AST branch folding, all-language docstring/comment compaction (`compact_verbose_docstrings` & `compress_long_span`), concave knapsack (`cost**0.35`) with confidence-gated adaptive packing, 1-hop caller/callee bundling, compact `## Impact` caller/test footer, strict `include_tests=False` suppression, and session-dedup budget reallocation.
  - Universal `--install-rules` generator across all 13 supported MCP clients.
- **Fast Indexing, Slim Storage & Polyglot Resolution:** Streaming bounded-RAM cold indexing (`forkserver` multiprocessing with zero multi-threaded `fork()` warnings), SQLite `contentless_delete=1` FTS5 (gated on SQLite `>= 3.43` with pre-`3.43` external-content fallback; `4.72×` smaller `fts_docs`), zlib-compressed `extraction_cache`, directory-Merkle + `--untracked-files=normal` git dirty-path sync (`50K` cold **`13.70 s`**, 1-file body dirty-path **`61.6–107.3 ms`**; `17,705`-file `langgenius/dify` cold **`115.6 s`**, `1,155 MiB` peak RSS, **`261–268 ms`** 1-file sync), Linux `ctypes` `inotify` watcher, Universal Tags + structural import/call resolution for **Go (`go.mod`), Rust (`crate::`/`super::`/`self::`/`mod`), Java/Kotlin, and C/C++** (`poly10k`: **`5,000`** trusted call edges), mounted-router & rare shared-literal cross-boundary linking, and passive SCIP auto-discovery.
- **Live Headless `agy` A/B Validation (`.git`-stripped):** Call-1 pickup across all tested unguided runs and matched baseline task correctness across unseen `sqlalchemy/sqlalchemy` (`697` Py files: `-14.8%` total, `-14.3%` fresh, `-10.5%` wall time, `6/6` runs), unseen `nestjs/nest` (`2,761` TS files: `-37.0%` guided / `-15.7%` unguided cumulative, `-27.4%` to `-32.7%` faster, `6/6` runs), and `PostHog/posthog` (`73,771` files: `-24.0%` guided fresh / `-4.4%` cumul across `18/18` runs; Task 1 inline `-45.7%` cumul / `-32.0%` fresh / `-31.7%` faster across `2/2` runs), plus `-52.6%` BPE payload tokens across 6 tasks on `17,705`-file `langgenius/dify` (`7/7` responses `<= 9,800 B`).
- **MCP Conformance & Security:** `32/32` applicable `@modelcontextprotocol/conformance@0.2.0` checks, read-only `WorkspaceJail`, strict argument validation, loopback HTTP DNS-rebinding protection, and `proxy_headers=False`.

## Known Scope Notes

- Historical Phase 4G release notes remain at [`release_notes_v0.1.0.md`](release_notes_v0.1.0.md).
- Retrained multi-seed Gate G3 (`>= 3` seeds) awaits GPU execution (`scripts/run_phase06_r0_r1.py --all --device cuda`).
- Final `bed55b4` unseen A/B runs use `n=1` repeat per task (2 tasks per repo).
- Tested on local Linux (`stdio` default, loopback HTTP); macOS CI, native Windows NTFS security parity, and non-loopback OAuth remain unverified.
- Trained model weights remain outside the wheel pending upstream dataset licensing review ([`licensing_review.md`](licensing_review.md)).
