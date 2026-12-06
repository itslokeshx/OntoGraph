# Reproducing Stage 01

Use a Linux checkout, Python 3.12.3, Git, Node 22.23.1 and TypeScript 5.9.3 for the recorded configuration. The optional oracle tools are Go 1.22.2, JDK 21.0.11, GCC 13.3.0, Rust 1.93.0 with the checked-in Cargo lockfile, and the Python libclang 18.1.1 wheel. Environment metadata in each measurement includes the analysis commit, parser versions, machine and exact script arguments.

## Setup and tests

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'tree-sitter==0.27.0' 'tree-sitter-language-pack==1.29.0' 'pytest==9.2.0'
python -m pip install --no-deps -e .
ontograph doctor --prefetch
python -m pytest -q
```

The grammar prefetch is an explicit network operation. Default indexing uses the cache and includes an analysis fingerprint. The evaluation uses explicit pinned full Git commits. Git checkout and optional tool installation need network access when caches are empty.

## Archive and repository validation

```bash
work=$(mktemp -d)
ts_dir="$work/typescript"
npm install --ignore-scripts --prefix "$ts_dir" typescript@5.9.3
ts_compiler="$ts_dir/node_modules/typescript/lib/typescript.js"
python -m scripts.evaluate_stage01 "$work/real" --output "$work/real-reports" \
  --typescript-compiler "$ts_compiler"
python -m scripts.controlled_stage01 "$work/controlled" --output "$work/controlled-reports"
python -m scripts.audit_constructs_stage01 "$work/constructs" --output "$work/construct-audit.json"
python -m scripts.validate_controlled_stage01 "$work/controlled" --go "$(command -v go)" \
  --typescript-cli "$ts_dir/node_modules/typescript/lib/tsc.js" --output "$work/fixture-compilers.json"
ontograph audit "$work/real/pytest" --db "$work/pytest.stage01.sqlite" --reparse
ontograph verify-source "$work/real/pytest" --db "$work/pytest.stage01.sqlite"
ontograph verify-graph "$work/real/pytest" --db "$work/pytest.stage01.sqlite"
ontograph inspect "$work/real/pytest" src/_pytest/config/__init__.py \
  --db "$work/pytest.stage01.sqlite" --syntax
ontograph export "$work/real/pytest" --db "$work/pytest.stage01.sqlite" --canonical > "$work/pytest.jsonl"
```

Controlled fixture ground truth files are generated alongside the controlled repositories. Their SHA-256 digests and Git commits appear in the evaluation reports. Replaying cumulative fixture mutations, process termination and writer concurrency uses `tests/test_publication.py` and `tests/test_incremental_equals_full.py`. Co-change history tests use `tests/test_git_cochange.py`.

## Semantic evaluation and human review

```bash
python -m pip install 'libclang==18.1.1'
GOTOOLCHAIN=local GOPROXY=off go build -o "$work/go-oracle" scripts/oracles/go.go
cargo build --locked --manifest-path scripts/oracles/rust/Cargo.toml --target-dir "$work/rust-target"
python -m scripts.oracle_stage01 "$work" --output "$work/oracle-reports" \
  --typescript-compiler "$ts_compiler" --go-oracle "$work/go-oracle" \
  --rust-oracle "$work/rust-target/debug/ontograph-source-oracle"
python -m scripts.sample_stage01 "$work" --oracles "$work/oracle-reports" --output "$work/review" --limit 100 --seed 1
ontograph handcheck "$work/real/pytest" --language python --n 100 --seed 1 \
  --db "$work/pytest.stage01.sqlite" --out "$work/python-human.json"
```

The raw oracle rows are compressed JSON Lines. The Rust source oracle excludes cfg-conditioned definitions from positive bindings. Their first three values are source path, start byte and end byte. The next three are the oracle target path, line and optional name. The remaining values are structural outcome, rule, target path, start line, name, end line, start byte, end byte, optional compiler implementation span and agreement boolean. Missing predictions appear as unresolved. A mismatched positive prediction contributes one false positive and one missed expected relationship. The stratified review queue includes unreviewed entries with source, caller and declaration locations. Retrieve exact bytes and use those spans to inspect the complete caller and imports. An independent reviewer supplies verdicts and reviewer provenance separately.

## Performance and migration

```bash
GIT_AUTHOR_DATE='2020-01-01T00:00:00Z' GIT_COMMITTER_DATE='2020-01-01T00:00:00Z' \
  python -m scripts.make_synthetic_repo "$work/synthetic" --files 500 --seed 1
python -m scripts.bench_index "$work/synthetic" --runs 3 --json > "$work/bench-v7.json"
python -m scripts.profile_stage01 "$work/scale" --output "$work/scale-reports"
python_exec=$(command -v python)
git worktree add --detach "$work/baseline" 35869e6
(
  cd "$work/baseline"
  "$python_exec" -m scripts.bench_index "$work/synthetic" --runs 3 --json > "$work/bench-v3.json"
  "$python_exec" -m indexer index "$work/synthetic" --db "$work/old-schema.sqlite" --json
)
ontograph index "$work/synthetic" --db "$work/old-schema.sqlite" --force --json
ontograph audit "$work/synthetic" --db "$work/old-schema.sqlite" --reparse
```

The benchmark repeats four operations against the same synthetic workload and reports medians. Operating-system disk caches are left in their normal state. The scalability script records one run per workload in a separate process and reports direct timing, peak RSS, archive size, SQLite size and resource counters. Full rebuild measurements include the configured archive, syntax and semantic work. Compiler helper timing appears in real indexing reports under `index.timings.provider`.

Regenerate the checked-in aggregate summaries and Markdown matrices from the raw reports with the commands below.

```bash
python -m scripts.aggregate_stage01 reports/stage01
python -m scripts.summarize_stage01 reports/stage01 > reports/stage01/evaluation_matrices.md
```
