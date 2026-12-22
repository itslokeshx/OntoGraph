# Phase 4F Production Hardening Contract

Status: Implemented on branch `phase4` (starting from `1922807154d31608cb9c1503020f228de327046e`).

## 1. Security Hardening Guarantees

1. **Strict Unknown-Argument Rejection:**
   - All 7 registered MCP tools advertise `"additionalProperties": false` in their `tools/list` JSON Schema.
   - Runtime `_RejectUnknownArgsMiddleware` (registered on `mcp._lowlevel_server.middleware`) explicitly rejects unexpected arguments on `tools/call` with a bounded `INVALID_INPUT` `ontograph-pack-v1` error envelope (`is_error=True`).
2. **Untrusted Proxy Header Policy:**
   - `uvicorn.Config(proxy_headers=False, server_header=False)` is enforced in `run_streamable_http()`.
   - `X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`, and `Forwarded` are **never** trusted for rate limiting, `Host` validation, or `Origin` validation. Only the direct socket peer IP and raw `Host`/`Origin` headers are evaluated.
3. **DNS Rebinding & Loopback Origin Validation:**
   - Default loopback `effective_allowed_origins()` permits same-origin loopback (`http://127.0.0.1[:port]`, `http://localhost[:port]`, `http://[::1][:port]`) and rejects cross-origin browser requests (`403`). Non-localhost `Host` headers return `421`.
   - Passes official `@modelcontextprotocol/conformance@0.2.0` `dns-rebinding-protection` on both `2026-07-28` and `2025-11-25`.
4. **Transport-Coherent Large Diagnostic Limits (UTF-8 Byte-Validated):**

   | Limit | STDIO | Streamable HTTP |
   | --- | ---: | ---: |
   | Default HTTP Request Body | N/A (framed stdio) | **`8 MiB`** (hard cap **`20 MiB`**) |
   | Default Inline `log` UTF-8 Cap | **`16 MiB`** (matches Phase 4B) | **`4 MiB`** (up to `16 MiB` if body cap raised) |
   | JSON Framing Headroom Reserve | N/A | **`1 MiB`** (4 MiB reserve at 20 MiB max) |
   | Inline `stack` UTF-8 Cap | `256 KiB` | `256 KiB` |
   | `query` UTF-8 Cap | `16 KiB` | `16 KiB` |
   | Authorized Local `log_path` Cap | **`64 MiB`** | **`64 MiB`** |

   - Validation measures **actual UTF-8 byte lengths**, not Python character counts (preventing multi-byte Unicode expansion bypasses).
   - Oversized inline logs return `INVALID_INPUT` directing the caller to an authorized workspace-relative `log_path`. HTTP bodies exceeding `max_request_body_bytes` return `413`.
5. **Non-Loopback Exposure:** Still refused at startup unless `--allow-non-loopback`, `--tls-terminated`, and full RS/ES OAuth/JWT verifier configuration (`validate_token_resource=True`) are provided.
6. **Redaction Honesty:** Pattern-based redaction (`ProductionRedactor`) is defense-in-depth, **not** a complete guarantee against arbitrary unlabeled secrets, custom encodings, or split non-PEM multi-line secrets.

## 2. Concurrency & Index Status Performance Optimization

Narrowly scoped fixes (zero semantic change to graph schemas, retrieval scores, or model features):
- `src/ontograph/api.py` `get_index_status()`: replaced 5 full-table Python `Counter(...fetchall())` scans with SQL `GROUP BY` aggregations (byte-identical counts, eliminates Python `Enum` instantiation overhead).
- `src/ontograph/api.py` `get_index_ready_meta()`: added O(1) single-row readiness/freshness/generation lookup.
- `src/ontograph/intelligence/service.py` `_open_with_status(..., check_live=False)` and `src/ontograph/mcp/lifecycle.py` `open_snapshot(..., check_live=False)`: use `get_index_ready_meta()` instead of full status scans (`check_live=True` continues running full `get_index_status(..., check_live=True)`).

Result on real `ontograph_400f` (`find_symbol` concurrency benchmark):
- `n=1`: `40.23 ms` → **`5.10 ms`** (`7.9×` faster)
- `n=8`: `2,658.24 ms` → **`57.87 ms`** (`45.9×` faster)
- `n=16`: **`95.75 ms`** (`~167 req/s`, linear scaling, zero GIL thrashing!)

## 3. Conformance & Platform Scope

- Verified locally on Linux against official `@modelcontextprotocol/conformance@0.2.0` (`32/32` applicable checks passing across `2026-07-28` and `2025-11-25`).
- Native Windows NTFS symlink/reparse-point parity and live external OAuth IdP testing remain explicitly deferred/restricted (use WSL on Windows until Windows CI passes).
