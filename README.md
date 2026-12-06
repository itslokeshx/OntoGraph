# OntoGraph

OntoGraph is a multi-language static code indexer. It preserves exact source bytes and available Tree-sitter syntax in SQLite, then derives a queryable graph of files, functions, imports, calls, and selected web relationships. It supports incremental indexing and reconstructing source from historical snapshots.

Phase 1 is complete and tagged `phase1-done`. The current indexer uses SQLite schema 8. [Closeout report](reports/stage01/final_green_gate.md)

## Quick start

Use Python 3.11 or newer and Git. Run these commands from the OntoGraph repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
ontograph doctor --prefetch

REPO=tests/fixtures/full_stack_web
DB="$(mktemp -d)/ontograph.sqlite"
ontograph index "$REPO" --db "$DB" --no-cochange
ontograph stats "$REPO" --db "$DB"
ontograph query "$REPO" callees sendOrder --db "$DB"
ontograph audit "$REPO" --db "$DB" --reparse
```

Grammar prefetch requires network access. Routine indexing uses the grammar cache. Without `--db`, the database defaults to `<repo>/.cache.db`. Run the same index command after editing a file to update that database incrementally. [CLI reference](docs/cli.md)

## What the graph supports

- **Source and syntax.** Account for paths, recover archived bytes, inspect concrete syntax and parser diagnostics, and export canonical snapshot records.
- **Static relationships.** Analyze Python, JavaScript, TypeScript, TSX, Java, Go, C++, and Rust at the full tier. Other configured languages have partial definition or file and syntax coverage. Optional TypeScript and javac providers record compiler-selected declarations. [Language coverage](reports/stage01/language_capabilities.md)
- **Web relationships.** Resolve JS/TS project aliases and up to three barrel re-export hops. Track statically resolved JSX components and UI handlers. Match static HTTP requests to uniquely identified Express, FastAPI, and Next.js handlers by method and normalized path.
- **Resolution limits.** Dynamic dispatch, computed routes, and some declarations and overloads remain unresolved. JS/TS cross-file call coverage is sparse in reviewed projects. File-level imports and JSX render edges provide additional structure.

## Repository layout

| Path | Contents |
| --- | --- |
| [`indexer/`](indexer/) | CLI, indexing pipeline, parsers, resolvers, semantic providers, and SQLite storage |
| [`tests/`](tests/) | Regression and integration tests, language fixtures, and the full-stack web fixture |
| [`scripts/`](scripts/) | Pinned repository evaluations, semantic oracles, benchmarks, and report generation |
| [`docs/`](docs/) | [Architecture](docs/architecture.md), [CLI reference](docs/cli.md), [project roadmap](docs/roadmap/plan.md), and [phase tracker](docs/roadmap/tracker.html) |
| [`reports/stage01/`](reports/stage01/) | Phase 1 measurements, reproduction instructions, human review, and historical evidence |
| `engine/`, `eval/`, `mcp_server/` | Package placeholders for later phases |

## Validation

```bash
python -m pytest -q
```

Set `ONTOGRAPH_TEST_TYPESCRIPT` to the absolute path of an existing `typescript.js` to exercise the optional TypeScript provider in the full test run. The Phase 1 release passed **126 tests with zero skips** with the optional tools configured. Its human review recorded 79 correct judgments and one skip across the eight full-tier languages. [Review evidence](reports/stage01/review/handcheck_human.json)

The frozen web oracles measured conditional recall of **64.15% for JavaScript**, **82.34% for TypeScript**, and **62.23% for TSX**, with zero false positives in those populations. These figures cover eligible explicit call sites. The web fixture validates JSX, UI, and route relationships. [Web metrics](reports/stage01/web_hardening_metrics.json) · [Reproduction commands](reports/stage01/reproduce.md)
