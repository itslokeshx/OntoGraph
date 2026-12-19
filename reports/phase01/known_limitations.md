# Phase 1 Known Limitations & Scope Boundaries

- **Branch:** `phase01/repository-intelligence-v1`
- **Measurement Commit:** `875cea3d38ff73ee46e049e738b599fd27895bcd`

## 1. Dynamic Language & Static Analysis Limits
- Dynamic property computation (`obj[key]()`), `eval()`, Python monkey-patching/`__getattr__`/metaclasses, dependency-injection containers, and runtime plugin decorators cannot be reliably bound statically. OntoGraph records raw call evidence as `SPECULATIVE`, `AMBIGUOUS`, `EXTERNAL`, or `UNRESOLVED` rather than fabricating trusted edges.
- Generic/conditional TypeScript type transformations, complex overload resolution, and arbitrary third-party external library `.d.ts` inference beyond local workspace declarations remain out of Phase 1 scope. In large TypeScript repos (e.g., `zod`), external method chains appropriately fall back to `EXTERNAL` (`29,650` refs) or `UNRESOLVED` (`11,207` refs).

## 2. Incremental SQLite Refresh Cost on Large Edits
- During a non-empty delta (`ADDED`, `MODIFIED`, `DELETED`, `CONFIG_CHANGED`, `DEPENDENCY_INVALIDATED`), unchanged files reuse CAS source blobs and zlib-compressed extraction caches (`parse` is skipped for unchanged files), **but** SQLite `nodes`, `refs`, and `edges` rows are currently refreshed as a unit before recompiling `graph_gen_<N+1>/` to guarantee 100% `canonical_dump(incremental) == canonical_dump(fresh)` equivalence.
- Measured consequence: No-op re-indexing finishes in `0.25 s` at 5K and `2.87 s` at 50K, whereas a 1-file body edit takes `3.73 s` at 5K and `53.96 s` at 50K (comparable to resolve + SQLite write time).

## 3. Memory & Benchmark Scale Caveats
- At 50,000 synthetic files, **cold indexing peak RSS** was `1,275.96 MB` (meeting the `< 1.5 GB` aspirational target) and **OGCSR binary disk footprint** was `22.67 MB`.
- However, `steady_rss_mb` measured inside the **same long-lived indexer+reader Python benchmark process** after 50K cold indexing + edit scenarios was `1,399.66 MB` (exceeding the `500 MB` reader steady-state target due to retained Python/SQLite allocations in the single benchmark process). Measuring an isolated standalone reader process and introducing row-level SQLite incremental patching remain engineering improvements for future tuning.
- Due to host disk/CPU budget (`~5.7 GiB` free SSD space at baseline), synthetic workloads `100`–`5,000` ran 5 cold repetitions, `10,000` ran 2 repetitions, and `50,000` ran 1 cold + no-op + 1-file body edit + query scenarios (`single_file_decl_edit`, `add`, `delete`, `move`, `alias_edit`, `bulk_100` at 50K are reported `null` / `NOT_MEASURED`).

## 4. Framework, ORM & File Encoding Boundaries
- **Web frameworks:** Focused on React/JSX/TSX UI bindings, `fetch`/`axios`, Express `app`/`Router` mounts, Next.js App/Pages API handlers, and FastAPI decorators/`include_router` prefixes. Other frameworks (GraphQL resolvers, tRPC, Django views, NestJS decorators, Flask blueprints beyond generic Python/TS symbols) are represented as ordinary `SYMBOL` / `CALLS` / `IMPORTS` without framework-specific `ROUTE` / `HTTP_LINK` synthesis.
- **Data access:** Focuses on Prisma, Mongoose, SQLAlchemy models, static SQL table strings, and `.env.example`/config keys; raw ORM query builders constructed via string concatenation are not inferred.
- **Non-UTF-8 encodings:** Original raw bytes are always preserved identically in CAS (`100%` recovery), while non-UTF-8 text is lossily decoded (`replace`) strictly for Tree-sitter parsing/FTS5 with `unreliable_spans=True` recorded in inventory metadata.

## 5. Security & Secret Residual Risk
- Sensitive credential filename/pattern exclusion (`.env`, `.pem`, `.key`, `*credentials*.json`, SSH keys, `.npmrc`, etc.) + config key-only indexing prevent credential leaks through standard config files, **but cannot guarantee detection of arbitrary hardcoded secrets embedded inside ordinary source files**.

## 6. Pending Independent Validation (`G1-G`)
- Stratified edge sampling generated `240` blank-verdict samples across `8` real repositories (`reports/phase01/independent_review_queue.jsonl`). Because **independent human adjudication has not yet been performed** (`reviewed = 0`), Gate `G1-G` precision (`>= 95%` target) is strictly `PENDING_INDEPENDENT_REVIEW` — not self-approved.
