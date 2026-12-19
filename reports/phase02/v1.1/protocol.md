# OntoGraph Phase 2 v1.1 — Locked Evaluation & Benchmark Protocol

## 1. Phase Boundary & Phase 1 Exception
- **Branch:** `phase02/diagnostic-retrieval-v1` (branched from `af2b1e0`).
- **G1-G Status:** `PENDING_INDEPENDENT_REVIEW`. Engineering continues under an explicit owner development exception; this is **not** a passed precision gate.
- **No Phase 3+ work:** Zero LightGBM fitting, zero GNN training, zero learned fusion, zero paid LLM calls, zero MCP server, zero autonomous editing, zero Phase 1 resolver edits.

## 2. Frozen Evaluation Policy (Declared Before Scoring)
- **Cohort:** Because offline GitHub API rate-limiting and local disk (`5.3G` free) bound live multi-repo collection, we build two clearly labeled cohorts:
  1. **Real-World Controlled Pilot (`real_pilot`, 12–16 real bug-fix/feature commits mined strictly from local/public OSS repos OR verified commit history)** — actually, we will clone 4–6 small permissive OSS repos at history depth sufficient to extract real pre-fix checkouts and their real commit/issue descriptions (splitting by repo family before tuning), **explicitly labeled `pilot`**, never inflated to a 100-issue confirmation claim!
  2. **Deterministic Synthetic Controlled Suite (`synth_acceptance`, 1,200+ file full-stack & diagnostic repos)** — covers exact path outside top 400, 700 direct anchors, duplicate basenames, disconnected files, high-degree hubs, silent UI with valid HTTP bridge vs missing bridge vs wrapped client vs unresolved class controller vs false self-recursion, wrong-workspace checkout control, unknown language, partial AST, and no-answer controls.
- **Primary quality metric:** `nDCG@10` (binary gain, `log2(rank + 1)` discount, ideal list over all eligible pre-fix changed files; missed targets remain in denominator).
- **Regression tolerance:** No observed `Hit@1` or `Hit@5` loss on exact-evidence cases and no overall `Hit@5` loss against Arm B (`exact + BM25`).
- **Improvement rule:** Require paired repository-family cluster bootstrap (10,000 resamples, seeded) 95% CI on primary delta (`nDCG@10`) excluding 0 in the favorable direction; if fewer than 5 independent clusters exist, explicitly mark statistical verdict `INCONCLUSIVE`.
- **Label isolation:** Predictors run in clean snapshots containing only pre-fix source trees (no patches, commit messages, gold labels, or future tests). Predictions are sealed with SHA-256 digests before joining with labels.
- **Arms:** `A` (plain BM25 equal weights), `B` (exact + weighted BM25, no graph/vectors), `C` (B + graph discovery), `D` (B + bounded recovery, no graph), `E` (C + bounded recovery = C1 candidate), `F` (Tier 1 optional static — `NOT_RUN` unless local model available), `G` (Tier 2 optional lazy — `NOT_RUN` unless local model available), `H` (flat-only expanded to exact unique-file budget matching C/E).

## 3. Performance & Resource Protocol
- **Interactive deadline:** `1,500 ms` monotonic (`200 ms` diagnostics, `100 ms` exact/FTS, `500 ms` optional semantics, `200 ms` graph/features, `150 ms` ranking/packing, `350 ms` reserve — unused time shared).
- **Batch cost guard:** `30 s` rolling warm benchmark case mean.
- **Response budget:** Compact default (`5` files, `2` short reasons each, `4 KiB` UTF-8 JSON target).
- **Log target:** `50K`-line reference log within `1,500 ms`, `256 KiB` chunks, `64 MiB / 500K` lines hard limit, `64 KiB` line buffer, `1,024` templates, `64` detailed records, zero synthetic secret leaks.
- **Scales:** Synthetic `100, 500, 1K, 5K, 10K` (and `50K` cold/query if disk permits within `5.3G` free — honestly labeled if capped/skipped with reason!). At least `100` warm queries per principal scale.
- **Disk safety:** Keep all disposable caches/clones outside `/home/loki/code/OntoGraph` under `/tmp/ontograph_p2_*` and delete immediately after collecting JSON receipts.
