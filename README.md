# OntoGraph — Phase 1 (Config-Driven Multi-Language Indexer)

> **Status:** **Stage 01 / Phase 1 Completed — Practical Green Gate Passed** (milestone tag `v0.1.0-indexer` on `35869e6`; **89/89** human + AI-assisted sample verdicts across **8/8** full-tier language configurations, **95/95** automated tests passing). **Next:** Stage 02 — Baseline & Data.

Phase 1 of OntoGraph indexes source repositories into a deterministic SQLite code graph (`schema_version = 3`) containing `File` and `Function` nodes, bidirectional typed edges (`DEFINES`/`DEFINED_BY`, `IMPORTS`/`IMPORTED_BY`, `CALLS`/`CALLED_BY`, `GIT_CO_CHANGE`), raw extraction facts (`raw_imports`, `raw_calls`) for incremental re-resolution, and directory-level Merkle hashes.

Downstream phases (`engine/`, `mcp_server/`, `eval/`) remain placeholder directories until Stage 02+ begins.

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

Show node/edge counts, file breakdown by language and tier, parse failures, and consistently defined import/call-site and distinct-edge metrics (without dividing distinct directed `CALLS` edges by raw call-site counts).

```bash
ontograph stats /path/to/repo
ontograph stats /path/to/repo --db /tmp/repo.db --json
```

### `ontograph query`

Inspect graph relationships with `path:line` locations. By default, `callers` and `callees` return the **trusted graph** (`confidence >= 0.5`). Pass `--include-speculative` to include lower-confidence candidates (`unique_global`, `member_guess`). When a function name is ambiguous, all matches are listed with 1-based indices for `--pick N`.

```bash
ontograph query /path/to/repo callers clean
ontograph query /path/to/repo callees process --pick 1
ontograph query /path/to/repo callees process --include-speculative
ontograph query /path/to/repo functions-in app.py
ontograph query /path/to/repo imports-of app.py
ontograph query /path/to/repo importers-of utils.py
ontograph query /path/to/repo cochange app.py
```

### `ontograph sample-edges`

Print deterministic random `CALLS` edges for spot-checking. Defaults to trusted edges (`confidence >= 0.5`); pass `--include-guesses` (or `--experimental`) to include speculative candidates (`< 0.5`).

```bash
ontograph sample-edges /path/to/repo --n 10 --seed 1
ontograph sample-edges /path/to/repo --language python --tier imported --min-confidence 0.8
ontograph sample-edges /path/to/repo --include-guesses --n 10 --seed 3
```

### `ontograph handcheck`

Interactive verifier displaying source context around the call site and the start of the callee, appending verdicts (`yes` / `no` / `skip`) to a resumable JSON file and printing per-language and per-tier accuracy on quit or completion. Defaults to trusted edges (`confidence >= 0.5`); pass `--include-guesses` (or `--experimental`) to inspect speculative candidates as well.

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

Every connection sets `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and `PRAGMA synchronous = NORMAL`. Schema version mismatch raises `SchemaVersionError` without deleting data; pass `ontograph index --force` to explicitly rebuild an outdated database file from scratch.

| Table | Purpose |
| --- | --- |
| `meta` | `schema_version` (`3`), `repo_root`, `root_hash`, `indexed_at`, `cochange_base_commit`, `cochange_head_seen`, `config_version` |
| `files` | Indexed repo-relative POSIX paths, `language`, `tier`, `package_name`, `sha256`, `size_bytes`, `mtime_ns`, `line_count`, `token_estimate`, `parse_ok`, `parse_error`, `indexed_at`, per-file call-site outcome counts |
| `merkle_nodes` | File and directory SHA-256 Merkle hashes (`""` is the repo root) |
| `nodes` | `File` nodes (1 per file, empty `body_text`) and `Function` nodes (`body_text` capped at 30,000 chars with `body_truncated=1` when cut) |
| `edges` | Bidirectional typed edges with `weight`, heuristic `confidence`, and `tier` |
| `raw_imports` | Unresolved import strings extracted per file |
| `raw_calls` | Unresolved call sites extracted per file (nullable `caller_node_id` for module-level calls, receiver type/package hints, call kind, and lexical binding metadata) |

### Edge types, trusted vs. speculative views, and confidence weights

`confidence` on `CALLS`/`CALLED_BY` edges is a **heuristic resolution weight (not a calibrated probability)**:

- **Trusted graph (`confidence >= 0.5`, default for queries and downstream GNN consumption):** `same_file` (`1.0`), `same_package` (`0.9`), `typed_member` (`0.9`), `imported` (`0.8`). Use `store.trusted_neighbors(...)`, `store.trusted_edges(...)`, or `store.graph_edges(trusted_only=True)` in Python, and default `ontograph query` / `ontograph sample-edges` / `ontograph handcheck`.
- **Experimental / speculative graph (includes `confidence < 0.5`):** adds `unique_global` (`0.4`) and `member_guess` (`0.2`). Known external calls are excluded from both trusted and speculative internal edges, and low-confidence candidates are never silently promoted to trusted edges.

### Call Metric Definitions

OntoGraph reports call-site and edge metrics separately:

- **Raw call-site count (`calls_raw`):** Extracted call sites in `raw_calls`.
- **Resolved call-site count (`resolved_call_sites`):** Call sites inside functions that resolved to an internal target (`trusted_call_sites + speculative_call_sites`).
- **External call-site count (`external_call_sites`):** Call sites with positive lexical/import evidence pointing outside the repository (stdlib, third-party packages, `::`/prelude external paths).
- **Ambiguous / Unresolved call-site counts:** Internal/unattributed call sites that hit multiple candidates (`ambiguous_calls`) or found no valid binding (`unresolved_calls`).
- **Distinct directed `CALLS` edge counts (`distinct_calls_edges`):** Deduplicated `(caller_id, callee_id)` edges in `edges`, partitioned into `trusted_calls_edges` (`conf >= 0.5`) and `speculative_calls_edges` (`conf < 0.5`).

| Forward Edge | Reverse Edge | Endpoints | Heuristic Weight | Tier |
| --- | --- | --- | --- | --- |
| `DEFINES` | `DEFINED_BY` | `File -> Function` | `1.0` | `NULL` |
| `IMPORTS` | `IMPORTED_BY` | `File -> File` | `1.0` | `NULL` |
| `CALLS` | `CALLED_BY` | `Function -> Function` | `1.0` / `0.9` / `0.9` / `0.8` / `0.4` / `0.2` | `same_file` / `same_package` / `typed_member` / `imported` / `unique_global` / `member_guess` |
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

1. **Import resolution:** Syntactic path matching against indexed files using `tsconfig.json`/`jsconfig.json` (`baseUrl` / `paths`), `go.mod` module paths (`Go`), `Cargo.toml` package names (`Rust`), Java packages/wildcards, and C/C++ `#include` paths. Dynamic imports with computed expressions, transitive re-export barrels beyond direct module bindings, and external library headers remain unexpanded.
2. **Call resolution & lexical ownership:**
   - Lexical bindings (local parameters, local variables/destructured bindings, named function expressions, local imports/aliases) are resolved before same-file, same-package, wildcard-import, or global fallback heuristics. Known external imports/stdlibs (`bytes`, `os`, `require('send')`, `std::*`, `java.util.*`, etc.) stop resolution cleanly without generating internal or speculative edges.
   - Plain calls (`call_kind == "call"`) obey language callable ownership rules and do not fall back to unrelated methods (`Go` receiver methods, `Rust` trait/inherent methods, unrelated C++ namespaces).
   - Method/member calls use enclosing `self`/`this`/`cls`/`super`, shallow parameter/local/new/field receiver types (`typed_member`), or fall back to speculative `member_guess` (`0.2`) only when unambiguous and not a `nested`/`operator` definition.
3. **Scoped incremental re-resolution:** Re-resolves changed files, prior importers of changed/removed files, files calling any old or new function name (or aliased `lexical_symbol`) in changed/removed files, and (when files are added/removed) files with raw imports matching added/removed paths so incremental updates match forced full indexing bit-for-bit.
4. **Git co-change:** Uses `git log <base_commit or HEAD> --no-merges --name-only` strictly before `base_commit` (when `base_commit` is given, that commit itself is dropped). Bulk commits touching more than `max_files_per_commit` (default `30`) files are ignored. Normalized weight is `co_count / sqrt(count_a * count_b)`, symmetrized across the union of per-file top-`10` partners.

## Benchmark Results (500-File Synthetic Python Repo)

Generated with `python scripts/make_synthetic_repo.py /tmp/ontograph_synth_500 --files 500 --seed 1` and measured with `python scripts/bench_index.py /tmp/ontograph_synth_500 --runs 3` (Linux, Python 3.12, single-threaded `jobs=1`).

Graph size: **500 files**, **1,500 functions**, **8,936 total directed edges** (`1,500 DEFINES`, `1,500 DEFINED_BY`, `1,070 IMPORTS`, `1,070 IMPORTED_BY`, `1,883 CALLS`, `1,883 CALLED_BY`, `30 GIT_CO_CHANGE`).

| Scenario | Target | Measured Median (ms) | Files Resolved |
| --- | --- | ---: | ---: |
| 1. Full index (`--force`) | < 15,000 ms | **781.19 ms** | 500 |
| 2. No-op re-index | < 500 ms | **44.90 ms** | 0 |
| 3. Single-file body edit | < 1,000 ms | **174.72 ms** | 163 |
| 4. Widely-called fn rename | — | **135.62 ms** | 99 |

Stage breakdown (median ms):

- **Full index:** `scan=41.68`, `parse=441.48`, `store=55.45`, `resolve=153.79`, `cochange=17.15`, `finalize=3.61`
- **Single-file body edit:** `scan=38.19`, `parse=1.60`, `store=5.90`, `resolve=91.05`, `finalize=5.30`
- **Widely-called fn rename:** `scan=25.29`, `parse=0.46`, `store=6.49`, `resolve=65.88`, `finalize=3.32`

## Resolution Statistics (Pinned Public Repositories)

| Language | Repository | Files | Functions | Imports Resolved | Raw Call Sites | Resolved Sites (`Trusted` / `Spec`) | External Sites | Ambig / Unres Sites | Distinct `CALLS` (`Trusted` / `Spec`) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `python` | `pallets/click` | 177 | 1,915 | 165/685 (24.1%) | 5,310 | 996 (855 / 141) | 729 | 681 / 2,904 | 775 (648 / 127) |
| `javascript` | `expressjs/express` | 216 | 234 | 58/405 (14.3%) | 704 | 169 (75 / 94) | 83 | 19 / 433 | 122 (58 / 64) |
| `typescript` | `pmndrs/zustand` | 89 | 242 | 38/170 (22.4%) | 1,053 | 77 (76 / 1) | 240 | 22 / 714 | 53 (52 / 1) |
| `tsx` | `pacocoursey/cmdk` | 70 | 119 | 11/75 (14.7%) | 248 | 33 (32 / 1) | 57 | 0 / 158 | 30 (29 / 1) |
| `java` | `google/gson` | 319 | 3,642 | 1,085/2,830 (38.3%) | 24,242 | 6,503 (5,864 / 639) | 6,962 | 5,217 / 5,560 | 4,828 (4,323 / 505) |
| `go` | `spf13/cobra` | 65 | 595 | 159/190 (83.7%) | 4,125 | 2,298 (2,000 / 298) | 1,461 | 2 / 364 | 1,604 (1,414 / 190) |
| `cpp` | `fmtlib/fmt` | 148 | 4,942 | 172/799 (21.5%) | 19,078 | 4,106 (3,207 / 899) | 1,409 | 4,246 / 9,317 | 2,960 (2,323 / 637) |
| `rust` | `dtolnay/anyhow` | 54 | 262 | 55/221 (24.9%) | 736 | 267 (239 / 28) | 126 | 68 / 275 | 157 (136 / 21) |

## Running Tests

```bash
pytest
```

## Stage 01 Status — Practical Green Gate Passed

Stage 01 (Tasks 01–05, `schema_version = 3`) is closed for feature development and frozen at `v0.1.0-indexer` (`35869e6`):

- **Automated verification:** `95 / 95` tests passing (`pytest -q`), `0` SQLite integrity violations across indexed benchmark repositories, and verified incremental-equals-full canonical equivalence.
- **Language sample precision (`89 / 89` recorded verdicts across `8 / 8` configs; threshold `>= 85%`):**
  - `python` (`pallets/click`): `10 / 10`
  - `javascript` (`expressjs/express`): `19 / 19`
  - `typescript` (`pmndrs/zustand`): `10 / 10`
  - `tsx` (`pacocoursey/cmdk`): `10 / 10`
  - `java` (`google/gson`): `10 / 10`
  - `go` (`spf13/cobra`): `10 / 10`
  - `cpp` (`fmtlib/fmt`): `10 / 10`
  - `rust` (`dtolnay/anyhow`): `10 / 10`
- **Documented limitations carried forward into Stage 02:**
  - Dynamic dispatch and complex type inference remain limited.
  - JavaScript and TypeScript call-graph coverage remains relatively low.
  - Speculative edges (`confidence < 0.5`) must stay excluded from default GNN inputs (`trusted_only=True`).
  - Small sampled sets demonstrate practical engineering readiness rather than repository-wide 100% precision.
  - Sample verification combined human review and AI-assisted source inspection rather than fully independent evaluation.
  - Pre-`base_commit` Git co-change leakage prevention must be explicitly verified before constructing Stage 02 training datasets.
- **Next stage:** Stage 02 — Baseline & Data (dataset construction and retrieval baselines).
