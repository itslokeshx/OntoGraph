# OntoGraph Phase 3B Step 2 — Deterministic Graph Generation & Single-Case Validation

- **Generated (UTC):** `2026-12-21T10:51:00Z`
- **Baseline:** `ee26d602e40b800251241e2b7f88c307339d2adc`
- **Frozen Dataset:** [Corpus/OntoGraph-20K-v1.1/](file:///home/loki/Code/OntoGraph/Corpus/OntoGraph-20K-v1.1/) (`SHA256SUMS`: `13/13 OK`, unmodified)
- **Generated Artifacts (gitignored):** `data/phase03/graphs/busyorg__busy-989/`
- **Final Status:** **`PASS`** *(110 tests passed, Ruff clean, mypy clean, zero leakage, bit-identical determinism)*

> [!IMPORTANT]
> Only **one** training-ready graph (`busyorg__busy-989`) was generated. The remaining 99 pilot cases and full 17,278 corpus have **not** been processed, and no model has been trained.

---

## 1. Derived Eligibility Manifest (Addressing Preflight Warnings)

Built via [build_phase03_eligibility_manifest.py](file:///home/loki/Code/OntoGraph/scripts/build_phase03_eligibility_manifest.py) into gitignored `data/phase03/eligibility/` without touching `Corpus/OntoGraph-20K-v1.1/` (`source_sha256sums_file_sha256: fe460c675aa9f293970c1989811022f687e6f17244f07857b46d1c1eed781b17`).

| Split | Source | Eligible | Excluded / Quarantined | Migrated to Train |
| --- | ---: | ---: | ---: | ---: |
| `train` | `13,278` | `13,277` | `1` (`nativescript__nativescript-11582`) | — |
| `validation` | `2,000` | `1,955` | `45` (symmetric historical/fork-parent owner overlap) | `0` |
| `test` | `2,000` | `1,892` | `108` (symmetric historical/fork-parent owner overlap) | `0` |
| **Total** | **`17,278`** | **`17,124`** | **`154`** | **`0`** |

- **`pilot_100`:** `99` eligible, `1` quarantined (`imperialcollegelondon__drunc_ui-207`).
- **Post-quarantine owner overlaps (across canonical, `original_repo`, and PR `source_url` owners):** `val/train=0`, `test/train=0`, `val/test=0`.
- **Retained explicit limitations (NOT excluded, NOT claimed independently verified):** `license_unverified_at_commit=14,605`, `missing_issue_url=14,015`, `missing_source_url=9,713`, `renamed_or_fork_source_url_mismatch=256`, `bugsjs_isolated_train_only=27`, `overflow_from_preserved_v10_test=4`, `overflow_from_preserved_v10_val=2`.

---

## 2. Minimal Correctness Repairs & Failing-First Regression Tests

Regression suite: [test_phase03_step2_projection_repairs.py](file:///home/loki/Code/OntoGraph/tests/regression/test_phase03_step2_projection_repairs.py) (`4 failed in 1.24s` before fix, including reproducing silent dropping of `src/zz_direct_anchor.py` past 448 hits; `4 passed in 1.29s` after fix).

1. **[contracts.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/contracts.py):** Added defaulted `GraphProjection` fields `node_file_ids`, `truncated_protected_nodes`, and `include_reverse_edges` (and exposed them in `to_dict()`).
2. **[discovery.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/discovery.py):**
   - Rank-preserving deterministic deduplication with protected anchors admitted before non-protected candidates (may consume `context_reserve` up to `max_nodes` before truncation).
   - Actually sorts `selected_nodes` by `(file_mask desc, node_id asc)` and aligns `selected_file_ids` and `node_file_ids` strictly with it.
   - Ranks edges by `(endpoint_band, relation_relevance, -confidence, dst, rel, src)` **before** applying `max_edges`; when `include_reverse_edges=True`, keeps canonical forward+reverse pairs together within `max_edges` (`pair_cap = max_edges // 2`), then emits final edges sorted by `(dst, rel, src)`.
3. **[service.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/service.py):** Eliminated unordered `list(p0_seen)`; ranks pool first, builds projection order deterministically from `ranked` with `DIRECT_ANCHOR` file IDs first, passes `protected_file_ids` and `include_reverse_edges`, and refreshes `CandidateRecord.in_projected_graph`.
4. **[features.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/features.py):** Persists `selected_file_ids` and `node_file_ids` in `.npz` (`allow_pickle=False`) and `selected_file_ids`, `node_keys`, `truncated_nodes`, `truncated_protected_nodes`, `truncated_edges`, `isolated_count`, `context_reserved`, and `include_reverse_edges` in `.manifest.json`. `FEATURE_SCHEMA_DIGEST` unchanged.

---

## 3. First Real Case — `busyorg__busy-989`

Generated with [prepare_phase03_graphs.py](file:///home/loki/Code/OntoGraph/scripts/prepare_phase03_graphs.py) (`cochange_enabled=False`, `enable_semantic=False`, zero LLM/embeddings/PyTorch, zero third-party script execution, hooks disabled).

| Field | Value |
| --- | --- |
| Instance / Split | `busyorg__busy-989` (`train`, `in_pilot_100=true`) |
| Repo / Commit | `busyorg/busy` (`https://github.com/busyorg/busy.git`) @ `6d7df602564814710319a1125b2cbef627c1c5e3` (`HEAD` verified equal) |
| Stack / Role | `application` — `JavaScript/JSX`, Frontend: `React, Redux`, Backend: `Express, Node.js` |
| Provenance / Tier | `swe-rebench-v2` / `swe_rebench_v2_exec_orig_issue` / `raw_v2_issue` |
| License / Limitations | `MIT` (`license_commit_verified=false`; limitations: `license_unverified_at_commit`, `missing_issue_url`, `missing_source_url`) |
| Issue description | `Long topics break TopicSelector sort selector` — Expected: long topics shouldn't break sort selector on smaller screens (<~400px); Actual: sort selector renders improperly. |
| Repo size & structural graph | `373` discovered, `362` indexed (`0` partial, `0` failed, `11` excluded); `1,062` symbols, `15` routes, `10,252` data entities, `1,393` unresolved, `12,789` canonical edges (`25,578` directional). |
| Retrieval output | Request sent: `["query_text"]` only. Regime: `strong_error_or_lexical`, status: `OK`, `degraded_reasons: ["graph_scan_capped"]`. Pool: `144` (`96` lexical + `48` graph-added, `0` exact anchors). |
| Selected graph & features | **`347` nodes** (`144` file + `203` context), **`868` directed edges** (`434` forward + `434` reverse), `16` isolated, `0` truncated nodes/protected/edges. Features: **`(144, 40)` `float32`** (finite, semantic `16..21 == 0`, co-change `39 == 0`). |
| Relation histogram | `IMPORTS/REV_IMPORTS`: `209/209`, `ACCESSES_DATA/REV_ACCESSES_DATA`: `159/159`, `CONTAINS/REV_CONTAINS`: `44/44`, `UI_LINK/REV_UI_LINK`: `22/22`. |
| Gold files (post-hoc only) | `src/components/TopicSelector.js` (rank **`#3`**, pool=`true`, graph=`true`), `src/components/TopicSelector.less` (rank **`#5`**, pool=`true`, graph=`true`). **Candidate recall: `100%` (`2/2`), Graph recall: `100%` (`2/2`).** |
| Determinism & validation | `run1 == run2 == 4314b3d78fe67ce9085743aea45822e9031092abe145d8837066fa14f016ca6f` (`identical=true`), `valid=true`, `errors=[]`, `pickle_free_load_ok=true`, resume verified (`resumed_skip=true`). |

### Timings, Disk & Memory

| Metric | Measured Value |
| --- | ---: |
| Git fetch (`depth1_blobless`) | `1,526.9 ms` |
| Checkout & `HEAD` verify | `2,416.7 ms` |
| Phase 1 indexing (`cochange_enabled=False`) | `1,930.1 ms` |
| Phase 2 retrieval + projection + 40-feat extraction | `152.4 ms` |
| Determinism repeat retrieval | `137.9 ms` |
| Serialization / Validation | `3.7 ms` / `5.2 ms` |
| Repo checkout disk | `5.23 MB` (`5,228,109` B) |
| OntoGraph cache disk | `21.0 MB` apparent / `22.1 MB` allocated |
| Serialized case bundle | `72.5 KB` (`features.npz` `45K`, `features.manifest.json` `23K`, `metadata.json` `6.7K`, `alignment_and_labels.npz` `3.5K`) |
| Process peak RAM (`VmHWM`) | `2.15 GB` (`2,150,195,200` B) — **measured root cause:** `_load_case_row()` called `pq.read_table("train.parquet")` (`1.50 GB`) + `.to_pylist()` (`2.12 GB`) loading all 52 columns of 13,278 rows to extract 1 row. Must switch to filtered/row-group loading before running the 100-case pilot batch. |

---

## 4. Verification Suite

- `uv run --locked --extra dev pytest -q`: **`110 passed in 18.19s`** (`0` failed, `0` skipped)
- `uv run --locked --extra dev ruff check src tests eval benchmarks scripts/build_phase03_eligibility_manifest.py scripts/prepare_phase03_graphs.py`: **`All checks passed!`**
- `uv run --locked --extra dev mypy src/ontograph`: **`Success: no issues found in 57 source files`**
- Frozen dataset `sha256sum -c SHA256SUMS`: **`13/13 OK`**

---

## 5. Stop Point — Waiting for Owner Approval

Step 2 is **`PASS`**. Before launching the 99 eligible pilot cases, please confirm:
1. Approve optimizing `_load_case_row()` in [prepare_phase03_graphs.py](file:///home/loki/Code/OntoGraph/scripts/prepare_phase03_graphs.py) to load single rows/batches (cutting `VmHWM` from `2.15 GB` down drastically) and adding a `--pilot-eligible` batch mode.
2. Confirm whether to proceed to the **99 eligible pilot cases** next (note: `1` pilot case `imperialcollegelondon__drunc_ui-207` is quarantined in the eligibility manifest).
