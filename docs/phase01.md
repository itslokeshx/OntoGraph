# Phase 1 Usage & Operations Guide

## Installation

```bash
uv sync --extra dev
.venv/bin/ontograph doctor
```

## Indexing & Incremental Updates

```bash
# Cold or incremental sync (uses mtime+size hints to skip unchanged files)
ontograph index /path/to/repo

# Force full backup-and-rebuild or verify every byte hash on disk
ontograph index /path/to/repo --force
ontograph index /path/to/repo --verify-hashes

# Historical co-change isolated strictly before a pre-fix commit
ontograph index /path/to/repo --base-commit <sha>
```

## Inspecting Symbols, Graph & Source

```bash
ontograph stats /path/to/repo
ontograph search /path/to/repo "payment failed"
ontograph symbol /path/to/repo "submitOrder"
ontograph neighbors /path/to/repo <node_id> --direction out
ontograph trace /path/to/repo <node_id> --depth 2
ontograph verify-source /path/to/repo --path src/app.ts --line-start 1 --line-end 20
ontograph audit /path/to/repo --reparse
ontograph export /path/to/repo --format json > graph.json
```

## Sampling & Reviewing Edges

```bash
# Generate a stratified review queue with BLANK verdicts (verdict=null)
ontograph sample-edges /path/to/repo --n 40 --seed 42 --out queue.jsonl

# Score an independently adjudicated queue
ontograph handcheck /path/to/repo --file queue.jsonl --json
```

## Tests & Benchmarks

```bash
.venv/bin/pytest -q
.venv/bin/ruff check src tests eval benchmarks scripts
.venv/bin/mypy --config-file pyproject.toml
.venv/bin/python -m benchmarks.level_a --scales 100,500,1000,5000
```

## Troubleshooting & Cache Cleanup

- Index state lives outside the repository under `~/.cache/ontograph/<workspace_id>/` (override via `ONTOGRAPH_CACHE_DIR` or `--cache-dir`).
- To purge a repository cache cleanly, delete its `<cache_dir>` directory and re-run `ontograph index`.
- Incompatible prior SQLite schema versions raise `SchemaMismatchError`; pass `--force` to move the old database to `<db>.bak.<timestamp>` and reinitialize cleanly.
