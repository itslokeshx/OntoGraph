# OntoGraph v1.1 Phase 1 — Out-of-Sample Generalization Evaluation (`8ba1277`)

- **Frozen Checkpoint:** `8ba1277015131006944407aa26dabe18534e4afc` (`git diff 8ba1277 -- src tests eval benchmarks pyproject.toml` is **empty**; zero implementation changes made during evaluation)
- **Pre-Registered Manifest:** [`manifest.json`](./manifest.json) (recorded via `git ls-remote` **before** cloning or running OntoGraph on any repository; zero performance-based selection or exclusions)
- **Review Sample:** `330` stratified trusted edges (`seed = 20261220`: **`110` `HTTP_LINK`**, **`110` `CALLS`**, **`110` `UI_LINK`**, **`80` cross-file** across all 10 unseen repos)
- **Blank Independent Queue:** [`generalization_independent_review_queue.jsonl`](./generalization_independent_review_queue.jsonl) (`330` items, strictly `verdict = null`)
- **Separate AI Review Outputs:** [`generalization_ai_review.json`](./generalization_ai_review.json) and [`generalization_ai_review_queue.jsonl`](./generalization_ai_review_queue.jsonl)
- **Official Gate `G1-G` Status:** **`PENDING_INDEPENDENT_REVIEW`** *(AI results are strictly separated from human adjudication; Phase 2 has NOT started.)*

## Executive Verdict

**`MIXED — STRONG CORE GENERALIZATION, 3 REAL OUT-OF-SAMPLE DEFECTS UNCOVERED (HOLD BEFORE PHASE 2)`**

- **Passed cleanly across all 10/10 unseen repos:** inventory accounting (`10/10` reconciled, `0` failed files), **100.0% byte-exact source recovery**, OGCSR v1 & SQLite integrity (`0` dangling edges), incremental locality (`10/10` `noop = true`; `10/10` body edits achieved **`payload_reused = 1`, `graph_bytes_written = 0`**), isolated reader memory (`37–45 MiB`), zero bogus `http:/`/frontend `ROUTE` nodes, zero cross-file route collisions, zero false `<A.B> -> B` JSX self-edges, and **`5/5` verified continuous Next.js frontend → backend → downstream paths** in `taxonomy`.
- **Precision vs. 95% target (AI review, separate from human G1-G):**
  - **Strict Provenance + Endpoint rubric:** **`307 / 330` (`93.03%`, 95% Wilson CI `[89.76%, 95.31%]`) → `FAIL`** *(driven by `21` Flask routes mislabeled `provenance = "fastapi_route"` plus `2` genuine wrong `CALLS` self-edges).*
  - **Endpoint-Identity-Only rubric:** **`328 / 330` (`99.39%`, 95% Wilson CI `[97.82%, 99.83%]`) → `PASS`** *(only the `2` genuine wrong `CALLS` self-edges fail endpoint identity; Flask provenance defect still disclosed).*
- **Do NOT repair during this experiment** — findings are documented below for owner review before deciding on a narrow follow-up patch or Phase 2.

---

## 1. Pre-Registered 10-Repository Cohort, Integrity & Performance

Source: [`manifest.json`](./manifest.json), [`per_repo_results.json`](./per_repo_results.json)

| Repository | Pinned Commit | License | Categories | Disc / Idx / Part / Fail | Byte Rec. | Valid / Dangling | Cold ms | No-op ms | Body Edit ms (`reused`, `gbw`) | Indexer `VmHWM` | Reader `VmHWM` | Cache Alloc |
| --- | --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `full-stack-fastapi-template` | `1924503` | MIT | FastAPI, React, TS, monorepo | `228 / 212 / 0 / 0` | `100.0%` | `True / 0` | `1,072.89` | `22.46` | `153.86` (`1`, `0`) | `61 MiB` | `37 MiB` | `7 MiB` |
| `FastAPI-boilerplate` | `2d0ca1a` | MIT | FastAPI, Python, backend | `506 / 491 / 0 / 0` | `100.0%` | `True / 0` | `2,887.35` | `101.23` | `326.99` (`1`, `0`) | `98 MiB` | `38 MiB` | `27 MiB` |
| `node-express-boilerplate` | `179ae84` | MIT | Express, JS, backend | `77 / 75 / 0 / 0` | `100.0%` | `True / 0` | `358.50` | `12.03` | `104.63` (`1`, `0`) | `49 MiB` | `37 MiB` | `3 MiB` |
| `express-typescript-2024` | `983fa04` | MIT | Express, TS, backend | `38 / 35 / 0 / 0` | `100.0%` | `True / 0` | `150.99` | `9.09` | `48.83` (`1`, `0`) | `44 MiB` | `37 MiB` | `1 MiB` |
| `taxonomy` | `298a885` | MIT | Next.js, React, TS, Prisma | `188 / 167 / 0 / 0` | `100.0%` | `True / 0` | `393.53` | `36.19` | `95.35` (`1`, `0`) | `51 MiB` | `37 MiB` | `4 MiB` |
| `umami` | `71b7be5` | MIT | Next.js, React, TS, Prisma | `2,192 / 1,845 / 12 / 0` | `100.0%` | `True / 0` | `14,023.65` | `237.79` | `1,104.56` (`1`, `0`) | `364 MiB` | `45 MiB` | `136 MiB` |
| `bulletproof-react` | `9506629` | MIT | React, TS, Next.js, monorepo | `528 / 506 / 0 / 0` | `100.0%` | `True / 0` | `1,335.21` | `62.96` | `230.61` (`1`, `0`) | `73 MiB` | `37 MiB` | `15 MiB` |
| `radix-primitives` | `72b4895` | MIT | React, TS, monorepo, JSX | `785 / 771 / 7 / 0` | `100.0%` | `True / 0` | `6,746.02` | `135.93` | `616.32` (`1`, `0`) | `158 MiB` | `38 MiB` | `48 MiB` |
| `httpx` | `e347fb5` | BSD-3 | Python OOP, typed, inherit | `119 / 105 / 1 / 0` | `100.0%` | `True / 0` | `1,167.98` | `25.27` | `149.48` (`1`, `0`) | `60 MiB` | `37 MiB` | `7 MiB` |
| `flask` | `49943b5` | BSD-3 | Python OOP, inherit, web | `228 / 219 / 0 / 0` | `100.0%` | `True / 0` | `934.59` | `58.25` | `398.56` (`1`, `0`) | `64 MiB` | `37 MiB` | `9 MiB` |

*All 10 cloned HEADs matched `manifest.json` (`matches_pinned = true`). Partial files (`20` total: `umami: 12` TSX tests, `radix-primitives: 7` stories, `httpx: 1` `tests/models/whatwg.json`) retained `100.0%` byte-exact source recovery.*

---

## 2. Coverage, Ambiguity & Heuristic Static-Declaration Route Recall

| Repository | Trusted Sites | Spec. | Ambig. | External | Unresolved | Distinct Edges | Regex Route Count* | Extracted `ROUTE` Nodes | `http_request` Status | `http_handler` Status |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| `full-stack-fastapi-template` | `784` | `0` | `0` | `1,152` | `891` | `2,103` | `23` (FastAPI) | `23` (`fastapi: 23`) | `{}` | `{}` |
| `FastAPI-boilerplate` | `4,054` | `1` | `1` | `4,023` | `4,213` | `7,551` | `69` (FastAPI) | `63` (`fastapi: 63`) | `{}` | `{}` |
| `node-express-boilerplate` | `275` | `0` | `0` | `390` | `700` | `648` | `0` (chained) | `10` (`express: 10`) | `{}` | `UNRESOLVED: 10` |
| `express-typescript-2024` | `65` | `0` | `0` | `121` | `209` | `230` | `5` (Express) | `9` (`express: 9`) | `{}` | `UNRESOLVED: 2` |
| `taxonomy` | `338` | `0` | `0` | `508` | `223` | `1,068` | `8` (Next.js) | `8` (`nextjs: 8`) | `ROUTE_MATCH: 5, EXT: 1` | `{}` |
| `umami` | `13,499` | `12` | `2` | `12,097` | `12,682` | `76,726` | `216` (Next.js) | `216` (`nextjs: 216`) | `UNRESOLVED: 3, EXT: 1` | `{}` |
| `bulletproof-react` | `1,535` | `2` | `18` | `1,519` | `1,752` | `3,802` | `4` (MSW mocks) | `0` (`{}`) | `UNRESOLVED: 20` | `{}` |
| `radix-primitives` | `2,502` | `1` | `3` | `16,050` | `5,707` | `16,466` | `0` | `0` | `{}` | `{}` |
| `httpx` | `706` | `0` | `0` | `644` | `3,016` | `2,067` | `0` | `0` | `{}` | `{}` |
| `flask` | `1,126` | `8` | `3` | `734` | `2,139` | `2,845` | `19` (`@app/@bp.*`) | `18` (`fastapi: 18`†) | `{}` | `{}` |

*\*Heuristic regex count of static route declarations in indexed source files (NOT a full dynamic runtime recall oracle).*
*†Flask `@app.get`/`@bp.post` decorators misclassified with `subtype/provenance = fastapi` (Defect 1 below).*

---

## 3. AI-Reviewed Out-of-Sample Precision (`n = 330`; Separate from Human G1-G)

Source: [`generalization_ai_review.json`](./generalization_ai_review.json)

### Overall & By Relation Family

| Slice | Strict Provenance + Endpoint | 95% Wilson CI | Endpoint-Identity-Only | 95% Wilson CI |
| --- | ---: | --- | ---: | --- |
| **Overall (`n=330`)** | **`307 / 330` (`93.03%`, `FAIL`)** | `[89.76%, 95.31%]` | **`328 / 330` (`99.39%`, `PASS`)** | `[97.82%, 99.83%]` |
| `HTTP_LINK` (`n=110`) | `89 / 110` (`80.91%`, `FAIL`) | `[72.57%, 87.16%]` | `110 / 110` (`100.00%`) | `[96.63%, 100.00%]` |
| `CALLS` (`n=110`) | `108 / 110` (`98.18%`) | `[93.61%, 99.50%]` | `108 / 110` (`98.18%`) | `[93.61%, 99.50%]` |
| `UI_LINK` (`n=110`) | `110 / 110` (`100.00%`) | `[96.63%, 100.00%]` | `110 / 110` (`100.00%`) | `[96.63%, 100.00%]` |

### By Resolver Tier (Strict Rubric)

| Tier | Correct / Total | Precision | 95% Wilson CI |
| --- | ---: | ---: | --- |
| `EXACT_BINDING` | `131 / 131` | `100.00%` | `[97.15%, 100.00%]` |
| `IMPORT_BINDING` | `44 / 45` | `97.78%` | `[88.43%, 99.61%]` |
| `INHERITED` | `4 / 4` | `100.00%` | `[51.01%, 100.00%]` |
| `LEXICAL_SCOPE` | `26 / 27` | `96.30%` | `[81.72%, 99.34%]` |
| `ROUTE_MATCH` | `89 / 110` | `80.91%` | `[72.57%, 87.16%]` |
| `TYPED_MEMBER` | `13 / 13` | `100.00%` | `[77.19%, 100.00%]` |

### By Repository (Strict Rubric)

| Repository | Correct / Sampled | Precision | 95% Wilson CI |
| --- | ---: | ---: | --- |
| `full-stack-fastapi-template` | `56 / 56` | `100.00%` | `[93.58%, 100.00%]` |
| `FastAPI-boilerplate` | `34 / 34` | `100.00%` | `[89.85%, 100.00%]` |
| `node-express-boilerplate` | `11 / 11` | `100.00%` | `[74.12%, 100.00%]` |
| `express-typescript-2024` | `18 / 18` | `100.00%` | `[82.41%, 100.00%]` |
| `taxonomy` | `46 / 46` | `100.00%` | `[92.29%, 100.00%]` |
| `umami` | `56 / 56` | `100.00%` | `[93.58%, 100.00%]` |
| `bulletproof-react` | `32 / 33` | `96.97%` | `[84.68%, 99.46%]` |
| `radix-primitives` | `33 / 33` | `100.00%` | `[89.57%, 100.00%]` |
| `httpx` | `11 / 11` | `100.00%` | `[74.12%, 100.00%]` |
| `flask` | `10 / 32` | `31.25%` | `[17.95%, 48.57%]` |

---

## 4. Verified Frontend-to-Backend Paths & Structural Defect Audit

Source: [`frontend_backend_paths.json`](./frontend_backend_paths.json), [`defect_probes.json`](./defect_probes.json)

### Verified Real Frontend → Backend → Downstream Paths (`taxonomy`, `5/5` valid)
1. `BillingForm.onSubmit` (`components/billing-form.tsx:37`) → `GET /api/users/stripe` → `GET` (`app/api/users/stripe/route.ts:12`) → `getUserSubscriptionPlan` (`lib/subscription.ts:7`)
2. `Editor.onSubmit` (`components/editor.tsx:91`) → `PATCH /api/posts/:param` → `PATCH` (`app/api/posts/[postId]/route.ts:44`) → `verifyCurrentUserHasAccessToPost` (`route.ts:83`)
3. `PostCreateButton.onClick` (`components/post-create-button.tsx:24`) → `POST /api/posts` → `POST` (`app/api/posts/route.ts:41`) → `getUserSubscriptionPlan` / `RequiresProPlanError`
4. `deletePost` (`components/post-operations.tsx:29`) → `DELETE /api/posts/:param` → `DELETE` (`app/api/posts/[postId]/route.ts:14`) → `verifyCurrentUserHasAccessToPost`
5. `UserNameForm.onSubmit` (`components/user-name-form.tsx:49`) → `PATCH /api/users/:param` → `PATCH` (`app/api/users/[userId]/route.ts:14`)

### Structural Probes Across All 10 Repositories
- **Suspicious `ROUTE` nodes (`http:/`, `localhost`, frontend paths):** **`0` / 10 repos**
- **Cross-file `HTTP_LINK/handle` collisions:** **`0` / 10 repos**
- **Suspicious Express enclosing-scope inline handlers:** **`0` / 10 repos**
- **False JSX `<A.B> -> B` self-edges:** **`0` / 10 repos** *(only `UI_LINK` self-edge in all 10 repos is legitimate recursive `<DismissableBox>` in `radix-primitives`)*

---

## 5. Newly Discovered Out-of-Sample Defects (NOT Fixed — Frozen at `8ba1277`)

1. **CRITICAL (Framework Provenance) — Flask routes labeled `fastapi_route` (`21` sampled edges in `flask`):**
   - `@app.get("/")`, `@bp.post("/block")`, `@bp.get("/result/<id>")`, `@app.get("/<ctx:name>")` in `flask` were extracted as `subtype = "fastapi"`, `provenance = "fastapi_route"` without verifying `FastAPI`/`APIRouter` receiver provenance, and without normalizing Flask `<converter:name>` segments. All `21` endpoint pairs point to the true handler function, so this is a **framework-classification/provenance defect**, not a wrong handler target.
2. **MODERATE (False Self-Edges) — Python stdlib import collision (`gen-flask-0028` + `4` total in `defect_probes.json`):**
   - In `flask/src/flask/json/__init__.py`, `import json as _json` collided with local `src/flask/json/__init__.py` instead of recognizing stdlib `json`, producing `4` false `IMPORT_BINDING` self-edges (`dumps`, `dump`, `loads`, `load`).
3. **MODERATE (False Self-Edges) — JS/TS parameter shadowing by object-property callback (`gen-bulletproof-react-0008` + `9` total across `4` repos):**
   - When a function destructures or receives a callback (`onSuccess`, `queryFn`, `transform`) and defines an object property with the same name (`onSuccess: () => { onSuccess?.(); }`), `nested_lexical` binds the inner call to the property itself instead of the outer parameter. Observed in:
     - `full-stack-fastapi-template` (`4`: `DeleteUser`, `EditUser`, `DeleteItem`, `EditItem` `onSuccess`)
     - `bulletproof-react` (`3`: `useLogin`, `useRegister`, `useLogout` `onSuccess`)
     - `node-express-boilerplate` (`1`: `toJSON.transform`)
     - `umami` (`1`: `usePagedQuery.queryFn`)
4. **COVERAGE / RECALL GAPS (Conservative, zero false edges):**
   - **HTTP client wrappers:** `full-stack-fastapi-template` (`@hey-api/openapi-ts` generated client), `umami` (`packages/api-client/src/http.ts` wrapper), and `bulletproof-react` (`import Axios from 'axios'` wrapper) yielded `0` client→route bridges.
   - **Express controller instance methods:** `node-express-boilerplate` (`10/10` `http_handler = UNRESOLVED` on `router.route(...).post(..., userController.createUser)`) and `express-typescript-2024` (`2` `UNRESOLVED` `http_handler` on `userController.getUser`).
   - **Partial parses:** `20` files (`umami: 12`, `radix-primitives: 7`, `httpx: 1`).

---

## 6. Next Steps (Awaiting Owner Review)

1. Decide whether to perform a small, surgical v1.1.1 patch targeting Defects #1–#3 (require verified `FastAPI`/`APIRouter` binding in `routes.py`, exclude stdlib/same-package self-resolution in `imports.py`, respect JS/TS parameter shadowing over enclosing object-property keys in `calls.py`), **or** proceed after independent human adjudication.
2. Independent human adjudication command for the untouched blank sample:
   ```bash
   .venv/bin/ontograph handcheck . --file reports/phase01/v1.1/generalization/generalization_independent_review_queue.jsonl --interactive --resume --reviewer "<name>" --strict
   ```
3. **Phase 2 remains paused** pending owner review.
