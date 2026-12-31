# Phase P.3.1 — Session Isolation and Delivery Correctness Audit

## 1. Measured Problem

In the 5-trial Memos Phase P.2 live benchmark (`results/memos/with/`, OpenCode + `openai/gpt-6-luna` medium):
- **4 out of 5** fresh conversations (`Trials #2–#5`) received false `"Already in context: provider/idp/oauth2/oauth2.go:ExchangeToken L66-100 (pass force=true to resend)"` on their **very first `locate_bug` call**.
- **20** total false `"Already in context"` suppressions occurred across the 5 trials, forcing **44** `force=true` retries and **11** completely dead turns (`180,639` wasted tokens).
- Clean Trial #1 (`oauth2-provider-configuration-flow-4.json`) finished in **10 turns / `168,526` tokens / `5/5` findings**, whereas poisoned Trials #2–#5 averaged **14.5 turns / `240,538` tokens (`+42.7%`) / `4/5` findings**.

## 2. Source-Level Root Causes

1. **Transport identity conflated with conversation identity** ([server.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/server.py#L209-L370)):
   - Phase P.2's `_session_scope()` returned `f"stdio:{id(state)}"` for STDIO and `http:<hash(mcp-session-id)>` for Streamable HTTP.
   - OpenCode's background daemon (`opencode-cli serve --service`) reuses **one persistent STDIO MCP server process** across all independent conversations in the same workspace, and an HTTP MCP transport session can also outlive or multiplex conversations.
2. **Global unscoped `family_id=None` mirroring** ([delivery.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/delivery.py#L130-L190), [context.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/context.py#L905-L960)):
   - `record_packed_delivery()` previously defaulted to mirroring delivered spans into `family_id=None` when `not family_id`, and `retrieve_task_context()` checked `_was_sent()` without a verified `session_scope` and minted handles without per-response `family_id`.
3. **Missing range-containment and multi-interval merging** ([expansion.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/expansion.py#L510-L640)):
   - `_scope_symbols` previously overwrote a single `(ls, le)` tuple per `(path, qualname, sha)` and `is_symbol_delivered()` returned the stored range without checking `rs <= line_start and re_ >= line_end`.
4. **Pre-clamping delivery recording** ([handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py), [delivery.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/delivery.py#L36-L92)):
   - Handlers previously invoked `record_packed_delivery()` *before* `format_call_tool_result()` / `clamp_inline_markdown()`, allowing spans removed or degraded by Markdown rendering/clamping to be marked as delivered.
5. **Session generation pin key mismatch** ([handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py#L3024-L3028)):
   - `pin_session_generation()` must key on the raw verified `session_scope`, not the epoch-suffixed `eff_loc_scope` (`f"{session_scope}:e{ep}"`), so `open_snapshot(..., session_scope=...)` resolves the pinned snapshot generation.

## 3. Generalized Solution

1. **Strict four-way identity separation:**
   - **Workspace identity:** `workspace_id` + `WorkspaceAuthorizer`.
   - **Transport identity:** `_transport_scope()` (`stdio:*`, `conn:*`, `http:*`, `transport:*`) used strictly for diagnostics and workspace routing — never for evidence suppression.
   - **Verified conversation identity:** `is_verified_conversation_scope()` accepts ONLY explicit per-conversation metadata from `_extract_verified_conversation_id()` (headers `x-ontograph-conversation-id`, `x-conversation-id`, `x-chat-session-id` or MCP `_meta` keys `conversation_id`, `conversationId`, `chat_session_id`, `chatSessionId`, `opencode_session_id`, `opencodeSessionId`, `agent_session_id`, `agentSessionId`, `ontograph_conversation_id`). Bare STDIO, connection objects, and HTTP `mcp-session-id` are rejected and **fail open** (`""`).
   - **Context visibility epoch:** `_effective_session_scope()` binds verified conversation scopes to `state.session_ledger.get_epoch(ident)` (`f"{session_scope}:e{ep}"`), so compaction (`advance_epoch`) immediately invalidates prior visibility.
2. **Interval-merged containment checks:**
   - `_scope_symbols` stores sorted, coalesced interval lists `list[tuple[int, int]]`.
   - `is_symbol_delivered()` coalesces compatible-SHA intervals on `path` and requires strict containment (`rs <= line_start and re_ >= line_end`).
   - `invalidate_path()` and `invalidate_scope()` clear stale state on live disk edits, compaction, or session resets.
3. **Post-render, post-clamp delivery accounting:**
   - All handlers (`handle_get_codebase_context`, `handle_get_task_context`, `handle_locate_bug`, `handle_find_symbol`, `handle_trace_dependencies`, `handle_expand_context`) call `record_packed_delivery(..., final_rendered_text=...)` **after** `format_call_tool_result()`.
   - `_span_survived_final_text()` verifies the span header, fenced body, line count, and tail line survived clamping and was neither `[COMPACTED]`, `[FOLDED]`, `[PARTIAL]`, `[REDACTED]`, nor `[STALE]`.
   - Verbatim partial excerpts inside a single `bug_localization` response are recorded ONLY under that single response's ephemeral `family_id` (`family_only=True`) so repeat handle expansion on that exact handle deduplicates without polluting cross-call conversation state or `session_ledger`.
   - `retrieve_task_context()` assigns fresh per-call `family_id`s to item handles and only checks `_was_sent()` under a verified `scope:{session_scope}`.
4. **OpenCode cross-surface safety:**
   - OpenCode's plugin (`ontograph.js`) receives true per-conversation `event.sessionID` and continues to track `mcp_observe` / `native_read` / `file_mutated` / `compaction` safely in `SharedSessionLedger` per conversation, while MCP STDIO fails open whenever no conversation ID is sent on the MCP wire.

## 4. Regression Coverage

Verified in [test_phase_p3_efficiency_and_isolation.py](file:///home/loki/Code/OntoGraph/tests/phase09/test_phase_p3_efficiency_and_isolation.py) and updated cross-phase suites:
- Bare STDIO and bare HTTP `mcp-session-id` fail open (`0` false `"Already in context"`).
- Two independent conversations (`conv-alpha-1`, `conv-beta-2`) and a post-completion fresh conversation (`conv-gamma-3`) sharing one persistent `Client(srv)` connection remain 100% isolated.
- 6 concurrent conversations (`ThreadPoolExecutor`) experience zero cross-talk.
- Verified same-conversation duplicate calls deduplicate cleanly and reallocate budget.
- Interval merging (`1..3` + `4..7` covers `2..6`; `1..3` does NOT cover `1..7`).
- Live disk modification invalidates `_scope_symbols`, `_sent`, and `session_ledger`.
- Context compaction (`advance_epoch`) resets visibility cleanly.
- Clamped/truncated/redacted/folded/compacted spans are never recorded as delivered or `complete_original`.
- Live STDIO smoke test against `/home/loki/memos-ontograph` confirmed `ALREADY_IN_CTX_1=False` and `ALREADY_IN_CTX_2=False` across back-to-back calls on one persistent STDIO process.

## 5. Before / After Impact

| Metric | Phase P.2 (`V0`) | Phase P.3 (`V1`–`V7`) |
| --- | ---: | ---: |
| False cross-session dedup on fresh STDIO conv | `100%` (4/5 live Memos trials; 11/11 offline probe) | **`0.0%`** (0/11 offline, 0/2 live STDIO probe) |
| Cross-call leak via `mirror_default_scope` / `context.py` | Present | **Eliminated** |
| Pre-clamp / redacted delivery corruption | Possible | **Blocked by `_span_survived_final_text`** |

## 6. Known Limitations

- Because OpenCode's current MCP STDIO client does not attach `event.sessionID` to MCP `_meta` headers, MCP-side cross-call deduplication intentionally remains disabled (fail-open) on bare STDIO in OpenCode; within-conversation native file-read deduplication is instead provided by the OpenCode plugin (`ontograph.js`) using OpenCode's verified `event.sessionID`. If MCP clients begin sending standard `_meta.conversation_id` or `x-ontograph-conversation-id`, MCP-side conversation-scoped deduplication activates automatically without code changes.
