# OntoGraph — Phase 1 (Config-Driven Multi-Language Indexer)

Phase 1 of OntoGraph indexes source repositories into a deterministic SQLite code graph containing `File` and `Function` nodes, bidirectional typed edges (`DEFINES`/`DEFINED_BY`, `IMPORTS`/`IMPORTED_BY`, `CALLS`/`CALLED_BY`, `GIT_CO_CHANGE`), raw extraction facts (`raw_imports`, `raw_calls`) for incremental re-resolution, and directory-level Merkle hashes.

Downstream phases (`engine/`, `mcp_server/`, `eval/`) are intentionally empty placeholders in Phase 1.

## Environment and Installation

Tested versions:

| Package | Installed Version |
| --- | --- |
| Python | `3.11.2` |
| `tree-sitter` | `0.27.0` |
| `tree-sitter-language-pack` | `1.29.0` |
| `pytest` (dev) | `9.2.0` |

### Parser delivery (`tree-sitter-language-pack` 1.29.0)

In `tree-sitter-language-pack==1.29.0`, compiled grammar shared libraries are **downloaded on first use** rather than bundled in the wheel. Cached `.so` files are stored in `~/.cache/tree-sitter-language-pack/v1.29.0/libs` (reported by `tree_sitter_language_pack.cache_dir()`).

To prepare for offline usage or demos, run:

```bash
ontograph doctor --prefetch
```

### Install from source

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
ontograph doctor --prefetch
```

Both `ontograph` and `python -m indexer` invoke the same CLI entrypoint.

## CLI Reference

Exit codes: `0` success, `1` handled error (single line on stderr), `2` usage error.

### `ontograph index`

Index a repository or incrementally update its SQLite graph (default database: `<repo>/.cache.db`).

```bash
ontograph index /path/to/repo
ontograph index /path/to/repo --db /tmp/repo.db --force --jobs 4 --json
ontograph index /path/to/repo --base-commit abc1234 --refresh-cochange
ontograph index /path/to/repo --no-cochange
```

### `ontograph stats`

Show node/edge counts, file breakdown by language and tier, parse failures, and import/call resolution percentages.

```bash
ontograph stats /path/to/repo
ontograph stats /path/to/repo --db /tmp/repo.db --json
```

### `ontograph query`

Inspect graph relationships with `path:line` locations. When a function name is ambiguous, all matches are listed with 1-based indices for `--pick N`.

```bash
ontograph query /path/to/repo callers clean
ontograph query /path/to/repo callees process --pick 1
ontograph query /path/to/repo functions-in app.py
ontograph query /path/to/repo imports-of app.py
ontograph query /path/to/repo importers-of utils.py
ontograph query /path/to/repo cochange app.py
```

### `ontograph sample-edges`

Print deterministic random `CALLS` edges for spot-checking.

```bash
ontograph sample-edges /path/to/repo --n 10 --seed 1
ontograph sample-edges /path/to/repo --language python --tier imported --min-confidence 0.8
```

### `ontograph handcheck`

Interactive verifier displaying 6 lines of source context around the call site and the start of the callee, appending verdicts (`yes` / `no` / `skip`) to a resumable JSON file and printing per-language and per-tier accuracy on quit or completion.

```bash
ontograph handcheck /path/to/repo --n 10 --seed 1 --out handcheck_results.json
ontograph handcheck /path/to/repo --language python --n 10
```

When `--language` is omitted, up to `--n` unjudged edges are drawn per `full`-tier language present in the database.

### `ontograph doctor`

Check Python, `tree-sitter`, `tree-sitter-language-pack`, `git`, and validate every configured grammar and AST node type. Exits `1` if any `full`-tier language fails.

```bash
ontograph doctor
ontograph doctor --prefetch
```

### AST Explorer (`indexer.inspect_trees`)

```bash
python -m indexer.inspect_trees path/to/file.py --fields --max-depth 5
python -m indexer.inspect_trees path/to/file.rs --summary
```

## SQLite Schema

Every connection sets `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and `PRAGMA synchronous = NORMAL`. Schema version mismatch raises `SchemaVersionError` (delete the database file and re-index; no silent migrations in v1).

| Table | Purpose |
| --- | --- |
| `meta` | `schema_version` (`1`), `repo_root`, `root_hash`, `indexed_at`, `cochange_base_commit`, `cochange_head_seen`, `config_version` |
| `files` | Indexed repo-relative POSIX paths, `language`, `tier`, `sha256`, `size_bytes`, `mtime_ns`, `line_count`, `token_estimate`, `parse_ok`, `parse_error`, `indexed_at` |
| `merkle_nodes` | File and directory SHA-256 Merkle hashes (`""` is the repo root) |
| `nodes` | `File` nodes (1 per file, empty `body_text`) and `Function` nodes (`body_text` capped at 30,000 chars with `body_truncated=1` when cut) |
| `edges` | Bidirectional typed edges with `weight`, `confidence`, and `tier` |
| `raw_imports` | Unresolved import strings extracted per file |
| `raw_calls` | Unresolved call sites extracted per file (nullable `caller_node_id` for module-level calls) |

### Edge types and confidence

| Forward Edge | Reverse Edge | Endpoints | Confidence | Tier |
| --- | --- | --- | --- | --- |
| `DEFINES` | `DEFINED_BY` | `File -> Function` | `1.0` | `NULL` |
| `IMPORTS` | `IMPORTED_BY` | `File -> File` | `1.0` | `NULL` |
| `CALLS` | `CALLED_BY` | `Function -> Function` | `1.0` / `0.8` / `0.4` | `same_file` / `imported` / `unique_global` |
| `GIT_CO_CHANGE` | `GIT_CO_CHANGE` | `File <-> File` | `1.0` | `NULL` |

## Language Tier Table

All languages use one config-driven iterative tree-sitter extractor (`indexer/extractor.py` + `indexer/languages.py`). Any grammar that fails to load at runtime downgrades that file to `tier = file` with a warning.

| Language | Grammar | Extensions | Tier | Status |
| --- | --- | --- | --- | --- |
| `python` | `python` | `.py`, `.pyi` | `full` | Verified by fixture + `pallets/click` |
| `javascript` | `javascript` | `.js`, `.mjs`, `.cjs`, `.jsx` | `full` | Verified by fixture + `expressjs/express` |
| `typescript` | `typescript` | `.ts`, `.mts`, `.cts` | `full` | Verified by fixture + `pmndrs/zustand` |
| `tsx` | `tsx` | `.tsx` | `full` | Verified by fixture + `pacocoursey/cmdk` |
| `java` | `java` | `.java` | `full` | Verified by fixture + `google/gson` |
| `go` | `go` | `.go` | `full` | Verified by fixture + `spf13/cobra` |
| `cpp` | `cpp` | `.cpp`, `.cc`, `.cxx`, `.hpp`, `.hh`, `.hxx`, `.h` | `full` | Verified by fixture + `fmtlib/fmt` |
| `rust` | `rust` | `.rs` | `full` | Verified by fixture + `dtolnay/anyhow` |
| `c` | `c` | `.c` | `defs` | Grammar + node types verified; best-effort resolution |
| `csharp` | `csharp` | `.cs` | `defs` | Grammar + node types verified; best-effort resolution |
| `php` | `php` | `.php` | `defs` | Grammar + node types verified; best-effort resolution |
| `ruby` | `ruby` | `.rb` | `defs` | Grammar + node types verified; best-effort resolution |
| `swift` | `swift` | `.swift` | `defs` | Grammar + node types verified; best-effort resolution |
| `kotlin` | `kotlin` | `.kt`, `.kts` | `defs` | Grammar + node types verified; best-effort resolution |
| `r` | `r` | `.r`, `.R` | `file` | File node only |
| `sql` | `sql` | `.sql` | `file` | File node only |
| `html` | `html` | `.html`, `.htm` | `file` | File node only |
| `css` | `css` | `.css` | `file` | File node only |
| `text` | — | all other files | `file` | Default fallback; file node only |

## Heuristics and Known Weaknesses

1. **Import resolution:** Purely syntactic path matching against indexed files (plus basic `tsconfig.json`/`jsconfig.json` `baseUrl` and `paths`). Dynamic imports with computed expressions, Python `from pkg import submod` when `pkg/__init__.py` exists, re-export barrel chains, Go single-package sibling files (which share symbols without `import`), and Java same-package classes (no explicit `import`) are not expanded.
2. **Call resolution:** Strictly name-based in three tiers (`same_file` -> `imported` -> `unique_global` for names >= 4 chars not in the 25-word blocklist). Ambiguity at any tier stops resolution rather than guessing.
   - No type inference, receiver class lookup beyond `self`/`this`/enclosing-class in the same file, or method arity matching; overloaded methods in Java and C++ therefore produce high ambiguity counts.
   - Alias imports (`import foo as bar` or `from x import f as g`) are recorded without local alias tables, so aliased calls will not resolve to the original name.
   - Anonymous callback functions in JS/TS (e.g., `app.get('/', (req, res) => ...)`) are not extracted as standalone `Function` nodes.
   - Chained/subscript/returned callables (e.g., `get_fn()(x)`) are skipped.
3. **Scoped incremental re-resolution:** Re-resolves changed files, prior importers of changed/removed files, files calling any old or new function name in changed/removed files, and (when files are added/removed) files with raw imports matching added/removed paths. When a modified file defines a very common method name (e.g., `finalize`), every file calling `finalize` is conservatively re-resolved so incremental output stays bit-for-bit canonically identical to a forced full re-index.
4. **Git co-change:** Uses `git log <base_commit or HEAD> --no-merges --name-only` strictly before `base_commit` (when `base_commit` is given, that commit itself is dropped). Bulk commits touching more than `max_files_per_commit` (default `30`) files are ignored. Normalized weight is `co_count / sqrt(count_a * count_b)`, symmetrized across the union of per-file top-`10` partners.

## Benchmark Results (500-File Synthetic Python Repo)

Generated with `python scripts/make_synthetic_repo.py /tmp/ontograph_synth_500 --files 500 --seed 1` and measured with `python scripts/bench_index.py /tmp/ontograph_synth_500 --runs 3` (Linux container, Python 3.11.2, single-threaded `jobs=1`).

Graph size: **500 files**, **1,500 functions**, **8,936 total directed edges** (`1,500 DEFINES`, `1,500 DEFINED_BY`, `1,070 IMPORTS`, `1,070 IMPORTED_BY`, `1,883 CALLS`, `1,883 CALLED_BY`, `30 GIT_CO_CHANGE`).

| Scenario | Target | Measured Median (ms) | Files Resolved |
| --- | --- | ---: | ---: |
| 1. Full index (`--force`) | < 15,000 ms | **570.55 ms** | 500 |
| 2. No-op re-index | < 500 ms | **62.79 ms** | 0 |
| 3. Single-file body edit | < 1,000 ms (stretch 100 ms) | **164.08 ms** | 163 |
| 4. Widely-called fn rename | — | **151.34 ms** | 99 |

Stage breakdown (median ms):

- **Full index:** `scan=73.0`, `parse=166.0`, `store=57.7`, `resolve=173.7`, `cochange=38.0`, `finalize=4.1`
- **Single-file body edit:** `scan=47.1`, `parse=0.7`, `store=4.7`, `resolve=89.1`, `finalize=4.6` (the edited leaf file contained a class defining `finalize`, shared by 163 generated classes, so conservative name-based `affected_files` re-resolved all 163 callers)
- **Widely-called fn rename:** `scan=51.3`, `parse=0.4`, `store=11.2`, `resolve=68.4`, `finalize=5.0`

## Resolution Statistics (Real Public Repositories, `--depth=1`)

| Language | Repository | Files | Functions | Parse Failures | Imports Resolved | Calls Resolved | `same_file` | `imported` | `unique_global` | Ambiguous | Unresolved |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `python` | `pallets/click` | 177 | 1,915 | 0 | 332/685 (48.5%) | 1,819/5,310 (34.3%) | 678 | 592 | 549 | 1,303 | 2,188 |
| `javascript` | `expressjs/express` | 216 | 234 | 0 | 64/405 (15.8%) | 139/704 (19.7%) | 99 | 12 | 28 | 17 | 548 |
| `typescript` | `pmndrs/zustand` | 89 | 242 | 0 | 40/170 (23.5%) | 291/1,053 (27.6%) | 81 | 18 | 192 | 42 | 720 |
| `tsx` | `pacocoursey/cmdk` | 70 | 119 | 0 | 11/75 (14.7%) | 38/248 (15.3%) | 34 | 1 | 3 | 0 | 210 |
| `java` | `google/gson` | 319 | 3,642 | 0 | 1,148/2,830 (40.6%) | 5,691/24,245 (23.5%) | 2,139 | 2,454 | 1,098 | 7,004 | 11,550 |
| `go` | `spf13/cobra` | 65 | 595 | 0 | 1/190 (0.5%) | 2,267/4,125 (55.0%) | 800 | 2 | 1,465 | 155 | 1,703 |
| `cpp` | `fmtlib/fmt` | 148 | 5,055 | 0 | 173/799 (21.6%) | 5,788/19,636 (29.5%) | 3,373 | 1,823 | 592 | 5,747 | 8,101 |
| `rust` | `dtolnay/anyhow` | 54 | 262 | 0 | 50/221 (22.6%) | 289/736 (39.3%) | 219 | 48 | 22 | 128 | 319 |

## Running Tests

```bash
pytest
```

## Phase 1 Green Gate (Human Verification Required)

Automated tests verify grammar node kinds, extraction tables, resolution determinism, incremental-equals-full equivalence, git co-change leak safety, and hostile-input survival. Before advancing to Phase 2, a human must run `ontograph handcheck` on representative repositories for **10 sampled `CALLS` edges per `full`-tier language** and record the judged precision.
