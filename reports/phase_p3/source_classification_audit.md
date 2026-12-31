# Phase P.3.2 — Universal Source Classification Audit

## 1. Measured Problem

In Phase P.2, `is_test_path()` in `src/ontograph/retrieval/lexical.py` only recognized `/tests/`, `/test/`, `/__tests__/`, `/spec/`, `test_*`, `*.test.*`, `*.spec.*`, and `*_test.py`. It missed:
- Go tests (`*_test.go`) — causing `provider/idp/oauth2/oauth2_test.go` and `core/configuration/configuration_test.go` to occupy production bug-localization slots in Memos.
- Java / Kotlin / C# / PHP test suffixes (`*Test.java`, `*IT.java`, `*Tests.cs`, `*Test.kt`, `*Test.php`).
- C / C++ test suffixes (`*_test.cc`, `*_unittest.cpp`).
- Generated protobuf / gRPC / Connect / codegen outputs (`*.pb.go`, `*_grpc.pb.go`, `*.connect.go`, `*_pb.ts`, `*_pb2.py`, `*.generated.*`, `*.g.dart`, `*.designer.cs`), allowing `proto/gen/api/idp_service.pb.go` and `idp_service.connect.go` to crowd out real handler implementations in `inspect_symbol` and `locate_bug`.

## 2. Source-Level Root Causes

- Fragmented path checks scattered across `lexical.py`, `engine.py`, `graph_evidence.py`, `handlers.py`, and `symbols.py`.
- `symbols.py:analyze_change_impact_detailed()` checked only `fp_parts & {"test", "tests", "__tests__", "spec"}` and heuristic `test_<stem>` / `<stem>.test.` patterns.
- No unified category priority ordering across candidate generation, post-ranking demotion, graph edge weighting, symbol disambiguation, and evidence planning.

## 3. Generalized Solution

Created a single structural, language-aware classification module [source_classifier.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/source_classifier.py) with 9 `SourceCategory` classes:
1. `PRODUCTION` — primary executable source files.
2. `TEST` — unit & integration tests across 12 languages (Python, JS/TS, Go, Java, Rust, C, C++, C#, Kotlin, PHP, Ruby, plus Dart/Scala/Swift/Groovy).
3. `GENERATED` — protobuf, gRPC, Connect, codegen suffixes (`*.pb.go`, `*.pb.gw.go`, `*.connect.go`, `*_pb.ts`, `*_pb.js`, `*_pb2.py`, `*_connect.ts`, `*.g.dart`, `*.designer.cs`), directories (`/proto/gen/`, `/generated/`, `/__generated__/`, `/codegen/`), and `Code generated ... DO NOT EDIT` header samples.
4. `FIXTURE_MOCK` — `/fixtures/`, `/testdata/`, `/__mocks__/`, `/mocks/`, `/__snapshots__/`, `*.snap`, `*.golden`, `mock_*.go`, `*_mock.*`, `*Mock.java`, `*Fake.*`, `*Stub.*`.
5. `EXAMPLE_TUTORIAL` — `/examples/`, `/samples/`, `/tutorials/`, `/demos/`, `/docs_src/` (explicitly guarding Java/Kotlin `src/main/java/org/example/` package hierarchies against false positives!).
6. `DOCS` — `.md`, `.mdx`, `.rst`, `.adoc`, `/docs/`.
7. `CONFIG_MIGRATION` — `/migrations/`, config manifests (`*.json`, `*.yaml`, `*.toml`, `Dockerfile*`, etc.).
8. `TYPE_DECLARATION` — `.d.ts`, `.pyi`, `.proto`, `.graphql`, `.thrift`.
9. `VENDOR` — `/vendor/`, `/third_party/`, `/node_modules/`, `/dist/`, `/build/`, `/target/`.

**Unified adoption across the entire pipeline:**
- [lexical.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/lexical.py): re-exports and delegates all path helpers to `source_classifier.py`.
- [engine.py](file:///home/loki/Code/OntoGraph/src/ontograph/inference/engine.py#L1284-L1331): post-ranker demotion keeps direct anchors untouched, places `PRODUCTION` first, preserves unanchored `TEST` files below production (never blanket-excluded!) ahead of `GENERATED`/`FIXTURE_MOCK`/`VENDOR`/`EXAMPLE_TUTORIAL`/`DOCS`, and honors explicit user query intent via `query_wants_category()`.
- [graph_evidence.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/graph_evidence.py): downweights non-production/generated/mock/vendor graph neighbors while preserving direct matches.
- [handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py): prioritizes `PRODUCTION` in `_build_bug_evidence_bundle` candidate selection, skips unanchored tests in continuation handles when `include_tests=False`, and auto-inlines unique `PRODUCTION` executable matches in `handle_find_symbol`.
- [symbols.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/symbols.py): ranks `PRODUCTION` ahead of `TEST` and `GENERATED` via `category_priority_rank()` (respecting explicit `Test*` symbol queries and explicit `path_hint` categories), and expands `analyze_change_impact_detailed()` to detect Go/Java/Rust tests.
- **Frozen feature schema preservation:** `FEATURE_SCHEMA_V1` (40 slots), `FEATURE_SCHEMA_DIGEST`, `ONTOLOGY_SCHEMA_HASH`, and `artifacts/models/compact_typed_s42_full_v1/` remain completely untouched; slot 35 (`is_test_path`) now receives accurate `1.0` values on Go/Java/Rust/C# tests instead of false `0.0`.

## 4. Regression Coverage

Verified in [test_phase_p3_efficiency_and_isolation.py](file:///home/loki/Code/OntoGraph/tests/phase09/test_phase_p3_efficiency_and_isolation.py):
- 27 path classification test cases across all 12 languages and all 9 categories, including Go `*_test.go`, `*.pb.go`, `*_pb.ts`, `mock_*.go`, Java `*Test.java`, `*IT.java`, and Java production `core/src/main/java/org/example/Parser.java` (confirming zero false positive on `org/example/`).
- End-to-end Go ranking test confirming `plugin/oauth2/client.go` ranks #1 ahead of `client_test.go` and `proto/gen/oauth2.pb.go` even with `include_tests=True`.
- Live STDIO Memos verification confirming `CreateIdentityProvider` auto-inlines `server/api/idp_service.go` ahead of 13 generated proto/connect definitions.

## 5. Known Limitations

- Files without recognizable path conventions or generated header comments (e.g., custom in-house code generators writing plain `.go`/`.ts` files into `src/` without `Code generated` headers) default safely to `PRODUCTION` rather than risking false suppression of real production code.
