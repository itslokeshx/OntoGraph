# Phase 5E.2 audit

## A0 · PASS for local reproduction

Clean main 98a22eeff3a53d1bddce1f90009e7b15cdbbfd6d, src tree e648cc2f318b3d01cfffd2b188e4f4372ec32b33. Both editable Python 3.12 entry points resolve src. Express master 43fca52d28a422c8be48fd489cbd4f2d6152bab6 clean. No prototype archive supplied. The evaluation files transcribe Appendix 1, with gold stored separately. No historical session replay or live agent trial.

The CLI builds the MCP config. Server dispatch resolves roots and registry state before a bounded worker. The worker validates diagnostic inputs, runs retrieval and optional reranking, then reopens a snapshot, picks excerpts and graph context, packs and registers handles before output negotiation. The snapshot could change between calls. Source-order LIMIT 32, a 40-line filter, acceptance of zero scores and a 30-line rendering branch combined to select unrelated functions. Fixed excerpt caps and metadata-first shedding then removed evidence. A complete inner span suppressed expansion for an entire path. Missing initial generations raced the writer and leaked a cache location in warnings.

Baseline CI commands with uv run --offline --locked --extra dev --extra mcp passed ruff check, mypy (113 files), pytest -q -rs (229 passed, 10 optional dependency skips in 55.73s). New tests/phase05/test_phase5e2.py failed 13/13 before changes. CPU stdio query-only replay on a fresh index showed zero critical coverage across 35 ready results. Immediate cold call returned INTERNAL_ERROR. A separate disabled core call exposed the cache path. The baseline is reproducible with git archive of the revision and the same Python runtime using the archived src on PYTHONPATH for parent and child.

## A · PASS for tested member forms

In extractors/javascript.py, handle_assignment fell through to visit(right) for ordinary object members. The extractor used the inner name or an anonymous identifier, so lookup could not reconstruct the receiver. The change supplies a separate member identity and uses the assignment start, retaining the short name and lexical parent. CommonJS and React dispatch remain separate. Static member syntax supplies no export or caller proof. Short and qualified lookup now prefer an exact file path over a substring collision. The trace API already maps the canonical key to a database ID and the traversal reader translates that ID into a dense index. Kept that mapping.

index/languages.py and index/pipeline.py distinguish JS-family extraction versions and detect obsolete cache entries before a no-op. The upgrade test changed just one parser key and saw one reparse followed by a no-op. Two focused tests plus 49 unit/integration tests passed. The enlarged Express graph changed from 3,566 nodes and 4,139 edges to 3,612 and 4,188. This matters for comparisons across reindexes. Nested mutations and computed aliases remain uncertain.

## B · PASS on the development replay

context_packing/selection.py compares candidates independently of file scores. The first trial gave prose matching a short name the same bonus as an explicit identifier. It selected an example error handler or application configuration for all four initial prompts. After removing that bonus for prose, partial matches such as a longer compound identifier still beat a complete short name. The retained rule starts from distinct 5/2/1 symbol, filename and body matches plus inverse original rank. It rewards the full short name, downweights examples, tests and anonymous callbacks and prioritizes frames and qualified names. A supplied path or symbol is never injected by the symptom replay. The fixed five-file experiment chose the exact symbol and range 7/7. File rank alone would put it first on 2/7 historical lists. Fifteen focused tests passed at this checkpoint. This is one development defect, six distinct queries and seven calls.

## C · PASS for the measured SDK profiles

mcp/handlers.py and context_packing/packers.py retain the primary item before low-ranked metadata, report inclusive line ends after clipping and distinguish complete functions from file coverage. context_packing/expansion.py uses scoped intervals. The first implementation broke the short-file dedup and dense-error tight-budget controls. Restoring small whole-file context and prioritizing diagnostic records on tight budgets fixed both without test changes. All 17 targeted packing and compatibility tests passed. Coverage is verified against actual source text at lines 151, 161, 175 and 218 after MCP serialization. The baseline checked whether the ranges reached those lines. None did.

In this development example a non-byte view passes the view guard. The small no-ETag path can pass the view directly to the writer, while the conversion path can treat elements as individual bytes. The first balanced response contains both paths. This is a static diagnosis. No Express code ran. A separate wallet and transfer fixture exercises connected evidence, with trace and expansion available for the missing caller or test.

## D · PASS for SDK lifecycle fixtures, editor BLOCKED

The CLI enables indexing by default. The state constructor defaults differ. Dynamic state starts when the first tool resolves a workspace. The old handler could race database setup, exposing INTERNAL_ERROR or an absolute warning from retrieval. index/lifecycle.py shares a completion event. mcp/server.py coalesces waiters outside the query semaphore. mcp/workspace_resolver.py partitions explicit cache overrides under a workspace ID and disallows guessing between declared projects. A first attempt to test roots with modern SDK mode had no usable back-channel. Legacy roots switching passed. Declared but unavailable roots now fail closed. The dashboard previously inferred connection from a configuration key. The UI now reports configuration and unknown live connection separately, retaining the legacy API key. The lifecycle, dynamic, UI and new fixtures passed 28 tests at the checkpoint.

## E · PASS for the SDK, live behavior NOT RUN

Strict rejection already worked. mcp/server.py now supplies the query and target examples and literal directions. No new aliases were needed. An early description change lost CONTAINS guidance and the validation error omitted the unexpected key. Both failed existing tests and were corrected. The final catalog measures 6,304 bytes versus 6,298. All seven tools remain strict. The config helper previously emitted a dot and discarded the supplied allowed root for an explicit auto preview. mcp/client_configs.py preserves global-style auto and the boundary. A CPU-runtime feature request containing error returned task_context without importing torch or lightgbm.

## F · Mixed performance

A cProfile run against a 330-file tracked source subset reproduced the 144-candidate pool. Of 1.84 seconds profiled, 1.656 seconds were spent in 460 document tokenizations and 31 ms in graph projection. The hypothesis that graph projection dominated was unsupported. retrieval/lexical.py deduplicates raw tokens before splitting and skips impossible matches. A preliminary uncached run took 266 and 272 ms versus 528 and 612 ms before. The bounded numeric caches reduced repeated work further. SQL plans used the unique file path index and idx_nodes_file_id. An intermediate 30-run dense median of 93.761 ms preceded final visibility checks. The final sample was 151.210 ms. They were separate runs and do not isolate the cause of variation. The final 10k fixture and some p95s regressed. See the acceptance report.

## G · Release blocked

The final core, CPU inference and dedicated security checks passed. The installed CLI read isolated configuration but did not list the MCP server. A separate project fixture created by the CLI itself had the same symptom. No editor-level usage, provider accounting, generalization or reduction in investigation time is established.
