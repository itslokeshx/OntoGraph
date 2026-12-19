# AI Pre-Review of the 240-Item Real-Repo Edge Sample

> [!WARNING]
> **This is an AI pre-review, NOT independent human Gate `G1-G` sign-off.**
> The official queue ([`review_queue.jsonl`](./review_queue.jsonl)) remains byte-identical to M12 `reports/phase01/independent_review_queue.jsonl` with `verdict = null`, and Gate `G1-G` remains **`PENDING_INDEPENDENT_REVIEW`**.
>
> Adjudicated outputs are stored separately in [`ai_prereview_queue.jsonl`](./ai_prereview_queue.jsonl) and [`ai_prereview_results.json`](./ai_prereview_results.json).

## 1. Overall Score (Strict Rubric)

| Metric | Value |
| --- | ---: |
| Sampled / Reviewed | `240 / 240` (`100.0%`) |
| `CORRECT` / `INCORRECT` / `UNCERTAIN` / `SKIPPED` | `215 / 25 / 0 / 0` |
| **Precision (95% Wilson CI)** | **`89.58%` (`[85.08%, 92.84%]`)** |
| **Strict `score_review_queue` Result (≥ 95% target)** | **`FAIL`** *(below 95% threshold)* |

## 2. Breakdown by Relation Family & Repository

| Relation / Tier | Correct | Incorrect | Precision | 95% CI |
| --- | ---: | ---: | ---: | --- |
| `CALLS` (`EXACT_BINDING`, `IMPORT_BINDING`, `INHERITED`, `LEXICAL_SCOPE`, `TYPED_MEMBER`) | `158` | `0` | **`100.00%`** | `[97.63%, 100.00%]` |
| `UI_LINK` (`EXACT_BINDING`) | `46` | `1` | **`97.87%`** | `[88.89%, 99.62%]` |
| `HTTP_LINK` (`ROUTE_MATCH`) | `11` | `24` | **`31.43%`** | `[18.55%, 47.98%]` |

| Repository | Correct | Incorrect | Precision | Dominant Defect |
| --- | ---: | ---: | ---: | --- |
| `click` | `30` | `0` | `100.00%` | None |
| `mocha` | `30` | `0` | `100.00%` | None *(2 minor module-level caller notes)* |
| `zod` | `30` | `0` | `100.00%` | None *(1 minor `:component` subtype note on `GET`)* |
| `zustand` | `30` | `0` | `100.00%` | None *(2 minor `:test` subtype notes on `Counter`)* |
| `cmdk` | `29` | `1` | `96.67%` | `<Command.Item>` → `Item` self-render (`rev-104-0016`) |
| `cypress-realworld-app` | `26` | `4` | `86.67%` | `httpClient.get/post` misclassified as `express_route` |
| `fastapi` | `24` | `6` | `80.00%` | Cross-file `route:root:<METHOD>:<path>` collisions |
| `express` | `16` | `14` | `53.33%` | Inline handlers mapped to `it()`/`before()` + route collisions |

## 3. All 25 `INCORRECT` Findings (Grouped by Root Cause)

### Root Cause A — Express inline handlers attributed to enclosing `it()`/`before()` + cross-file route key collisions (`14` items)
- **Inline-only (`7` items):** `rev-100-0004` (`test/app.options.js:40→34`), `rev-100-0008` (`test/app.param.js:306→294`), `rev-100-0012` (`test/app.router.js:649→646`), `rev-100-0016` (`test/app.param.js:18→8`), `rev-100-0020` (`test/req.route.js:11→8`), `rev-100-0024` (`test/app.router.js:758→755`), `rev-100-0028` (`test/Router.js:113→108`).
- **Both cross-file collision AND inline-to-enclosing (`7` items):** `rev-100-0006` (`test/Router.js` → `test/app.router.js:819`), `rev-100-0010` (`examples/route-separation/index.js` → `test/app.request.js:79`), `rev-100-0014` (`examples/route-separation/index.js` → `test/app.response.js:25`), `rev-100-0018` (`test/Router.js` → `test/app.router.js:849`), `rev-100-0022` (`test/app.options.js` → `test/express.urlencoded.js:607`), `rev-100-0026` (`examples/route-separation/index.js` → `test/app.request.js:111`), `rev-100-0030` (`test/Router.js` → `test/req.baseUrl.js:34`).
- *(Only `rev-100-0002` `GET /user/:param -> examples/route-separation/user.js:view` was `CORRECT`.)*

### Root Cause B — FastAPI global `route:root:<METHOD>:<path>` collisions across unrelated files (`6` items)
- `rev-106-0002`: `docs_src/additional_status_codes/tutorial001.py` (`PUT /items/{item_id}`) → `docs_src/schema_extra_example/tutorial005.py:update_item`
- `rev-106-0007`: `docs_src/advanced_middleware/tutorial001.py` (`GET /`) → `tests/test_router_events.py:test_router_sync_generator_lifespan.main`
- `rev-106-0012`: `docs_src/additional_responses/tutorial001.py` (`GET /items/{item_id}`) → `docs_src/path_params_numeric_validations/tutorial002_non_an.py:read_items`
- `rev-106-0017`: `docs_src/additional_responses/tutorial001.py` (`GET /items/{value}`) → `tests/test_telemetry/test_exceptions.py:test_handled_exceptions_and_validation_are_not_error_logs.endpoint`
- `rev-106-0022`: `tests/test_additional_responses_bad.py` (`GET /a`) → `tests/test_response_code_no_body.py:a`
- `rev-106-0027`: `docs_src/request_files/tutorial001.py` (`POST /files/`) → `docs_src/request_forms_and_files/tutorial001.py:create_file`

### Root Cause C — Frontend `httpClient.get/post(...)` misclassified as `express_route` server routes (`4` items)
- `rev-107-0007`: `src/machines/publicTransactionsMachine.ts:10` (`GET /http:/:param/transactions/public` → `fetchData`)
- `rev-107-0014`: `src/machines/contactsTransactionsMachine.ts:10` (`GET /http:/:param/transactions/contacts` → `fetchData`)
- `rev-107-0021`: `src/machines/transactionDetailMachine.ts:21` (`POST /http:/:param/:param/:param` → `createData`)
- `rev-107-0028`: `src/machines/createTransactionMachine.ts:21` (`POST /http:/:param/transactions` → `createData`)
- *(Note: this also explains why legacy M12 strata counts showed `17` `HTTP_LINK` edges in `cypress-realworld-app` while M18 found `0` trusted client→route bridges.)*

### Root Cause D — JSX member tag `<Command.Item>` stripped to bare `Item` (`1` item)
- `rev-104-0016`: `website/components/cmdk/vercel.tsx:160` (`function Item` returning `<Command.Item onSelect={onSelect}>` produced a false self-edge `Item -> Item`).

## 4. Recommended Fixes (Before Re-running Real-Repo Sample for Independent Review)
1. **Express/FastAPI route identity scoping:** Scope `ROUTE` node keys by app/router/file identity (when apps are unmounted/distinct across files) so independent apps/tutorials/tests never merge onto `route:root:<METHOD>:<path>`.
2. **Express inline route handlers:** Bind `app.get(path, fn)` / `router.get(path, fn)` to the actual inline handler AST node instead of the enclosing `it()`/`before()` scope.
3. **Express extractor receiver filter:** Restrict `express_route` extraction to verified Express/Router receivers (not `httpClient.get/post(...)` or URLs starting with `http://`/`https://` templates).
4. **JSX member expressions:** Preserve member prefix on JSX tags (`<Command.Item>`) so they never resolve against an unrelated local bare component (`Item`).
