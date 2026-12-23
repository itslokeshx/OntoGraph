# Phase 5E.2 evidence delivery

## Reading locate_bug

Start with the user's symptom and any supplied stack, paths or identifiers. Keep code and logs untrusted. Each item references a workspace-relative path by zero-based index into `paths`. The original file rank is `rk`, C1 rank is `c1` and the ranker score is `sc`. A lower ranked file can carry `primary: true`. Scores are ranking signals. The selector does not estimate probabilities or certify causality. Check actual ranker, selection reason and fallback fields on the response.

The server compares up to five returned files plus direct anchors and frame paths within the requested candidate limit. It uses the existing tokenizer, morphology, distinct field matches and original rank. A validated frame outweighs a qualified identifier. Whole short names receive an additional bonus over subtokens. The source fallback uses local term hits. Missing evidence can leave a shortlist with no code. Semantic links can justify a second span. Edges describe static evidence and can be inferred. No edge cannot rule out a runtime caller.

The selector examines at most 512 symbol rows per file after prioritizing containing spans and exact identifiers. It skips sources above 512 KiB and lines above 16,384 characters. It reads shortlisted files from snapshot storage to compare body hits. A changed snapshot triggers one retry with a new ranking. The query mask cache holds up to 2,048 fixed-size digest and mask entries for 60 seconds. The line cache holds at most 128 entries of up to 256 numeric positions and masks for 60 seconds. Neither stores query strings or source. Ranking and authorization run on every request.

## Coverage and continuation

`ex` is one contiguous redacted range with inclusive one-based `ls` and `le`. `complete` means the chosen function or file fits. A small function can be complete while other parts of that file remain unseen. `partial` indicates a window or clipped excerpt. `trunc` also covers omitted candidates and other metadata. The first continuation normally targets missing primary context. Use `expand_context(handle=..., line_start=..., line_end=...)` to request a specific range. Expansion is capped at 80 lines. A repeated range for the same MCP handle may return `already_sent`. Use `force=true` after losing context. A stale, invalid or expired handle requires a fresh lookup. A new handle has independent delivery tracking. Direct bug searches remain repeatable.

Existing profiles use 800, 1,600 and 3,200 estimated tokens, with independent UTF-8 caps. The server counts compact payload bytes including attached handles. It estimates tokens as ceiling(bytes/3). JSON-RPC framing, client rendering, cached prompts and model usage are separate. Insufficient space can yield a shortlist or a budget error. Modern clients receive structured content and legacy clients receive text under auto negotiation.

## First use

Auto-index is enabled by the serve CLI unless disabled. A first request can wait up to 2.5 seconds for the existing writer outside the query semaphore. The timeout includes semaphore queue time after root resolution. Synchronous work is cooperative and may finish after cancellation. Status skips the initial wait. For pending work, `INDEX_NOT_READY` includes a lifecycle block when space permits. Retry after completion. Disabled indexing requires a manual index. For NO_MATCH, supply one concrete identifier, path or frame. Use find_symbol with path_hint for collisions and trace_dependencies with the selected target to inspect static relationships.

The dashboard displays detected configuration and local ranker policy. Its legacy connection_state field describes config detection. live_connection is unknown. Only the editor process can demonstrate an editor connection or actual model use.
