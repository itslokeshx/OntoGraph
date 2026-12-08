# Phase 2 retrieval and evaluation

The retrieval engine reads a published schema 8 ontology and writes derived features to a separate SQLite database. BM25 indexes paths, symbols, and source text. The semantic signal uses 384-dimensional CPU embeddings from `sentence-transformers/all-MiniLM-L6-v2` at revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`. Graph-aware variants use traceback evidence and typed ontology relationships.

## Local retrieval

```bash
python -m pip install -e '.[dev,phase2]'
ontograph doctor --prefetch

P2="$HOME/.local/share/ontograph/phase02"
mkdir -p "$P2"
ontograph index tests/fixtures/full_stack_web --db "$P2/web.sqlite" --no-cochange
OMP_NUM_THREADS=4 python -m engine.retrieve "$P2/web.sqlite" \
  'The order button does nothing after I submit it' --allow-model-download
OMP_NUM_THREADS=4 HF_HUB_OFFLINE=1 python -m engine.retrieve "$P2/web.sqlite" \
  'The order button does nothing after I submit it' --detail evidence --ego -k 10
```

The first retrieval acquires model assets and builds the sidecar. Set `HF_HUB_OFFLINE=1` after acquiring assets. Compact results contain the snapshot, status, paths and scores. Scores are relative ranking values. Evidence adds matched symbols and per-signal scores. Diagnostic mode adds ranking configuration and traceback detection. Ego graphs cap output at 300 nodes with up to two hops, typed relations and parent-file links.

## Benchmark reproduction

Use a dedicated shell and a durable directory outside the benchmark repositories. Each run checks out the exact pre-fix SHA, indexes available source, mines history reachable from the benchmark base, and ranks against the issue text. Patch-derived labels are opened for scoring after ranking and graph construction.

```bash
P2="$HOME/.local/share/ontograph/phase02"
export OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
python -m eval.phase2_manifest "$P2/data" "$P2/manifests" reports/stage02/pilot-ids.json
python -m eval.phase2_audit "$P2/manifests"
python -m eval.phase2_run "$P2/manifests" "$P2/development" --limit 20 --scratch "$P2/scratch"
python -m eval.phase2_report "$P2/development" "$P2/manifests/manifest-summary.json" \
  "$P2/reports/development" --freeze

FREEZE="$P2/reports/development/freeze.json"
for split in validation holdout lite train; do
  python -m eval.phase2_run "$P2/manifests" "$P2/$split" \
    --split "$split" --freeze "$FREEZE" --scratch "$P2/scratch"
  python -m eval.phase2_report "$P2/$split" "$P2/manifests/manifest-summary.json" \
    "$P2/reports/$split" --split "$split" --use-freeze "$FREEZE"
  python -m eval.phase2_audit "$P2/manifests" --graphs "$P2/$split/graphs"
done
```

The development smoke contains the first 20 issues in manifest order. The runner selects 100 validation and 1,000 training issues by deterministic round-robin across repositories. It attempts every retained holdout and Lite issue. Repeating the command reuses matching completed receipts. With `--scratch`, the runner retains one repository's working tree and indexes at a time per process. Case receipts and selected candidate graphs are saved under the result directory. A run can take hours or longer depending on the corpus and CPU.

Metrics use exact canonical paths and score existing changed source at the pre-fix checkout. Added files and test paths are excluded from eligible gold. MRR is measured through rank 300. Reported token counts use the pinned MiniLM tokenizer. The manifests, exclusion ledger, baseline, and full-stack and cache measurements are in [Phase 2 evidence](../reports/stage02/).

## Validation coverage table

The frozen validation summary stores post-cap graph coverage and equal-budget flat coverage side by side under the selected configuration, in `coverage["10"]`. Read both columns at the same issue count and unique-file budget.

```bash
python -m scripts.phase2_validation_table "$P2/reports/validation/summary.json" \
  > "$P2/reports/validation/coverage.md"
```

## React and Express demo

```bash
P2="$HOME/.local/share/ontograph/phase02"
mkdir -p "$P2/demos"
git clone https://github.com/cypress-io/cypress-realworld-app "$P2/demos/realworld-app"
git -C "$P2/demos/realworld-app" checkout --detach 0729f68ac220f7cda4ad09c5693dba11d7c532c6
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 HF_HUB_OFFLINE=1 python -m scripts.phase2_demo \
  "$P2/demos/realworld-app" "$P2/demos/realworld.sqlite" "$P2/demos/realworld-report.json"
```
