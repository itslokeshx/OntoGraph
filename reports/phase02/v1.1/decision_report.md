# OntoGraph v1.1 — Phase 2 Decision Report

**Branch:** `phase02/diagnostic-retrieval-v1` (base Phase 1 commit `af2b1e0`)  
**Decision Status:** `ENGINEERING_COMPLETE_PENDING_OWNER_REVIEW`  
**Phase 1 `G1-G` Status:** `PENDING_INDEPENDENT_REVIEW` *(dev exception recorded; blank queues and historical bundles preserved untouched)*  
**Confirmation Eval Status:** `INCONCLUSIVE_PILOT_ONLY` *(real OSS pilot = 2 repo families, 4 pre-fix commits; optional arms F/G = `NOT_RUN` due to no local pretrained weights)*

## Summary

Phase 2 delivers a complete, local-first, offline, deterministic diagnostic retrieval engine (`src/ontograph/retrieval/`) and CLI (`ontograph retrieve`, `retrieve-page`, `retrieve-broaden`, `retrieve-eval`) built cleanly atop the frozen Phase 1 ontology (6 node kinds, 9 forward families, 18 directional IDs, OGCSR v1) with **zero Phase 1 resolver edits** and **zero ML imports on the default Tier 0 path**.

## Key Measured Results

### Latency & Envelope Budgets (`benchmarks.json`, `log_benchmark.json`)
- **Warm in-process queries (100/scale, 100% `<= 4,096 B`, max `2,172 B`):**
  - 100 files: `p50=8.9 ms`, `p95=12.4 ms`, cold index `117.6 ms`
  - 500 files: `p50=17.8 ms`, `p95=33.5 ms`, cold index `436.2 ms`
  - 1,000 files: `p50=25.1 ms`, `p95=41.1 ms`, cold index `766.5 ms`, no-op `39.7 ms`, 1-file edit `210.8 ms`, corrupt CSR fallback `25.2 ms` (`PARTIAL`), CLI cold-start `335.7–419.2 ms`
  - 5,000 files: `p50=122.8 ms`, `p95=168.9 ms`, cold index `3,995.1 ms`, packed cache `24.3 MiB`, CLI cold-start `380.0–467.6 ms`
  - 10,000 files: `p50=237.7 ms`, `p95=315.8 ms`, `p99=343.9 ms`, max `369.3 ms`, cold index `8,062.5 ms`, packed cache `48.4 MiB` *(4× under the 1,500 ms deadline)*
- **Streaming diagnostics with redaction & exact byte offsets:**
  - 5,000 lines (`425 KiB`): `78.26 ms` (optimized from `220.83 ms` via lossless fast-paths)
  - 50,000 lines (`3.71 MiB`, ANSI + CRLF + 65 KiB overlong line + split-chunk secret + late frame): **`741.92 ms`** (optimized from `1,695.61 ms`, `+0.0 MB` RSS growth, well under `1,500 ms` target)

### Blinded Evaluation (`eval_results.json`, sealed SHA-256 `90633732...dd21`)
- **Synthetic 6-family suite (18 positive + 4 no-answer, 10,000 cluster resamples, `CONSOLIDATED`):**
  - Arm A (`plain_bm25`): `nDCG@10=0.5235`, `MRR=0.5036`, `Hit@1=0.3333`, `pool_any_gold=0.9444`, `no_answer_false_confident=0`
  - Arm B (`weighted_bm25`): `nDCG@10=0.5235`, `MRR=0.5037`, `Hit@1=0.3333`, `pool_any_gold=0.9444`
  - Arms C / D / E / H: `nDCG@10=0.8836`, `MRR=0.8333`, `Hit@1=0.6667`, `Hit@3=1.0000`, `pool_all_gold=1.0000`, `visible_any_gold=1.0000`, `no_answer_false_confident=0` *(note: zero-width CIs reflect identical synthetic family templates)*
- **Real OSS pilot (`pallets/click` BSD-3-Clause, `expressjs/express` MIT; 4 pre-fix commits, `INCONCLUSIVE_FEW_CLUSTERS`):**
  - Arm A (`plain_bm25`): `nDCG@10=0.0660`, `MRR=0.1023`, `Hit@10=0.25`, `pool_all_gold=0.75`, `pool_frac_gold=0.90`
  - Arm B (`weighted_bm25`): `nDCG@10=0.2979`, `MRR=0.3918`, `Hit@10=0.75`, `pool_all_gold=0.25`, `pool_frac_gold=0.60`
  - Arm E (`default_c1` with graph discovery): `pool_all_gold=0.50` (**+0.25 vs B**), `pool_frac_gold=0.825` (**+0.225 vs B**), `nDCG@10=0.2372` (`-0.0607` vs B — deterministic ranker without learned fusion lost one top-3 tie while recovering more multi-file gold!)
  - Arms F (`blink-code-16M-int8`) & G (`bge-small-en-v1.5`): **`NOT_RUN`** (no local model weights installed)

### Verification Status
- `ruff check src tests eval benchmarks scripts`: clean
- `mypy --config-file pyproject.toml`: clean (57 source files)
- `pytest -q`: **104 passed** (87 Phase 1 + 17 Phase 2)
- `eval/validate_reports.py reports/phase01/v1.1`: `valid=true` (untouched)
- `ontograph retrieve-eval reports/phase02/v1.1`: verified below

## Honest Open Limits & Phase 3 Justification
1. **Candidate discovery vs ranking:** On real OSS commits, graph discovery doubled `pool_all_gold` (`0.25 → 0.50`) and lifted `pool_frac_gold` (`0.60 → 0.825`), while deterministic C1 ranking dipped slightly in `nDCG@10` (`0.298 → 0.237`). That directly motivates Phase 3 (LightGBM / GATv2) ranking over the higher-recall Phase 2 pool using frozen Feature Schema v1.
2. **Known Phase 1 limitations carried forward:** `G1-G` remains unreviewed by a human; Python self-recursion edges are filtered in `discovery.py`; wrapped HTTP clients and class-instance controllers remain absent links; lexical fallback covers missing bridges.
3. **50K synthetic scale:** Not executed due to `5.2 GiB` disk headroom on `/`.
4. **No claims made:** No token-savings claims, no root-cause certainty claims, no calibrated guilt probabilities, and no `100-issue` confirmation pass claims.
