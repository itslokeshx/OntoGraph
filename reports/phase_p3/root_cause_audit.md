# OntoGraph Phase P.3.0 — Deep Forensic Root-Cause Audit

- **Branch:** `perf/bug-localization-efficiency` (`HEAD` at audit: `672f9f3`; `src/ontograph/` unchanged since Phase P.2 `1d90cbe`)
- **Primary audited cohort:** `usememos/memos` (`results/memos/with/` vs `results/memos/without/`, `openai/gpt-6-luna` medium, `n = 5` each, full per-request telemetry in [session_forensics.json](session_forensics.json))
- **Secondary contrast cohort:** `drizzle-team/drizzle-orm` (`results/drizzle-orm/`, `n = 4` each)

## 1. Reconciled Benchmark Summary (`usememos/memos`, `n = 5` per arm)

| Metric | Without OntoGraph (`/home/loki/memos-native`) | With OntoGraph (`/home/loki/Code/OntoGraph/Testing/memos`) | Delta |
| --- | ---: | ---: | ---: |
| **Provider Total Tokens (`info.tokens`)** | `1,056,996` (mean `211,399.2`) | `1,133,350` (mean `226,670.0`) | **`+7.22%`** |
| **Message-Sum Total Tokens** | `1,054,359` (mean `210,871.8`) | `1,130,679` (mean `226,135.8`) | `+7.24%` |
| **Fresh Input Tokens (`info.tokens`)** | `171,828` | `100,814` | **`-41.33%`** |
| **Cached Input Tokens (`cache.read`)** | `876,670` | `1,024,620` | **`+16.88%`** |
| **Model Requests** | `42` (mean `8.40`) | `68` (mean `13.60`) | **`+61.90%`** |
| **Total Tool Calls** | `109` (`3.14` tools/turn) | `85` (`1.40` tools/turn; `71` MCP) | `-22.02%` |
| **Native File Reads** | `63` | `6` | **`-90.48%`** |
| **Tool Output Bytes** | `455,647 B` | `187,614 B` | **`-58.82%`** |
| **Forced Calls (`force=true`)** | `0` | `44` | `+44` |
| **False `"Already in context:"` hits** | `0` | `20` (4/5 initial `locate_bug` calls) | `+20` |
| **Turn-1 Prompt Tokens** | `8,508` | `10,619` | **`+2,111` (+24.8%)** |
| **Median Requests to Both Bug Excerpts** | `5` (native) | `10` (OntoGraph) | `+5` reqs |
| **Active LLM Latency (mean)** | `54.59s` | `64.55s` (MCP tools: `4.12s`) | `+18.25%` |
| **Wall-Clock Latency (mean)** | `81.83s` | `187.62s` (4 concurrent launches; solo Trial #5: `72.3s`) | `+129.3%` |

## 2. Independent Database Verification of the Inherited `AGENTS.md` Confound

Querying OpenCode's live SQLite store (`~/.local/share/opencode/opencode.db`, tables `instruction_state` + `instruction_blob`) directly for the exact 10 Memos session IDs proves byte-for-byte why `turn1_prompt_tokens` jumped by `+2,111` tokens (`10,619` vs `8,508`):

| OpenCode Instruction Key | `memos/with` (`Testing/memos`) | `memos/without` (`~/memos-native`) | Delta |
| --- | ---: | ---: | ---: |
| `core/codemode` | `4,895 B` | `4,895 B` | `0 B` |
| `core/skill-guidance` | `1,399 B` | `1,399 B` | `0 B` |
| `core/environment` | `194 B` | `162 B` | `+32 B` |
| `core/mcp-guidance` | `303 B` (`ontograph` 146 B + `rune`) | `99 B` (`rune` only) | `+204 B` |
| `core/instructions` | **`22,134 B`** (2 files!) | **`14,872 B`** (1 file) | **`+7,262 B`** |

Specifically, `core/instructions` in `memos/with` loaded **two** `AGENTS.md` files:
1. `/home/loki/Code/OntoGraph/Testing/memos/AGENTS.md` (`14,974 chars`: Memos's `14,592 chars` + OntoGraph's `382 chars` block).
2. **`/home/loki/Code/OntoGraph/AGENTS.md` (`6,655 chars` ≈ `~1,606` tokens/turn)** — inherited solely because `Testing/memos` was nested inside the OntoGraph repository, whereas `~/memos-native` has no ancestor `AGENTS.md`.

Across `68` model requests (`13.6` turns/trial), this single benchmark confound injected **`~109,208` extra tokens (`~21,842` tokens/trial)** before OntoGraph executed a single tool. Legitimate OntoGraph prefix overhead (3 direct compact MCP tool schemas + `SERVER_INSTRUCTIONS` 146 B + `AGENTS.md` 382 B rules + 31-char guided prompt line) is only **`~505` tokens/turn** (verified independently by `drizzle-orm` where both arms shared the same directory: `7,293 - 6,788 = +505` tokens).

## 3. Complete Root-Cause Matrix (Confirmed Implementation Defects vs Hypotheses/Confounds)

| ID | Category | Exact Source Location | Confirmed Mechanism & Reproduction | Measured Impact (Memos `n=5`) | Generalized Fix (Phase P.3) |
| --- | --- | --- | --- | --- | --- |
| **RC-1** | **Confirmed Bug (P.3.1)** | `src/ontograph/mcp/server.py:_session_scope` (L245–260), `_persistent_session_key` (L183–212); `handlers.py:handle_locate_bug` (L1696–1767); `planner.py:plan_evidence_bundle` (L195–196) | Persistent STDIO (`opencode-cli serve --service`) reuses one process for all conversations under `stdio:{id(state)}`. Trial #1 cached `oauth2.go`; Trials #2–#5 got `"Already in context"` on Turn 1, setting `dedup_repeat=True`, dropping candidates `< 0.50 * orig_prim_score`, and slashing `eff_budget` to `2,000 B`. | Clean Trial #1: **`168,526`** tok (`10` turns, `5/5` findings). Poisoned Trials #2–#5: **`240,538`** avg (`+42.7%`, `14.5` turns, `44` `force=true` calls). | Separate `workspace_id`, `transport_id`, `conversation_id`, `visibility_epoch`. Fail-open unless a **verified per-conversation identity** is present (neither STDIO nor bare HTTP `mcp-session-id` suffices). |
| **RC-2** | **Confirmed Bug (P.3.1)** | `src/ontograph/context_packing/expansion.py:is_symbol_delivered` (L537–582), `record_delivered_symbol_span` (L498–535) | `is_symbol_delivered` returns `hit` without verifying `prev_ls <= line_start and prev_le >= line_end`; `record_delivered_symbol_span` overwrites prior ranges instead of merging intervals. | Partial snippet delivery (e.g., `259-327`) suppresses full symbol requests (`259-622`). | Store merged interval lists and require full containment across merged ranges before deduplicating. |
| **RC-3** | **Confirmed Bug (P.3.1)** | `src/ontograph/mcp/handlers.py` (L854, L2784, L3120, L3320, L3415); `mcp/server.py` (L846, L876, L907, L918, L1055); `markdown_renderer.py` (L533–548) | `record_packed_delivery()` runs **before** final Markdown rendering, docstring compaction (`COMPLETE -> COMPACTED`), and `clamp_inline_markdown()`, marking truncated/compacted spans as delivered. | Clamped or compacted spans become falsely suppressed on follow-up calls. | Record delivery strictly **after** rendering & clamping using only verbatim, unredacted, unfolded, uncompacted spans present in final `TextContent`. |
| **RC-4** | **Confirmed Bug (P.3.2)** | `src/ontograph/retrieval/lexical.py:is_test_path` (L1213–1224); `inference/engine.py` (L1284–1312) | `is_test_path()` only checks `_test.py` (misses `*_test.go`, `*Test.java`, `*_test.rs`, `*_spec.rb`, `*Test.cs`, `*Test.php`, `*_test.cpp`, generated `*.pb.go`). Go test files got `vals[35]=0.0` (production) and displaced production files into `#1/#2` (`oauth2_test.go`, `configuration_test.go`). | Displaced `CreateIdentityProviderDialog.tsx`, `identityprovider.go`, `auth_service_sso.go` in 4/5 trials. | Centralized `source_classifier.py` covering 12 languages + 9 categories (`PRODUCTION`, `TEST`, `GENERATED`, `FIXTURE_MOCK`, `EXAMPLE_TUTORIAL`, `DOCS`, `CONFIG_MIGRATION`, `TYPE_DECLARATION`, `VENDOR`), respecting anchors & explicit intent. |
| **RC-5** | **Confirmed Bug (P.3.3–3.4)** | `src/ontograph/mcp/handlers.py` (L1000, L1575–1693, L1770–1838); `context_packing/planner.py` (L81–335); `context_packing/graph_evidence.py` (L152–455) | Hard `rank <= 5` seeding, aggressive `high_confidence` single-file cap, local byte-only utility (ignoring follow-up prefix-replay cost), and unpenalized anonymous prop callbacks (`<onChange@...>`) starve connected callers/callees and secondary architectural subtrees. | Median `10` requests to obtain both buggy excerpts vs `5` native; `4/5` OntoGraph trials missed 1/5 causal links. | Request-cost-aware planning objective modeling follow-up prefix replay cost, wider production seeding, bidirectional caller/callee inclusion, multi-subtree diversity, and selective demotion (not deletion) of query-irrelevant anonymous UI callbacks. |
| **RC-6** | **Confirmed Bug (P.3.5)** | `src/ontograph/context_packing/markdown_renderer.py` (L680–682, L773–774, L895–896); `mcp/handlers.py` (L2753, L3034, L3063–3090, L3269–3274); `mcp/server.py` (L820–835, L888–923, L956); `expansion.py` (L937–947) | (a) Continuation handles printed as opaque hashes (`exp_...`) forcing blind expansion of `frontend.go` & tests; (b) hard 40-line handle minting (`start+39`) & `2,400 B` symbol cap forced 3 sequential calls on `CreateIdentityProviderDialog.tsx`; (c) unconditional `refs_exp`/`dependency_edges` handles minted for 0-edge nodes (`18` `no_static_callers_found` hits); (d) `server.py:956` silently dropped handle #4 (`raw_handles[:3]`); (e) `inspect_symbol(..., include_deps=True)` traced raw `sym_name` without `path_hint` and even on `NO_MATCH`. | `11` dead turns (`180,639` tokens = `36,128`/trial); `36` `expand_context` + `28` `inspect_symbol` calls serialized at `1.40` tools/turn. | Semantically labeled continuations (`handle [src|deps] path:lines sym — why`), symbol-aligned handle windows, omit 0-edge handles (inline `<=5` edges), honor up to 6 batch handles with proportional budgets, skip deps on `NO_MATCH`, and bind deps to resolved `symbol_key`. |
| **RC-7** | **Confirmed Bug (P.3.6)** | `src/ontograph/intelligence/symbols.py:find_symbols_detailed` (L183–207), `_symbol_behavioral_rank` (L92–119); `extractors/universal_tags.py` (L610–616) | (a) `alt_pats` fallback drops `path_hint`, returning unrelated dialogs (`QuickFindDialog.tsx`); (b) Go structs indexed twice (`class` + `type`) at identical byte spans causing fake 4-way ambiguity; (c) generated `proto/gen/*.pb.go` files drown `server/api/idp_service.go` (25 matches). | Dead Turn 13 (`18,115` tok) in Trial #5; fake ambiguity blocked inline code on `OAuth2Config`, `IdentityProvider`, `CreateIdentityProvider`. | Preserve `path_hint` in `alt_pats` fallback (+ file outline on 0 matches), deduplicate identical-span Go `class`/`type` nodes (both extractor & query-time), and downrank `GENERATED`/`TEST` below unique `PRODUCTION` implementations. |
| **RC-8** | **Confirmed Bug (P.3.3/Sec)** | `src/ontograph/inputs/security.py:_ENV_SECRET_RE` (L19–26, L109–126); `retrieval/diagnostics.py:is_benign_secret_or_type` (L113–126) | Unquoted member-access code `ClientSecret: p.config.ClientSecret,` redacted to `ClientSecret: [REDACTED],` (`13` redacted outputs), triggering `[REDACTED]` warning banners and blocking `complete_original` in `session_ledger`. | Forced re-reads and broke session dedup on `oauth2.go` & `CreateIdentityProviderDialog.tsx`. | Narrowly exempt strict unquoted dotted receiver-attribute paths (`^[a-z_][a-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+(\(\))?$`) with zero literal/token characters while keeping all real secrets 100% redacted. |
| **RC-9** | **Confirmed Bug (P.3.7)** | `src/ontograph/mcp/server.py:SERVER_INSTRUCTIONS` (L51–54); `markdown_renderer.py` (L455–465); `mcp/client_configs.py:generate_ide_rules` (L97–121) | Unconditional `"never stop on [PARTIAL]"` + edit-oriented warning banner causes models performing read-only localization to expand peripheral `[PARTIAL]`/`[FOLDED]` spans unnecessarily. | Extra tail turns expanding non-causal files. | Task-aware guidance: stop once causal path is verified for diagnosis; strictly require complete/unfolded/unredacted spans before code edits. |
| **RC-10** | **Benchmark Confound** | Workspace placement (`Testing/memos` inside `~/Code/OntoGraph/`) & concurrent launches (`13:15:24–13:15:30`) | Inherited `OntoGraph/AGENTS.md` (`+1,606` tok/turn = `+21,842` tok/trial); 4 simultaneous runs caused `~130–175s` API queuing (solo Trial #5 was `72.3s` vs Native `81.8s`). | `+21,842` tok/trial artificial penalty + `+115s` queuing artifact. | Equivalent sibling workspaces (`/home/loki/memos-ontograph` vs `/home/loki/memos-native`), verified via `opencode.db` `instruction_state`, sequential trials only. |

## 4. Separation From Model Behavior & Variance
- **Model behavior:** GPT-6 Luna naturally batches native `grep`/`read` calls (`3.14` tools/turn) because file paths/patterns are independent, whereas opaque `exp_...` handles and `"Already in context"` retries structurally forced serial dependency chains (`1.40` tools/turn; `1.00` in Trial #4).
- **Benchmark variance:** Even Native varied `2.2×` (`129,876` to `289,782` tokens, `6` to `11` turns) depending on whether initial `grep` hits surfaced `CreateIdentityProviderDialog.tsx` on Turn 1 vs Turn 3.
