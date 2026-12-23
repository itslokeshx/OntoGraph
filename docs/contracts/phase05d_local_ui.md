# Phase 5D Implementation Contract — Premium Local Setup & Runtime Management UI

Status: Implemented on branch `phase5a` (after Phase 5C commit `8c220c8`, verdict `PASS_WITH_WARNINGS`; pre-merge into `main`).

## Architecture Decision (Section A)

- **Stack:** Self-contained static HTML/CSS/vanilla JS (`src/ontograph/ui_assets/`) served by the existing `starlette` + `uvicorn` dependencies (`[mcp]` extra) via `ontograph ui`.
- **Rejected:** Electron, Tauri, new frontend frameworks, cloud backends, external CDNs/fonts, external LLM calls, and telemetry.
- **Zero new dependencies:** `pyproject.toml` and `uv.lock` remain untouched.

## Visual Language (Section B)

- Light: `#F7F7F2` background, `#FFFFFF` surface, `#191918` primary text, `#666661` secondary text, `#E3E2DB` border.
- Dark: `#151514` background, `#1D1D1B` surface, `#F3F2ED` primary text, `#A5A49C` secondary text, `#33332F` border.
- Restrained semantic green, amber, and red for real operational states only; zero purple-blue gradients, zero decorative dashboards, zero fake metrics.
- Offline system editorial serif headings, sans-serif UI text, monospace commands/receipts, responsive desktop & mobile layouts, WCAG AA contrast.

## Security Guarantees (Section G)

1. **Loopback-only binding:** Refuses any non-loopback `--host`.
2. **DNS-rebinding & CSRF defenses:** Strict `Host` check (loopback + exact port), `Origin` check, `Sec-Fetch-Site` check, startup CSPRNG session token delivered via client-only URL fragment (`/#token=...`, immediately stripped via `history.replaceState`), exchanged via `POST /api/auth/session` into an `HttpOnly; SameSite=Strict` cookie + `X-OntoGraph-CSRF` header verified with `hmac.compare_digest` on all mutating routes.
3. **Strict CSP & privacy headers:** `default-src 'self'`, `script-src 'self'`, `style-src 'self'`, `frame-ancestors 'none'`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`.
4. **No arbitrary FS / source / secret exposure:** Authorized repos persisted in private `ui_authorized_repos.json` (`0600`), validated against `$HOME`, `/`, symlinks, and `--allowed-root`. IDE status checks inspect only OntoGraph's own server entry presence/match — never returning unrelated server definitions or API keys.

## Functional Scope (Sections C–F)

- **5-Step Guided Onboarding:** Runtime verification -> IDE connect/repair/disconnect (with unified diff preview & confirmation) -> Authorize repository -> Build/reuse index (live progress, pause/resume/cancel) -> Live STDIO handshake verification.
- **Dashboard:** Real runtime health, 5-state ranker availability, connected IDEs, authorized repos, active lifecycle progress & qualified ETA, freshness, snapshot generation, disk/RSS resource usage (unavailable metrics marked honestly), recent sanitized errors.
- **Repository Management:** Add/remove authorized repo (remove requires confirmation; never deletes index/source files), pause/resume/reindex/force-reindex (force requires confirmation), inspect exclusion policy, open diagnostics.
- **Troubleshooting:** Plain-English guidance for model unavailable, index building, IDE disconnected, and workspace unresolved; raw technical details collapsible on demand.
