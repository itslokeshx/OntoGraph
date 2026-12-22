# Phase 4F Independent MCP Security Audit

- **Date:** 2026-12-22
- **Scope:** Direct inspection and live adversarial testing of `src/ontograph/mcp/`, `src/ontograph/api.py`, `src/ontograph/intelligence/service.py`, `src/ontograph/inputs/security.py`, and `src/ontograph/workspace.py` at base commit `1922807154d31608cb9c1503020f228de327046e`.
- **Open Critical / High Vulnerabilities in Supported Configuration (local STDIO & loopback Streamable HTTP):** **`0`**

## Findings Caught & Remediated in Phase 4F

| ID | Severity | Finding | Remediation | Verification |
| --- | --- | --- | --- | --- |
| **F-01** | **High** | `uvicorn.Config` defaulted to `proxy_headers=True`, allowing a client on loopback/behind a misconfigured proxy to spoof `X-Forwarded-For` and bypass the sliding-window rate limiter (`[400,400,400,400,400]` instead of `429`). | Set `proxy_headers=False, server_header=False` in `run_streamable_http()` (`src/ontograph/mcp/server.py`) and documented strict untrusted-proxy-header policy. | `test_proxy_headers_untrusted_malformed_json_and_large_http_payloads` — rotating `X-Forwarded-For` now hits `429`; spoofed `X-Forwarded-Host`/`X-Forwarded-Proto` still return `421`/`403`. |
| **F-02** | **Medium** | `MCPServer` auto-generated tool wrappers silently ignored unknown extra arguments (e.g. `unexpected_arg: 123`) instead of rejecting them explicitly. | Added `"additionalProperties": false` to all 7 tool JSON Schemas and registered `_RejectUnknownArgsMiddleware` on `mcp._lowlevel_server.middleware`. | `test_unknown_tool_args_rejected_explicitly_and_schema_advertised` — returns `is_error=True`, `st="INVALID_INPUT"`. |
| **F-03** | **Medium** | `LocateBugArgs.log` bounded Python **character** count (`2,097,152`) instead of UTF-8 byte length, allowing multi-byte Unicode logs to exceed the `2 MiB` HTTP body cap; HTTP `2 MiB` default also conflicted with Phase 4B `16 MiB` inline logs. | Enforced explicit UTF-8 byte-length validation in `schemas.py` and `handlers.py`; defined coherent limits (`STDIO`: `16 MiB`, `HTTP`: `8 MiB` body default / `4 MiB` inline default / `20 MiB` hard cap with `1 MiB` framing reserve; `log_path` up to `64 MiB`). | `test_proxy_headers_untrusted_malformed_json_and_large_http_payloads` — `50K`-line HTTP log passes, `4.35 MiB` UTF-8 CJK log rejected with `INVALID_INPUT` hinting `log_path`, `>8 MiB` HTTP body returns `413`. |
| **F-04** | **Medium** | `effective_allowed_origins()` returned `[]` for loopback HTTP, rejecting valid same-origin `Origin: http://127.0.0.1:<port>` requests (caught by `@modelcontextprotocol/conformance@0.2.0` `dns-rebinding-protection`). | Default loopback `effective_allowed_origins()` permits strictly loopback origins matching `127.0.0.1`, `localhost`, and `[::1]` while still rejecting evil cross-origins (`403`). | Official `conformance@0.2.0` `dns-rebinding-protection` passed `2/2` on both `2026-07-28` and `2025-11-25`. |
| **F-05** | **Medium (Availability/DoS)** | `get_index_status()` loaded all `nodes` and `refs` rows into Python `Counter` loops on every tool call (`2,658 ms` at 8 concurrent `find_symbol` calls on `400f`, worse at 50K files). | Switched to SQL `GROUP BY` aggregations and added O(1) `get_index_ready_meta()` for non-`check_live` reads. | `ontograph_400f` `n=8` dropped `2,658.24 ms → 57.87 ms` (`45.9×` speedup). |

## Verified Attack Surface Checklist

| Attack Vector | Result | Test / Evidence |
| --- | --- | --- |
| Path traversal (`../`, `../../`) | Blocked (`UNAUTHORIZED_PATH`) | `test_mcp_server.py` |
| Symlink file & symlink directory escape outside workspace | Blocked (`UNAUTHORIZED_PATH`) | `test_mcp_server.py`, `test_phase04f_hardening.py` |
| Excluded secrets (`.env`, `credentials.json`, `id_rsa`, `server.key`) | Blocked directly AND excluded from index/context | `test_phase04f_hardening.py` |
| Cross-principal expansion-handle reuse (`bob` using `alice`'s handle) | Blocked (`INVALID_HANDLE`) | `test_oauth_jwt_workspace_and_principal_isolation` |
| Wrong `workspaces` JWT claim | Blocked (`UNAUTHORIZED_PATH`) | `test_oauth_jwt_workspace_and_principal_isolation` |
| Invalid JWT `aud`, `exp`, `alg=none`, missing scope | Blocked (`401`/`403`) | `test_oauth_jwt_workspace_and_principal_isolation` |
| Unknown extra tool arguments | Blocked (`INVALID_INPUT`, `additionalProperties: false`) | `test_unknown_tool_args_rejected_explicitly_and_schema_advertised` |
| Malformed JSON body | Rejected (`4xx`, zero traceback) | `test_proxy_headers_untrusted_malformed_json_and_large_http_payloads` |
| DNS rebinding (`Host`) & cross-origin (`Origin`) | Blocked (`421` / `403`) | `conformance@0.2.0` + `test_mcp_server.py` |
| Spoofed `X-Forwarded-For` / `X-Forwarded-Host` / `X-Forwarded-Proto` | Ignored (`proxy_headers=False`, hits `429`/`421`/`403`) | `test_proxy_headers_untrusted_malformed_json_and_large_http_payloads` |
| Oversized HTTP body (`>8 MiB`) & multi-byte Unicode overflow | Blocked (`413` / `INVALID_INPUT`) | `test_proxy_headers_untrusted_malformed_json_and_large_http_payloads` |
| Prompt-injection text in repo comments & inline logs | Framed `untrusted: true`, zero execution/writes | `test_phase04f_hardening.py` + source SHA-256 unchanged |
| Corrupted `index.db` | Safe bounded error, zero traceback | `test_phase04f_hardening.py` |
| Non-loopback exposure without TLS + OAuth/JWT | Refused at startup | `test_mcp_server.py` |

## Residual Risk Disclosures

- **Pattern-based redaction is incomplete:** `ProductionRedactor` covers known formats (PEM, Bearer/Basic, JWT, AWS/GitHub/OpenAI/Stripe/Slack/GitLab/Google keys, env-var assignments, URL credentials) but cannot detect arbitrary unlabeled secrets or custom encodings.
- **Remote non-loopback OAuth IdP untested live:** Keep non-loopback disabled unless behind verified external HTTPS + OAuth/OIDC IdP with edge rate limiting.
- **Native Windows NTFS security unverified:** Restrict security-parity claims to Linux/POSIX; recommend WSL on Windows until Windows CI passes.
- **Symlink TOCTOU:** `WorkspaceJail.safe_open_read()` and Phase 4B `dir_fd`+`O_NOFOLLOW` protect reads; `validate_relative_path` walks segments before graph lookup (graph lookups read from immutable CAS/SQLite snapshot, never arbitrary live FS).
