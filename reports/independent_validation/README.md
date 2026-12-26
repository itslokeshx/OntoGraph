# OntoGraph | Phase 9 evaluation report
Historical evaluation of cd61c4a. See REPRODUCE.md for the paired Django experiment. Subsequent changes in f029286 include Windows installation, progress reporting and Git restore and untracked deletion handling. The original observations below predate those updates.

**Decision.** Keep the prototype and prioritize index correctness. On 30 Django code-location questions, the GNN improved mean reciprocal rank by 0.025 but tied the lightweight ranker at each measured cutoff. The strongest engineering result was the Windows packed-cache speedup on a 6,806-file subset. Full GitLab indexing remains unverified.

## Phase 8 · Django 5.2 on Linux

I ran OntoGraph 1.0.0 at cd61c4af6077f2c5291b79530c8d47a017c9ac65 on Django archive 9e7cc2b628fe8fd3895986af9b7fc9525034c1b0. The fresh packed index reported 53.27 seconds internally, 5,402 fully indexed files, 54 partial, 1,415 excluded entries, zero failed files, 41,555 symbols and 93,377 distinct canonical edges. Stage times overlap. An initial probe ran before the index was ready and failed a readiness assertion. I excluded that probe and ran all 30 questions from the beginning after indexing finished.

| Mode | Hit@1 | Hit@5 | Hit@10 | MRR@10 | Warm ranking median |
|---|---:|---:|---:|---:|---:|
| light_c1 | 16/30 | 26/30 | 28/30 | 0.6831 | 0.14 ms |
| compact_gnn | 16/30 | 26/30 | 28/30 | 0.7081 | 18.21 ms |
| Same GNN with projected edges removed | 16/30 | 27/30 | 27/30 | 0.6661 | 7.12 ms |

I wrote 30 behavioral questions, locked one source file and a symbol for each before ranking, then checked the definitions using Python's syntax tree. The retrieval query used only the question. All 30 target files reached the candidate pool. All questions had projected edges. Four reported graph_scan_capped (1, 8, 20, 21). All returned OK. The same candidate arrays, node features and snapshot were used for every mode per question. I removed the four edge arrays in memory for the third mode. This isolates the effect of those edges during ranking. Earlier candidate selection and features may still carry graph information.

Hit@k counts questions where the chosen file appears in the first k results. With one target, mean Recall@10 equals Hit@10. MRR@10 averages 1/rank, with zero beyond rank 10. Warm timing uses three rotating rank calls per mode per question after a normal graph query, then the median of per-question medians. It excludes retrieval, startup, model loading and agent time. Full GNN top tens were checked against normal engine output.

- Compared with light, the GNN improved six ranks, worsened three and tied 21. Filename cleaning rose from 11 to 10. Form data handling dropped from 10 to 12. Both missed language activation at rank 60 or worse.
- Compared with the edge-removed GNN, full GNN improved eight ranks, worsened three and tied 19. Filename cleaning rose from 112 to 10. JSON response handling fell from 1 to 2.
- These are author-selected source-location questions on one codebase. They do not measure real bug repair. Alternate valid source files may receive no credit. Training overlap has not been ruled out. No independent second reviewer or significance claim. The reported timings cannot predict Windows performance.

## Phases 1–7 · Evidence supplied by the tester

Windows numbers below come from the pasted experiment summaries. The original Windows telemetry and grading files were unavailable for independent verification. Linux synthetic checks are separate from the Windows experiments.

| Phase | Evidence and limits |
|---|---|
| 1–2 | Native Windows 11 installation via uv worked with Python 3.13. Official shell installer rejected Windows. NumPy inference and OpenCode's three MCP tools worked. Linux synthetic 10,000-file test indexed in 4.9 s, ranked the named failure first and missed the vague report. |
| 3A–D | GitLab a07d432b5fd4b3e584072fcf9790a687dfe831ce had 124,847 tracked files. Default stopped at 43m34s under system paging pressure. Packed stopped at the imposed 30m10s cutoff. No completed full-scale baseline, no causal memory attribution and no full-scale speedup estimate. |
| 3C | Matched cold pilot medians for 651, 4,509 and 6,806 files improved from 4.86, 56.89 and 86.56 s to 2.84, 13.75 and 18.99 s. Largest speedup 4.56×. Nine graph comparisons and 45 retrieval pairs matched. No consistent warm or memory gain. |
| 4–4B | OpenCode Astra, five paired questions. Both scored 49.5/50. Aggregate input fell 17.04%, cache reads fell 36.59%, time fell 5.25%. Excluding Q3, input rose 12.8%. Four tool failures were native path errors. This separate pilot leaves the original 20 full-repository questions open. |
| 5–5B | GitLab subset, five questions. Hit@10 improved from 4/5 to 5/5, MRR@10 fell from 0.4667 to 0.4622. Three questions had no projected edges. Single-run latency and graph contribution inconclusive. |
| 6A–B | Live Antigravity plugin worked. One retained pair per model, same question. Different workspace roots, no reported out-of-scope accesses in retained runs. Excluded a run that accessed the full repository. Exploratory only. |
| 7 | Twenty scenarios, 27 assessed steps per mode. Each mode passed 19/27 scenario-specific checks. Only 10/54 strict comparisons passed across modes because earlier discrepancies carried forward. Avoid counting those as 44 independent bugs. |

| Antigravity Q6 | Uncached input | Cache reads | Output | Time | Calls | Score |
|---|---:|---:|---:|---:|---:|---:|
| Gemini baseline → assisted | 63,172 → 53,331 | 281,675 → 307,576 | 7,818 → 8,243 | 77 → 81 s | 24 → 31 | 10 → 10 |
| Claude baseline → assisted | 56,571 → 44,938 | 213,849 → 282,249 | 2,825 → 3,365 | 38 → 36 s | 5 → 8 | 9.5 → 9.5 |

Uncached input fell for both models, while cache reads, outputs and total calls rose. No provider billing savings can be inferred. Do not pool providers.

## Defect register and acceptance checks

| Priority | Finding | Acceptance check |
|---|---|---|
| 1 | D1. Importers retain stale resolution after a dependency is deleted, renamed or moved. Hash verification failed to repair it. A forced rebuild recovered the tested state. | Invalidate affected importers and compare unresolved references and edges with a fresh index in both storage modes after each mutation. |
| 1 | D2. Restoring tracked files leaves stale symbols. D3. Deleted untracked files can remain searchable. | Reconcile previous dirty paths and untracked inventory. Require equality after normal sync, restart and branch changes. Hash verification helped D2 and 7/8 D3 trials. One D3 recovery lacked diagnostic output. |
| 1 | Fresh assisted conversations received zero initial snippets and repeat-delivery notices. A process restart restored snippets in a separate test. | Test two conversations sharing a server. Suppress duplicates only when prior delivery to the same conversation is provable. Phase 7 did not independently simulate separate conversations over one connection. |
| 2 | Windows large-project startup lacks progress. Packed run first showed a pack at 25m05s. | Profile elapsed stages, add progress and cancellation, then test a clean complete run with resource monitoring. Avoid assigning all early delay to hashing. |
| 2 | Limited Ruby and Vue structure, missing symbol results and misplaced excerpts. | Report language capabilities and separate candidate misses, ranking misses and omitted excerpts. Track per-language relevance. |
| 3 | Installer portability, misleading torch hints, suspect reused-file and failure counters. | Add Windows setup guidance and validate diagnostics and counters against a known fixture. |

## Recommended next release gate

Fix D1–D3 first. Re-run each scenario independently from a clean fixture and then in sequence. Validate delivery isolation before repeating assisted sessions with identical workspace roots. Keep the existing reports and frozen tasks for regression checks. Use newly reviewed questions on a separate Python or TypeScript project for stronger generalization evidence. Kibana and full GitLab completion remain deferred. The Phase 9 report documents the current baseline and does not certify release readiness.
