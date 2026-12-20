# Arm E Real-Pilot `nDCG@10` Dip — Root-Cause Diagnosis

On the initial 4-commit real OSS pilot (`pallets/click`, `expressjs/express`), Arm E (`default_c1` with graph discovery) improved multi-file pool recall over Arm B (`weighted_bm25`):
- `pool_all_gold`: `0.25 -> 0.50`
- `pool_frac_gold`: `0.60 -> 0.825`

Yet Arm E dipped in `nDCG@10` (`0.2979 -> 0.2372`). Inspecting all 4 cases in `per_issue_table.json` and `predictions_sealed.json` revealed the exact mechanism:

| Issue | Arm B Top 5 (`include_tests=False`) | Arm E Top 5 (`include_tests=False`) | Cause |
|---|---|---|---|
| `click_pilot_00` | `shell_completion.py`, `pyproject.toml`, `core.py`, `decorators.py`, `_termui_impl.py` | **`tests/test_stream_lifecycle.py`**, `shell_completion.py`, **`tests/test_termui.py`**, `pyproject.toml`, `core.py` | 2 test files discovered via graph leapfrogged source files |
| `click_pilot_01` | `_compat.py`, `decorators.py`, `termui.py`, `shell_completion.py`, `types.py` | **`tests/test_arguments.py`**, `_compat.py`, **`tests/test_basic.py`**, **`tests/test_stream_lifecycle.py`**, `decorators.py` | 6 test files in top 10 pushed gold production files out of top 10 (`nDCG@10: 0.2044 -> 0.0000`) |
| `express_pilot_00` | `lib/request.js`, `package.json`, `examples/mvc/index.js`, `lib/application.js`, `lib/utils.js` | Identical | No test files jumped ahead |
| `express_pilot_01` | `package.json`, `.gitignore`, `examples/auth/index.js`, `lib/application.js`, `examples/session/redis.js` | Same + **`test/app.route.js`** at #4 | 1 test file discovered via graph leapfrogged `lib/application.js` |

## Two Confirmed Phase 2 Retrieval Bugs
1. **Secondary test/doc leapfrogging:** Channel B (`run_fts_bm25`) enforced `include_tests=False` / `include_docs=False`, while Channel C (`discover_graph_candidates`) added test/doc neighbors whose raw corpus BM25 scores (`lookup_corpus_bm25_for_files`) let them jump straight past primary source files in `rank_candidates()`, and Channel D (`auto_broaden` in `service.py:726-727`) hardcoded `include_tests=True, include_docs=True`.
2. **Direct-anchor score tie in `bm25_first`:** `exact_boost = 1.0` in `baseline.py` tied `bm25_norm = 1.0`, allowing a non-anchor alphabetically earlier than a direct anchor to beat it in `bm25_first` mode (`exact_boost = 2.0` fixes the separation strictly above `bm25_norm ∈ [0, 1]`).

## Minimal Generalized Fix
- Respect `include_tests` / `include_docs` inside `service.py` auto-broaden (`run_fts_bm25`).
- In `baseline.py` `rank_candidates()`, keep graph-discovered test/doc files inside the **pool** (preserving multi-file recall and explicit paging/anchor protection), while placing non-anchor excluded test/doc files strictly below primary source candidates in ranking order (`secondary_penalty_band`).
- Set `exact_boost = 2.0` in `bm25_first` mode so verified direct anchors strictly lead non-anchor lexical hits without relying on path sort order.
