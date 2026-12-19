# Phase 1 Reproduction & Operations Runbook

- **Branch:** `phase01/repository-intelligence-v1`
- **Measurement Base Commit:** `875cea3d38ff73ee46e049e738b599fd27895bcd`

## 1. Installation & Environment Check
```bash
uv sync --extra dev
.venv/bin/ontograph doctor --json
```
Verifies Python `3.12.3`, SQLite `3.45.1` + `FTS5`, NumPy/SciPy, and offline Tree-sitter ABIs (`javascript: 15`, `typescript: 14`, `tsx: 14`, `python: 15`) with cache paths and schema version `1`.

## 2. Indexing a Repository & Incremental Updates
```bash
# Initial index (or fast incremental update using mtime+size hints)
.venv/bin/ontograph index /path/to/repo

# Re-verify every byte SHA-256 on disk during sync
.venv/bin/ontograph index /path/to/repo --verify-hashes

# Force backup and fresh rebuild (moves old SQLite DB to <db>.bak.<timestamp>)
.venv/bin/ontograph index /path/to/repo --force

# Historical co-change isolated strictly before a pre-fix commit
.venv/bin/ontograph index /path/to/repo --base-commit <sha>

# Skip historical git co-change extraction
.venv/bin/ontograph index /path/to/repo --no-cochange
```

## 3. Inspecting Symbols & Graph Relationships
```bash
.venv/bin/ontograph stats /path/to/repo --json
.venv/bin/ontograph symbol /path/to/repo "submitOrder"
.venv/bin/ontograph neighbors /path/to/repo <node_id_or_key> --direction out --json
.venv/bin/ontograph trace /path/to/repo <node_id_or_key> --depth 2 --direction both --max-nodes 128
.venv/bin/ontograph export /path/to/repo --format json --out graph.json
```

## 4. Searching & Recovering Byte-Exact Source
```bash
# Weighted SQLite FTS5 lexical search (path=3.0, identifiers=2.5, literals=2.0, body=1.0)
.venv/bin/ontograph search /path/to/repo "payment failed"

# Verify CAS SHA-256 round-trip or slice exact line ranges
.venv/bin/ontograph verify-source /path/to/repo --path src/app.ts --line-start 1 --line-end 40
.venv/bin/ontograph audit /path/to/repo --reparse --json
```

## 5. Sampling & Adjudicating Sampled Edges
```bash
# Export stratified review queue with blank verdicts (verdict=null)
.venv/bin/ontograph sample-edges /path/to/repo --n 40 --seed 42 --out queue.jsonl

# After independent human adjudication edits in queue.jsonl (CORRECT|INCORRECT|UNCERTAIN|SKIPPED):
.venv/bin/ontograph handcheck /path/to/repo --file queue.jsonl --json
```

## 6. Running Test Suites & Static Analysis
```bash
.venv/bin/pytest -v
.venv/bin/ruff check src tests eval benchmarks scripts
.venv/bin/mypy --config-file pyproject.toml
```

## 7. Running Scale Benchmarks & Real-Repo Validation
```bash
# Level A synthetic benchmark suite (100..5,000 files; add 10000,50000 as needed)
.venv/bin/python -m benchmarks.level_a --scales 100,500,1000,5000 --repetitions 5 --out reports/phase01/benchmark_results.json

# Pinned real OSS repositories (requires outbound git clone access unless pre-cached)
PYTHONPATH=src:. .venv/bin/python -m scripts.run_real_repos

# Rebuild Phase 1 summary JSON & markdown receipts from benchmark outputs
PYTHONPATH=src:. .venv/bin/python -m scripts.generate_phase01_reports
```

## 8. Troubleshooting, Cache Cleanup & Schema Compatibility
- **Default cache directory:** `~/.cache/ontograph/<workspace_id>/` (`0o700` permissions). Override via `--cache-dir` or `ONTOGRAPH_CACHE_DIR`.
- **Clean cache purge:** Delete `~/.cache/ontograph/<workspace_id>/` (or the custom `--cache-dir` path) and run `ontograph index <repo>`.
- **Locked database / interrupted run:** Re-run `ontograph index <repo>` — `recover_and_cleanup_orphans()` inspects `ready_gen` and automatically rolls back corrupt or half-published `graph_gen_<N>/` directories to the last valid snapshot without deleting active reader leases.
- **Incompatible SQLite schema:** Opening an incompatible schema version raises `SchemaMismatchError` with version details without modifying the database. Pass `--force` to `ontograph index <repo> --force` to back up the old DB to `<db>.bak.<timestamp>` and initialize Schema v1 cleanly.
