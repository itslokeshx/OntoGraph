# Phase 2 Pre-Phase-3 Validation Report

**Branch:** `phase02/diagnostic-retrieval-v1`  
**Sealed Predictions SHA-256:** `b335814c3f0cec5579f6525db727aa0cf003840773c902ef982b15a0c41ed5d8`  
**Evaluation Status:** `CONSOLIDATED` (10 completely disjoint OSS repo families, 68 real pre-fix code-bug commits, 10,000-resample cluster bootstrap)  
**Phase 1 `G1-G` Status:** `PENDING_INDEPENDENT_REVIEW` *(unchanged; blank queues preserved)*  
**Pretrained Arms `F` / `G`:** `NOT_RUN` *(no local model weights installed)*

## 1. Bugs Found & Fixed During Validation
Inspecting the original 4-commit pilot uncovered two genuine Phase 2 retrieval defects ([arm_e_diagnosis.md](arm_e_diagnosis.md)):
1. **Excluded test/doc leapfrogging:** When `include_tests=False`, graph-discovered test files bypassed filtering via raw corpus BM25 and jumped past production files in `baseline.py` (and `auto_broaden` in `service.py` hardcoded `include_tests=True, include_docs=True`).
   - **Fix:** `service.py` respects `request.include_tests` / `request.include_docs` in auto-broaden; `baseline.py` keeps indirectly discovered excluded test/doc files inside the **pool** (preserving recall) while placing non-anchor excluded files strictly below primary source candidates.
2. **Direct-anchor score tie in `bm25_first`:** `exact_boost = 1.0` tied `bm25_norm = 1.0`, allowing alphabetically earlier non-anchors to outrank direct anchors.
   - **Fix:** Increased `exact_boost` to `2.0` (strictly above `bm25_norm ∈ [0, 1]`).
- Both were reproduced with failing regression tests first and now pass (`tests/phase02/test_retrieval_contracts_and_invariants.py`).

## 2. Expanded 10-Repo Real Pre-Fix Validation (`expanded_eval_results.json`)
Disjoint by organization across splits:
- **`train` (6 families, 41 commits):** `pallets/click` (6), `psf/requests` (8), `expressjs/express` (5), `axios/axios` (8), `marshmallow-code/marshmallow` (6), `markedjs/marked` (8)
- **`val` (2 families, 16 commits):** `colinhacks/zod` (8), `pinojs/pino` (8)
- **`test` (2 families, 11 commits):** `honojs/hono` (8), `encode/starlette` (3)

### Overall Results (`n = 68`, 10 clusters, 10,000 resamples)
| Arm | `nDCG@10` [95% CI] | `MRR` | `Hit@1` | `Hit@5` | `Hit@10` | `pool_all_gold` | `pool_frac_gold` | Mean Pool | Mean ms | Max Bytes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **A** (`plain_bm25`) | `0.3813` [`0.2940`, `0.4768`] | `0.3254` | `0.1324` | `0.6176` | `0.7353` | `0.9412` | `0.9640` | `96.1` | `37.99` | `2,128` |
| **B** (`weighted_bm25`) | **`0.6748`** [`0.5989`, `0.7519`] | `0.6196` | `0.4265` | `0.8088` | `0.9265` | `0.9559` | `0.9816` | `50.2` | `26.64` | `2,662` |
| **C / D / H** | `0.6748` [`0.5989`, `0.7519`] | `0.6196` | `0.4265` | `0.8088` | `0.9265` | `0.9559` | `0.9816` | `50.2` | `26.6–27.2` | `2,671` |
| **E** (`default_c1` + graph) | `0.6692` [`0.5937`, `0.7475`] | `0.6186` | `0.4265` | `0.8088` | `0.9118` | **`0.9706`** | **`0.9934`** | `82.6` | `101.40` | `2,678` |

### Split Breakdown (`train` / `val` / `test`)
- **`train` (41):** Arm B `nDCG@10=0.7242`, `p_frac=0.9756` | Arm E `nDCG@10=0.7150`, `p_frac=0.9951`
- **`val` (16):** Arm B `nDCG@10=0.5101`, `p_frac=0.9844` | Arm E `nDCG@10=0.5101`, `p_frac=0.9844`
- **`test` (11):** Arm B `nDCG@10=0.7299`, `p_frac=1.0000` | Arm E `nDCG@10=0.7299`, `p_frac=1.0000`

### Per-Repo Effect & Graph Rescues
- After the fix, **9 of 10 repos matched Arm B's `nDCG@10` identically** (only `marshmallow` dipped `0.6749 -> 0.6120`, while raising `pool_frac_gold` `0.90 -> 1.00`!).
- **Genuine graph-only gold file rescues (absent from Arm B's lexical pool):**
  - `axios_04`: `rollup.config.js`
  - `marshmallow_02`: `src/marshmallow/class_registry.py`, `src/marshmallow/decorators.py`, `src/marshmallow/schema.py`

## 3. Structural Edge Audit (`edge_audit_summary.json`, Automated Only)
Across **11 real OSS snapshots** (`69,325` trusted edges):
- `CONTAINS=45,243`, `CALLS=9,990`, `TESTS=7,355`, `IMPORTS=2,648`, `ACCESSES_DATA=2,047`, `INHERITS=895`, `UI_LINK=673`, `HTTP_LINK=474`
- **110 self-loops** present in Phase 1 DB (`0.16%`) — strictly filtered out by Phase 2 `discovery.py`.
- This is an automated structural audit, **not** a human `G1-G` precision verdict.

## 4. Live Real-Repo CLI Dogfood (`real_cli_dogfood.md`)
Verified end-to-end on `expressjs/express` (`HEAD`):
- Natural-language middleware/header symptom ranked `lib/response.js` #1, `lib/application.js` #3, `lib/express.js` #4 (under `4,096 B`).
- Streaming stack-trace log redacted injected bearer secret (`sk-DOGFOODSECRETTOKEN...` verified absent from output).
- `retrieve-page` and `retrieve-broaden` executed cleanly across separate CLI subprocesses.

## 5. Readiness Verdict for Phase 3
**Phase 2 is ready for Phase 3 prototyping**, with three explicit caveats:
1. **Small neural training set:** 68 commits (41 train / 16 val / 11 test) is strong for Phase 2 validation (`CONSOLIDATED` 10-cluster CIs) and LightGBM / ablation smoke runs, **not** for claiming definitive GATv2 gains; mine deeper git histories (e.g., 200+ commits across more repos) before final Phase 3 claims.
2. **Disk headroom:** Root volume has `~5.20 GiB` free — free disk space before installing `lightgbm` / `torch` or keeping multiple cloned repos.
3. **Unreviewed graph precision & absent encoders:** `G1-G` remains `PENDING_INDEPENDENT_REVIEW`, and semantic arms `F`/`G` remain `NOT_RUN` (slots `16–21` stay `0.0` unless local encoder weights are added).
