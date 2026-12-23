# Phase 4E Universal MCP Server Contract (`mcp==2.4.0`, spec `2026-07-28`)

Status: Implemented on branch `phase4`. Read-only, client-independent, local-first.

## Protocol & Transports

- **SDK:** Official Python MCP SDK **`mcp==2.4.0`** (`mcp-types==2.4.0`), pinned in `pyproject.toml` optional extra `[project.optional-dependencies] mcp` and locked in `uv.lock`. No custom JSON-RPC or MCP protocol stack.
- **Protocol Revisions:** Supports latest stable **`2026-07-28`** (stateless core, `server/discover`, cache hints on `tools/list` and `server/discover` with `ttl_ms=300000`) and automatic legacy handshake negotiation (**`2025-11-25`** verified with `mcp==2.4.0` `Client(..., mode="legacy")`; `output_mode="auto"` falls back to compact `TextContent` for pre-`2025-06-18` clients such as `2025-03-26`, and `--output-mode text` forces it explicitly).
- **Transports:**
  - `stdio` *(default)* — zero open ports; operational logs forced to `stderr` (or `--log-file`) with Python `stdout` redirected to `stderr` so wire frames stay strictly valid JSON-RPC.
  - `streamable-http` — `stateless_http=True`, `json_response=True`, default bind `127.0.0.1:8765/mcp`, DNS-rebinding `Host` (`421`) and `Origin` (`403`) validation enabled via `TransportSecuritySettings`, `x-content-type-options: nosniff`, `cache-control: no-store`, bounded request body (`2 MiB` default, `8 MiB` hard cap), sliding-window rate limit (`120 req/min` default), bounded concurrency semaphore (`8` default), per-request timeout (`30 s` default), and non-sensitive `/healthz`.
- **Legacy SSE:** Not enabled by default (not required for modern clients).
- **Optional client features:** Does **not** depend on client-provided roots, sampling, or elicitation.

## Seven Core Read-Only Tools

All 7 tools carry `ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)` and strict Pydantic input validation (`extra="forbid"`).

1. `get_codebase_context` — bounded architecture overview (Phase 4C → `ontograph-pack-v1`).
2. `get_task_context` — task-aware development/refactoring context (`use_bug_ranker=False`; never loads `torch`/`lightgbm`).
3. `locate_bug` — diagnostic distillation (Phase 4B) + lazy ranker routing (Phase 4A: `fast` tuned LightGBM, `graph` compact GNN, `light` deterministic C1 fallback). Explicit `degraded` reporting on fallback.
4. `find_symbol` — exact/partial symbol definitions with ambiguity metadata.
5. `trace_dependencies` — `mode="trace"` (dependency neighborhood) or `mode="impact"` (incoming blast radius & tests).
6. `expand_context` — progressive expansion of opaque snapshot-bound handles via Phase 4D `BudgetedExpansionStore`.
7. `get_index_status` — readiness, freshness, revision, coverage, and available inference modes (`caps`).

No legacy public MCP tools (`localize_and_prune`, `get_repo_context`) existed in this repository prior to Phase 4E.

## Output Delivery & Payload Non-Duplication

Every intelligence response passes through Phase 4D `ontograph-pack-v1` (default profile: `balanced` = `1,600` est reference tokens / `4,800` UTF-8 bytes; also `minimal` = `800`, `deep` = `3,200`, custom `[128, 16384]`).

- `output_mode="auto"` *(default)*:
  - Negotiated protocol `>= "2025-06-18"` (including `"2026-07-28"`): returns `structured_content=doc` with `content=[]` — zero duplication on the wire.
  - Legacy protocol `< "2025-06-18"` (e.g., `"2025-03-26"`): returns compact JSON `TextContent` with `structured_content=None` — zero duplication.
- `output_mode="text"` / `output_mode="structured"`: explicit overrides if a host adapter prefers one representation.
- Token accounting (`tok.m="est_utf8_div3"`, `tok.x=false`) is an **approximate conservative UTF-8 byte estimate**, not an exact LLM tokenizer count.

## Authorization & Remote Security Policy

- **Workspace confinement:** Configured strictly via `--workspace` at server startup. Client-supplied paths and MCP `roots` never grant authorization. Rejects `..`, absolute outside paths, symlink escapes, remote URIs, NUL bytes, and excluded credential/secret files (`.env`, `.env.*` except templates, `*.pem`, `*.key`, `id_rsa*`, `*credentials*.json`, `.git/`, `.ssh/`, etc.).
- **Expansion handles:** Opaque, unpredictable (`secrets.token_urlsafe(12)`), TTL-bound, workspace-bound, snapshot/generation-bound, and `principal_id`-bound on authenticated HTTP requests.
- **Non-loopback Streamable HTTP:** **Refused by default** unless all three are supplied: `--allow-non-loopback`, `--tls-terminated` (external HTTPS terminator), and OAuth/JWT RS/ES verifier settings (`--issuer-url`, `--resource-server-url`, and `--jwks-url` or `--jwt-public-key-env`, with `validate_token_resource=True`, `exp`/`iss`/`aud` required, `alg=none` rejected). Static bearer env-var tokens (`--token-env`) are strictly loopback-only (`hmac.compare_digest`) and never accepted for non-loopback exposure.
- **Zero telemetry:** No outbound telemetry or external API calls by default.

## Limitations

- Non-loopback production OAuth IdP end-to-end deployment has not been tested against a live external IdP; non-loopback remains disabled unless operator-configured.
- Native Windows filesystem authorization (reparse points/junctions/ACLs) is not verified in this Linux session; CI matrix skeleton provided in `.github/workflows/mcp-compat.yml`.
- Conservative `est_utf8_div3` accounting diverges on multi-byte Unicode, minified code, and heavy JSON escaping (characterized in `reports/phase04/phase04e_benchmarks.json`).
- Process-local expansion handles live in server memory; horizontal multi-replica HTTP deployment would require a shared handle store.

## Phase 5A Addendum (Branch `phase5a`)

See full contract in [`phase05a_mcp_efficiency_and_auto_routing.md`](phase05a_mcp_efficiency_and_auto_routing.md).

- **Semantic-default dependency traversal:** `trace_dependencies` (`mode="trace"`) and `symbol_neighbors` / `dependency_edges` expansion handles exclude structural `CONTAINS`/`REV_CONTAINS` and symmetric `CO_CHANGE` edges by default to prevent repository/package-root fan-out. Pass `relations=["CONTAINS"]` explicitly when structural containment is needed. Empty traces return concise `note="no_static_callers_found_not_proof_of_none"`.
- **Inverse-edge cycle fix:** `trace_dependencies` orients edges in canonical forward direction for cycle detection and excludes `CONTAINS`/`CO_CHANGE`, eliminating false 2-node inverse-edge cycles while preserving genuine dependency cycles.
- **Unified expansion store & canonical node identity:** `MCPAppState` injects its single `BudgetedExpansionStore` into `CodebaseIntelligenceService` so every handle emitted across all 7 tools (`items[*].exp` and `cont[*]`) shares the same workspace-, snapshot-, generation-, principal-, and TTL-scoped store. `find_symbol` and `trace_dependencies` emit canonical `symbol_key` keys instead of numeric SQLite `node_id` strings.
- **Hardening & dedup controls:** `find_symbol` accepts `symbol` or alias `query` (rejecting conflicts); `expand_context` tracks sent line intervals per principal and returns `already_sent: true` unless `force=true` (skipping mark on failed reads, truncated responses, or dropped `locate_bug` excerpts); errors attach concise `hint` recovery guidance; `get_index_status` honors `allow_gnn=False` and sanitizes bundle errors.
- **Dynamic `auto` bug-ranking default:** `--bug-mode auto` selects `compact_gnn -> lgb_tuned -> light_c1` lazily (`deg: false` when selecting `light_c1` on zero-ML installs; `deg: true` on explicit `fast`/`graph` fallbacks, invalid bundles, or runtime errors).
- **Progressive retrieval & rank-#1 bug excerpt:** `SERVER_INSTRUCTIONS` and all 7 tool descriptions encourage `balanced` (`1,600` est tokens) as default, `minimal` (`800`) for quick lookups, `expand_context` for targeted drill-down, and `deep` (`3,200`) only when needed. `locate_bug` attaches a bounded (≤360-byte) redacted excerpt for the rank-#1 candidate via a bounded 17-line read probe when budget allows (dropped first under tight budgets, setting `complete: true` only when the full file or enclosing symbol fits unclipped).
- **Large-repo caching & indexed lookups:** `MCPAppState` caches the immutable lease-pinned `GraphReader` and snapshot-keyed `CodebaseContext`; `check_fts_readiness` caches per immutable `gen:N:...` snapshot; SQLite file-node joins drive from `UNIQUE files(path)` into `idx_nodes_file_id`; `retrieve_task_context`, `resolve_exact_anchors`, and `discover_graph_candidates` avoid unnecessary full-table scans. Zero-ML workflows remain free of `torch` and `lightgbm` imports.
