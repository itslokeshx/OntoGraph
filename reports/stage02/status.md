# Phase 2 verification status

**Green Gate: BLOCKED.** The implementation and development smoke have evidence. Repository-disjoint validation, the independent cross-language holdout, SWE-bench Lite, and training graph export remain in the frozen evaluation queue.

Phase 1 baseline `6bc8db0` passed 126 tests. The current full suite passed **128 tests in 31.26 seconds**, including the frozen Phase 1 tests. The Phase 2 development trial ran with source commit `152ba29`, real frozen MiniLM weights, and exact benchmark base commits. The current branch preserves the Phase 1 indexer, schema, and tests. The benchmark runner now uses bounded repository scratch space and checks the frozen configuration on final reports.

## Development results

All 20 planned cases finished and had eligible gold. The set contains four Express issues and 16 Day.js issues. The frozen configuration uses bounded graph propagation, RRF, and maximum chunk aggregation. Recall and Hit columns list percentages at ranks 1, 3, 5, and 10. MRR is measured through rank 300.

| Configuration | Recall (%) | Hit (%) | MRR |
| --- | --- | --- | ---: |
| BM25 | 2.50 / 15.00 / 22.50 / 41.67 | 5.00 / 20.00 / 25.00 / 45.00 | 0.1835 |
| MiniLM max | 18.21 / 27.14 / 34.82 / 48.75 | 25.00 / 35.00 / 45.00 / 55.00 | 0.3387 |
| MiniLM mean | 20.71 / 28.39 / 31.49 / 33.45 | 25.00 / 35.00 / 40.00 / 40.00 | 0.3071 |
| Hybrid weighted | 10.00 / 25.00 / 37.50 / 52.38 | 15.00 / 30.00 / 40.00 / 60.00 | 0.2702 |
| Hybrid RRF | 10.00 / 31.43 / 55.77 / 69.17 | 15.00 / 40.00 / 65.00 / 75.00 | 0.3298 |
| Hybrid with diagnostics and global PageRank | 25.00 / 35.00 / 42.50 / 62.38 | 30.00 / 40.00 / 45.00 / 70.00 | 0.3983 |
| Hybrid with diagnostics and Personalized PageRank | 20.00 / 40.00 / 42.50 / 61.67 | 25.00 / 40.00 / 45.00 / 65.00 | 0.3688 |
| Bounded graph propagation, weighted | 25.00 / 40.00 / 47.50 / 61.67 | 30.00 / 45.00 / 50.00 / 65.00 | 0.4119 |
| Bounded graph propagation, RRF | 20.00 / 36.43 / 60.77 / 69.17 | 25.00 / 45.00 / 70.00 / 75.00 | 0.4140 |

The selected configuration gained 38.27 percentage points in macro Recall@5 over BM25. The paired 95% bootstrap interval is +12.08 to +62.38 points. Selection and estimation used the same development population, so the interval is descriptive.

| Candidate stage, 10 seeds | Any gold | All gold | Per-file |
| --- | ---: | ---: | ---: |
| Seeds | 15/20 | 13/20 | 24/33 |
| Before cap | 20/20 | 18/20 | 30/33 |
| After 300-node cap | 20/20 | 18/20 | 30/33 |
| Equal-budget file ranking | 20/20 | 20/20 | 33/33 |

Expansion recovered gold outside the seeds. Equal-budget file ranking recovered three additional gold paths. The selected retrieval variant improves rank quality on this sample, while the candidate expansion needs independent evidence of a benefit. The audit checked all 180 saved development graphs. [Metrics and strata](development/summary.json) · [Issue review](development/issues.md) · [Receipts](development/receipts.jsonl.gz) · [Audit](development/audit.json) · [Frozen configuration](development/freeze.json)

## Performance and real full-stack evidence

- Development ranking p50/p95 was 73.75/94.91 ms with diagnostic output. Compact top-ten results measured 627.5/679.2 bytes and 379.0/390.2 MiniLM tokens at p50/p95. Development process peak RSS was 804,208 KiB. Cache size was 4,698,112/5,386,240 bytes at p50/p95.
- The 13-file full-stack fixture matched a clean rebuild. Cold feature synchronization took 2.278 s, an unchanged sync 7.91 ms, and a one-file update 192.23 ms. Warm retrieval measured 48.83/93.02 ms at p50/p95 across 12 samples. [Fixture measurements](incremental-performance.json)
- The real Chatbot UI evaluation covered 289 source files, three natural-language probes and eight static HTTP bridge receipts. The measured cold run was 111.09 s, and the unchanged sync was 37.14 ms. The demo used a pinned checkout and documented expected routes. The React and Express demo below adds a second application. [Full-stack evidence](fullstack-demo.json)

- A second app, Cypress Real World App, covered 170 preserved source files. The audited ego graphs contained all seven expected path occurrences across a failed payment, failed login, and missing transaction detail. The final-payment component ranked seventh, its request machine ranked 36th, and its Express route ranked 38th. The graph recorded zero explicit HTTP bridges in that checkout, where the client uses a custom HTTP client identifier and server URLs assembled with template interpolation. The path hits show cross-stack localization and leave route linkage unverified. [React and Express evidence](realworld-app-demo.json)

## Populations and remaining work

| Split | Manifest entries | Scheduled cases | Status |
| --- | ---: | ---: | --- |
| Development | 52 | 20 | Complete |
| Repository-disjoint validation | 571 | 100 | Running |
| Independent C++ and Java holdout | 43 | 43 | Queued |
| SWE-bench Lite | 297 | 297 | Queued |
| Training graph export | 15,305 | 1,000 | Queued |

The manifests recorded zero cross-split repository overlap. Three of the original 300 Lite rows share an identity, snapshot, normalized issue, or fix with a retained instance and are in the exclusion ledger. The audit confirms manifest integrity, duplicate checks, repository disjointness, input hashes and the shape of saved graphs. Independent review of final results remains open. [Manifest summary](manifest-summary.json) · [Exclusion ledger](exclusions.jsonl.gz)

The frozen validation run must finish and report at least 70% any-gold coverage. The final evaluation also needs complete baseline results, actual exclusions, and an audit of saved candidate graphs on the evaluation populations. [Reproduction](../../docs/phase02.md)
