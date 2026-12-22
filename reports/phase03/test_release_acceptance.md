# OntoGraph Phase 3 Held-Out Test Release — Final Acceptance

- **Verdict:** **`PASS_WITH_WARNINGS`**
- **Isolated test release:** `data/phase03_test_release_OntoGraph_20K_graphs_v1`
- **Raw generation dir (untouched):** `data/phase03_test_out`
- **Accounting:** `1890 / 1892` succeeded (`99.89%`), `2` failed, `0` missing, `0` duplicates, `0` train/val ID or owner overlap
- **`SHA256SUMS`:** `190 / 190` verified (`ff299b799678a0dc6debeb0a7302b5739242a66419d47568bff2ebae3f48ea4f`)
- **Train/val release untouched:** `91fd7a46e000291ae84a4d160a25bad9997fc9d47e90524f1bf88e7c985753c2`
- **Sealed unflushed reconciliation:** `True` (`test_state.json` snapshot had `13` pending → flushed into `shard_test_0090.manifest.json` with `13` succeeded, `0` leftovers)
- **All 5 frozen models compatible:** `True`

## Warnings
- 2/1892 eligible test cases failed (retained in E2E denom=1,892).
- 1890/1890 succeeded test cases have license_commit_verified=False.
- Local build paths retained in inner shard metadata.json files (private release only).
- 1 secret pattern hit(s) in upstream metadata.json text (verified redacted/expired presigned URL in nvidia__hpc-container-maker-378; keep release private).
