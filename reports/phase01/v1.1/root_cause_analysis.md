# OntoGraph v1.1 — Semantic Correctness Repair: Root Cause Analysis

- **Baseline Commit:** `5131bda` (M21 Phase 1 baseline)
- **Pre-Repair AI Review Commit:** `3c53ff4` (`215/240 = 89.58%` strict `FAIL`)
- **Schema / Policy Compatibility:** Preserved 6 node kinds, 9 forward relation families, 18 directional relation IDs, SQLite schema v2, and OGCSR v1 reader compatibility. Bumped `POLICY_VERSION` to `"1.1.0"` in `src/ontograph/config.py` so stale cached extractions invalidate cleanly on reindex.

## Summary of Systemic Root Causes

| ID | Affected Family | Pre-Repair Failures (of 240) | Systemic Root Cause | Fix Location |
| --- | --- | ---: | --- | --- |
| **RC-1** | `HTTP_LINK` (Express) | `14` (7 inline-only, 7 combined) | Express route extraction did not preserve exact inline/arrow/named handler symbols or middleware arrays; `routes.py` fell back to `owner_qualname` (enclosing `it()`/`before()`/module). | `src/ontograph/extractors/base.py`, `src/ontograph/extractors/javascript.py`, `src/ontograph/resolve/routes.py` |
| **RC-2** | `HTTP_LINK` (Express, FastAPI) | `6` FastAPI + `7` combined Express | Route node keys were globally scoped to package root (`route:root:<METHOD>:<path>`), conflating independent apps, routers, tutorials, and tests exposing identical method+path templates. | `src/ontograph/extractors/python.py`, `src/ontograph/resolve/routes.py` |
| **RC-3** | `HTTP_LINK` (JS/TS HTTP clients) | `4` (`cypress-realworld-app`) | `extract_http_fact_from_call()` matched `.get`/`.post`/etc. calls without verifying Express app/router receiver provenance, misclassifying `axios.create(...)` client calls and `http://localhost:${port}/...` URLs as server routes. `join_route_paths()` also prepended `/` before URL schemes (`GET /http:/:param/...`). | `src/ontograph/extractors/web.py`, `src/ontograph/extractors/javascript.py`, `src/ontograph/resolve/routes.py` |
| **RC-4** | `UI_LINK` (JSX member tags) | `1` (`cmdk`) | `_resolve_handler_symbol()` stripped qualified JSX member prefixes (`Command.Item` → `Item`) and fell back to unrelated same-file symbols (`table.by_file_short[(file_path, member)]`). | `src/ontograph/resolve/routes.py`, `src/ontograph/extractors/javascript.py` |
| **RC-5** | `IMPORTS` → `HTTP_LINK` (JS/TS relative parent root) | `1` regression uncovered during repair (`rev-100-0002`) | `resolve_js_ts_specifier()` omitted `spec == ".."` and `_probe_js_ts_candidates()` rejected `norm == "."` before probing root `index.*` or `package.json` `"main"`, leaving `require('../..')` (`examples/route-separation/index.js`) `UNRESOLVED` and `require('..')` `EXTERNAL`. | `src/ontograph/resolve/imports.py` |

## Detailed Root Cause & Repair Breakdown

### RC-1 — Express Inline Handler Attribution & Middleware Chains
- **Before:** In `test/app.router.js`, `test/app.param.js`, `test/req.route.js`, `test/app.options.js`, and `test/Router.js`, `app.get('/x', function (req, res) { ... })` recorded no per-handler symbol list. When resolving the handler, `routes.py` substituted `owner_qualname`, linking the `ROUTE` node to the enclosing Mocha `it()` or `before()` callback (or the module).
- **Fix:**
  - `ExtractedHttpFact` now carries `handler_exprs`, `receiver_expr`, `receiver_kind`, `router_scope`, and `has_dynamic_leading_segment`.
  - `handle_function_like()` in `src/ontograph/extractors/javascript.py` returns the exact deterministic `qualname` of anonymous function expressions, arrow functions, and named handler expressions.
  - Express route extraction records every handler/middleware expression (including middleware arrays) without double-visiting `args_node`. Dynamic expressions (e.g., `makeHandler()`) record `"<dynamic>"`.
  - `src/ontograph/resolve/routes.py` never falls back to `owner_qualname` for Express `server_route` facts; unresolved/dynamic handlers emit an `UNRESOLVED` `http_handler` reference site, and preceding handlers emit `HTTP_LINK/middleware` edges.
- **Verification:** `test_r1_express_inline_arrow_named_middleware_and_no_enclosing_fallback` verified red before fix, green after.

### RC-2 — Global Route Identity Conflation & Application Isolation
- **Before:** Both Express and FastAPI built `ROUTE` keys using only `pkg_root or "root"`, HTTP method, and normalized path (`route:root:<METHOD>:<path>`). In `fastapi` (`3,075` files), independent `docs_src/` tutorials and `tests/` files collapsed onto the same `ROUTE` nodes (e.g., `GET /items/:param` linked to unrelated tutorial files). The same happened across Express test files and independent `app1`/`app2` instances.
- **Fix:**
  - Tracked per-scope Express bindings (`express()`, `Router()`, `express.Router()`, `new Router()`) in `javascript.py` and FastAPI bindings (`FastAPI(...)`, `APIRouter(...)`) in `python.py`.
  - `_compute_router_app_owners()` propagates root app ownership and mounted prefixes cycle-safely across Express `app.use(prefix, router)` and FastAPI `app.include_router(router, prefix=...)`.
  - `_format_app_service_ns()` constructs deterministic app-aware namespaces:
    ```
    route:<pkg>::<app_file>#[<scope>:]<app_var>:<METHOD>:<normalized_path>
    ```
    Next.js file-system routes remain scoped by `pkg_root or "root"` (App/Pages router files already own unique paths per package).
  - Client HTTP requests matching multiple distinct application namespaces emit `ResolutionTier.AMBIGUOUS` (`trusted=False`) instead of guessing.
- **Ontology / Key Migration Note:** Persistent ontology remains unchanged (6 node kinds, 9 forward families, 18 directional IDs, schema v2). Only `ROUTE` `symbol_key` strings gained app-instance scoping (`<pkg>::<app_file>#[<scope>:]<app_var>`). `POLICY_VERSION` bumped to `"1.1.0"` triggers automatic re-extraction and clean snapshot rebuild on next sync. `original_sample_comparison.json` tracks all `10` preserved Express/FastAPI edges that migrated cleanly to app-scoped route keys as `CORRECT_MIGRATED_KEY`.
- **Verification:** `test_r2_app_and_service_route_isolation_and_ambiguity` verified red before fix, green after.

### RC-3 — HTTP Client vs. Server Discrimination & URL Normalization
- **Before:** In `cypress-realworld-app`, `httpClient = axios.create(...)` in `src/utils/asyncUtils.ts` was called from XState machines with `http://localhost:${backendPort}/transactions/public`. The extractor treated `httpClient.get(...)` and `.post(...)` as Express server routes, and `join_route_paths()` prefixed `/` onto `http://...`, generating bogus `ROUTE` nodes like `GET /http:/:param/transactions/public` and yielding `0` real frontend→backend bridges.
- **Fix:**
  - `src/ontograph/extractors/web.py` added `classify_url_origin()` (`relative` / `local` / `external`) and `has_dynamic_leading_path_segment()`, stopped `join_route_paths()` from prepending `/` onto `http://`/`https://`, handled `axios({ method, url })`, excluded `.interceptors.*.use`, rejected full-URL schemes / non-`/` paths / literal-object 2nd args from `server_route`, and emitted `maybe_http_client` candidates for cross-file resolution.
  - `src/ontograph/extractors/javascript.py` tracks `http_client_bindings` (`axios.create({ baseURL })`) and `res.compound_exports`, while `src/ontograph/index/delta.py` includes `http_client_bindings`, `express_bindings`, and `compound_exports` in `exports_digest` so incremental changes propagate correctly.
  - `_build_axios_client_map()` in `routes.py` propagates exported `axios.create` bindings across imports and barrel re-exports, establishing `ROUTE_MATCH` (`axios_route_match`) for unique local/relative routes, `EXTERNAL` for non-local origins, `UNRESOLVED` (`dynamic_route_segment`) for dynamic leading segments, and `AMBIGUOUS` for multi-app collisions.
- **Verification:** `test_r3_http_client_vs_server_discrimination_and_url_normalization` and `test_r5_incremental_route_and_client_mutations_equal_fresh` verified red before fix, green after. On `cypress-realworld-app`: bogus frontend routes dropped to **`0`**, and real frontend→backend bridges rose from **`0` to `12`**.

### RC-4 — JSX Qualified Member Resolution
- **Before:** In `cmdk` (`website/components/cmdk/vercel.tsx:160`), component `Item` returned `<Command.Item>`. `_resolve_handler_symbol()` fell back to stripping `Command.` and matched bare local `Item`, producing a false self-edge `Item -> Item`.
- **Fix:**
  - Removed the prefix-stripping fallback (`table.by_file_short[(file_path, member)]`) from `_resolve_handler_symbol()`.
  - Preserved qualified resolution for namespace imports (`import * as Icons` → `<Icons.Logo />`), compound component assignments (`Card.Header = Header` → `<Card.Header />`), CJS object exports (`user.view`), and explicit `this.<member>` only for `event_binding`. External imports terminate immediately with `None`.
  - Legitimate self-recursion (`<TreeNode />` inside `TreeNode`) remains preserved.
- **Verification:** `test_r4_jsx_qualified_member_resolution_and_self_recursion` verified red before fix, green after.

### RC-5 — JS/TS Relative Parent Root Directory Import Resolution
- **Before:** After applying RC-1..RC-4, re-evaluating the 240-item original regression sample caught exactly one `REGRESSED_LOST` edge: `rev-100-0002` (`express/examples/route-separation/index.js`, `GET /user/:id -> user.view`). Inspection showed `var express = require('../..')` resolved to `UNRESOLVED` (`missing_local_module`), because `resolve_js_ts_specifier()` omitted `spec == ".."` and `_probe_js_ts_candidates()` returned `None` whenever `norm == "."` before probing root `index.*` or `package.json` `"main"`. `_is_verified_express_fact()` therefore rightly rejected the unverified `express` binding.
- **Fix:**
  - Updated `_probe_js_ts_candidates()` in `src/ontograph/resolve/imports.py` to probe `index{ext}` when `norm == "."` while still rejecting `norm == ".."` / `norm.startswith("../")` (preventing repo-root escapes).
  - Updated `resolve_js_ts_specifier()` to accept `spec in (".", "..")` and fall back to `_resolve_package_exports(pkg_dir, "", contents, known_files)` for directory imports with `package.json` `"main"` / `"exports"`.
- **Impact:** Restored `rev-100-0002` (`REGRESSED_LOST: 0`), lifted Express `HTTP_LINK` edges from `40` (`35` handle + `5` middleware) to `230` (`212` handle + `18` middleware), lifted `express` `trusted_internal_sites` from `417` to `513`, and also improved `mocha` (`1,692 -> 1,712` trusted sites) and `click` (`2,137 -> 2,190` trusted sites) via cleaner directory import resolution.
- **Verification:** `test_r6_relative_parent_root_directory_import_resolution` verified red before fix (`'../..'` = `UNRESOLVED`, `'..'` = `EXTERNAL`), green after.
