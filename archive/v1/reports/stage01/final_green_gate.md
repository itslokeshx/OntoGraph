# Stage 01 Green Gate

**Current status as of 2026-12-06. Phase 1 closed with project-owner approval.** The [human hand-check](review/handcheck_human.json) records 79 correct judgments across all eight full-tier languages and one skipped TypeScript item. TSX scored 10/10. The owner also confirmed 10 additional Express cross-file calls against their imported targets.

JS/TS cross-file call coverage remains sparse. In the reviewed graphs, Zustand had one imported-tier call edge and cmdk had about 30 call edges across 70 files. File-level `IMPORTS` and JSX `RENDERS` provide additional structure. The human results apply to the reviewed edges. [Current web metrics and test results](web_hardening_metrics.json)

The report below records the historical `ca33909` baseline. [Semantic follow-up](semantic_followup.md)

## A. Executive verdict

**BLOCKED.** SQLite schema 7 publishes an auditable, lossless source and syntax archive with a compact heuristic graph. Implementation and evaluation artifacts are pinned from engine commit `2b39f15`. The strengthened gate still requires broader controlled structural ground truth, higher real-world declaration recall and independent adjudication of trusted predictions across all language strata. Stage 02 is blocked.

## B. Architecture

The tagged baseline indexed files and selected graph edges. The current data flow independently inventories the checkout, hashes and archives source bytes, persists full available concrete syntax, derives typed structural facts and call outcomes, resolves compact relationships, verifies the working tree and publishes atomically. The optional TypeScript compiler provider emits a distinct declaration relationship. Archive and compact projections have time-independent content identifiers. [Architecture](architecture.md) · [Ontology contract](ontology_contract.md)

## C. Implementation

- Added `inventory.py`, `snapshots.py`, `syntax.py`, `structure.py`, `audit.py` and `export.py`. These own source capture, immutable manifests, CST receipts, structural views, verification and streaming export.
- Added `providers.py` and `typescript_provider.cjs`. Node and TypeScript are optional host tools. The normal indexer uses its existing Python and Tree-sitter dependencies.
- Updated `indexer.py`, `graph_store.py`, `extractor.py`, `resolver.py`, `models.py`, `languages.py`, `parsing.py`, `git_cochange.py`, `cli.py` and `handcheck.py`. The changes preserve the compact compatibility graph and add site evidence, stable snapshot metadata, fixed Java arity checks and history boundaries.
- Added controlled and real-world evaluation scripts, external declaration oracles, workload profiling, review samples and regression tests. Project source files were retained.
- Added `inventory`, `audit`, `verify-source`, `verify-graph`, `inspect`, `source` and `export` CLI capabilities. The current schema can rebuild older supported schema versions with an adjacent SQLite backup. [Migration evidence](migration.json) · [CLI checks](cli_validation.json)

## D–G. Evaluation and performance

The [evaluation matrices](evaluation_matrices.md) list all 16 pinned real checkouts, eight controlled libraries, eight oracle comparisons and the 100–5,000-file scaling runs. All 4,345 in-scope source files round-tripped byte for byte. The 16 real checkouts contributed 6,895,783 parser nodes, all of which replayed against the archived source. Eight primary configurations meet the 100-source-file threshold in both fixture classes. The controlled manifests cover 112 callables and 192 exact call sites per language. The compiler checks verify the generated libraries with eight frontend configurations. The controlled declaration and relationship results apply to these manifest cases. The supplemental audit matched all 56 selected construct checks, including Go interface methods, single-arrow parameters and unresolved JSX component sites. [Fixture compiler evidence](fixture_compilers.json) · [Expected manifests](controlled_manifests) · [Construct audit](construct_audit.json)

The positive oracle comparison found 13,067 correct trusted predictions and zero disagreements among predictions at eligible positive sites. Conditional recall ranged from 23.68% for the sampled C++ translation units to 100% for the narrow Rust local-function population. An independently verified positive site is required to enter that comparison. The stratified review sets include positives, unresolved sites, ambiguous sites, external classifications, dynamic sites and weak candidates when present. Those sets are prepared for review. The current human verdict count is zero. [AI-assisted source inspection](source_inspection.md) · [Review queues](review/index.json) · [Semantic methodology](semantic_backend_comparison.md) · [Replay commands](reproduce.md)

## H. Regression and stress results

All 95 schema-3 baseline tests were reproduced. The schema-7 test run contains 112 passing tests, zero failures and zero skips. Tests exercise seeded arbitrary-byte input, bytewise round trips, write interruptions, hard process death, multiple writer processes, snapshot mutation detection, migration rollback, deterministic canonical equivalence and retained co-change boundaries. [Baseline evidence](baseline-tests.txt) · [Test evidence](test_validation.json)

## I–J. Limitations and reproduction

Use the current [capability matrix](language_capabilities.md), [known limits](limitations.md) and [reproduction commands](reproduce.md) to re-run each gate. Compare timings only within the documented hardware and workload conditions. On the 500-file benchmark, median full indexing increased from 555 ms to 1,088 ms and median no-op indexing from 30 ms to 167 ms. The 5,000-file schema-7 workload indexed in 10.46 seconds with about 94 MiB peak RSS and a 42 MiB database after the measured mutations. [Baseline comparison](performance_comparison.json)

## K. Gate checklist

| Gate | Requirement and target | Observed result and evidence | Status |
| --- | --- | --- | --- |
| A | Evaluate all eight primary configurations | All eight have controlled and real measurements. [Matrix](evaluation_matrices.md) | PASS |
| A | At least 100 actual source files per controlled language | At least 112 per language. [Controlled matrix](evaluation_matrices.md#e-controlled-structural-completeness) | PASS |
| A | At least 100 actual source files per real language | Eight qualifying projects after de-duplication and obvious generated-file filtering. [Real matrix](evaluation_matrices.md#d-repository-evaluation) | PASS |
| A | 100% in-scope accounting and zero omissions | Pinned Git-tree paths reconcile against reported manifests. Working-tree adversarial cases are explicit. [Coverage](source_coverage.json) · [Tests](test_validation.json) | PASS |
| A | Every exclusion documented | Reports track exclusion reasons by pinned repository. The inventory records reasons per entry. [Coverage](source_coverage.json) | PASS |
| B | 100% exact source bytes, zero digest mismatch or truncation | Byte-level comparisons, hash checks and old source reconstruction passed on the evaluated corpus. [Coverage](source_coverage.json) · [Tests](test_validation.json) | PASS |
| B | Snapshot-to-source traceability | Manifest digest and file-to-source digest checks passed. [Integrity](integrity_validation.json) | PASS |
| C | Account for every available parser node | Independent replay of all persisted CST nodes in real checkouts matched. [Replay counts](syntax_coverage.json) | PASS |
| C | Account for gaps and parser error nodes | CST source spans and gaps passed partition validation. Error nodes and parser limitations are counted. [Replay counts](syntax_coverage.json) | PASS |
| C | 100% supported declarations and callables against representative manifests | Scalar-library manifests match exactly. Rich declaration and callable forms are only covered by limited regressions. [Matrix](evaluation_matrices.md#e-controlled-structural-completeness) · [Capabilities](language_capabilities.md) | NOT MEASURED |
| C | 100% known call sites and zero silent structural omissions on representative controlled repositories | All 1,536 manifested calls matched. Implicit calls and wider control/dispatch cases require independent expectations. [Matrix](evaluation_matrices.md#e-controlled-structural-completeness) | NOT MEASURED |
| D | 100% precision and recall for statically resolvable controlled acceptance cases | All 1,536 scalar-library relationships match. General overload, inheritance and dispatch acceptance coverage is incomplete. [Manifest evidence](evaluation_matrices.md#e-controlled-structural-completeness) | NOT MEASURED |
| D | Represent intentionally dynamic and ambiguous relationships explicitly | Tests cover overload alternatives, lexical shadowing, unresolved and callback-owned sites. Real reports count outcomes. [Tests](test_validation.json) · [Matrix](evaluation_matrices.md#f-real-world-oracle-comparison) | PASS |
| D | Zero known unresolved historical trusted-edge regressions | Historical fixtures pass. Several original handcheck cases lack pinned checkout and site provenance. [Baseline audit](baseline_audit.md) | NOT MEASURED |
| D | At least 95% trusted precision in stratified real-world review | Conditional oracle populations and 100 queued cases per language. Independent complete strata verdicts still pending. [Methodology](semantic_backend_comparison.md) | NOT MEASURED |
| D | Independent real-world internal recall and clear limits | Eight conditional measurements are reported. Oracle populations are partial and several languages miss most eligible targets. [Matrix](evaluation_matrices.md#f-real-world-oracle-comparison) | PASS |
| D | Zero fabricated trusted relationships | Identified cross-module TS and invalid-arity Java targets were fixed. Full positive population adjudication remains open. [Limitations](limitations.md) | NOT MEASURED |
| D | Every accounted call site has an outcome | Canonical totals reconcile with outcome counts. Parser-specific unrecognized call forms remain a structural gate issue. [Syntax evidence](syntax_coverage.json) | PASS |
| E | Zero foreign key violations, dangling or duplicate directed edges, invalid ranges, inconsistent inverse edges and snapshot links | SQLite and archive audits passed on the evaluation corpus. [Integrity](integrity_validation.json) | PASS |
| E | Zero invalid canonical identities | Manifest checks and deterministic export comparisons passed on measured snapshots. [Contract](ontology_contract.md) · [Tests](test_validation.json) | PASS |
| E | Safe, tested schema migration | Verified schema-3 rebuild with SQLite backup. Injected failure retained the original database. [Migration](migration.json) · [Tests](test_validation.json) | PASS |
| F | Full and incremental equivalence, no stale state and deterministic outputs on controlled mutations | Existing incremental suite and seeded schema-7 archive equivalence tests pass. [Tests](test_validation.json) | PASS |
| F | Add, modify, delete and rename recovery under interruption | File operation, rollback, hard process-death and writer-concurrency tests pass. [Tests](test_validation.json) | PASS |
| G | All existing regression tests pass with zero skips | All 95 baseline tests reproduced. Final suite has 112 passes and zero skips. [Tests](test_validation.json) | PASS |
| G | All new mandatory acceptance cases complete | Added tests pass. Full language-sensitive acceptance matrix and independent precision reviews remain open. [Limitations](limitations.md) | NOT MEASURED |
| G | No acceptance crashes and documented malformed-input behavior | Acceptance runs finished. Parser errors were reported and remained byte-recoverable. [Syntax evidence](syntax_coverage.json) | PASS |
| G | Verified security boundaries | Symlink confinement, scoped project reads, Git replace isolation, parser cache and trusted provider entrypoint exercised. OS resource exhaustion and hostile-fs races require wider coverage. [Tests](test_validation.json) · [Limits](limitations.md) | PASS |
| H | Successful 100+ and larger workloads with timing, RSS and storage | Eight qualifying real projects and workloads up to 5,000 files. [Performance](evaluation_matrices.md#g-performance) | PASS |
| H | Quantified regressions and appropriate target resources | Direct baseline comparison captures slower indexing with source and syntax capture. Larger synthetic scale completed on the measured machine. [Benchmark](performance_comparison.json) | PASS |
| I | Exact reproduction commands, pinned identities and independent manifests | Commands, pinned checkouts, grammar fingerprint and expected fixture hashes recorded. [Reproduction](reproduce.md) | PASS |
| I | Separate reviewer provenance, honest confidence and independent evidence | Conditional oracle results and unreviewed queues have explicit provenance. Historical verdicts remain distinguishable. [Methodology](semantic_backend_comparison.md) | PASS |
| J | Stable current schema, compact projection, source traceability and uncertainty | Versioned archive and export contract, with per-site outcomes and optional compiler evidence. [Ontology](ontology_contract.md) | PASS |
| J | Git co-change cannot use history after the base commit | Anchor and replaced-ref regression tests pass. [Tests](test_validation.json) | PASS |
| J | No blocking issue for Stage 02 | Unverified trusted precision and blind spots in declaration and call extraction remain. [Limitations](limitations.md) | FAIL |

## L. Final decision

Keep Stage 01 blocked. Expand independent ground truth to include cross-module types, same-name declarations, overloads, generic dispatch and implicit call forms. Use exact-site oracle disagreement records to prioritize resolver work. Independently adjudicate trusted predictions across the prepared strata and rerun the gate before seeking project-owner approval.
