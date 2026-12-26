# Phase Z — Final Release Acceptance Matrix (`OntoGraph V2.1.0`)

**Overall Release Candidate Decision: `CONDITIONAL GO` (Local Linux `release/v2.1.0-gnn` Engineering `PASS` — DO NOT publish to PyPI until PR CI on Windows/macOS/Linux passes and owner confirms final legal/notice sign-off + protected `pypi` environment approval).**

| # | Acceptance Question | Status | Evidence / Notes |
| ---: | --- | --- | --- |
| 1 | Is the trained GNN physically included in the wheel? | `VERIFIED` | `dist-v210/ontograph_mcp-2.1.0-py3-none-any.whl` (`bundled_gnn_verified=true`, 9 files) |
| 2 | Is the trained GNN physically included in the sdist? | `VERIFIED` | `dist-v210/ontograph_mcp-2.1.0.tar.gz` (`bundled_gnn_verified=true`, 9 files) |
| 3 | Does installation from the sdist produce a GNN-capable wheel? | `VERIFIED` | Rebuilt wheel bit-identical (`sha256: 801dddc4...`) + isolated E2E `APPLIED` |
| 4 | Is the published model identical to the frozen research model? | `VERIFIED` | `max_abs_error = 0.0` vs frozen `artifacts/models/compact_typed_s42_full_v1/` (`phase_t_numerical_parity.json`) |
| 5 | Are the weights approved for redistribution? | `UNVERIFIED` | Owner authorized `2.1.0` Path B with `NOTICE`/`LICENSE_MODEL`; `license_commit_verified=False` noted factually pending formal human/legal PR sign-off (`phase_p_model_distribution_decision.md`) |
| 6 | Does the public package require a third command for weights? | `VERIFIED` | No — `uv tool install` + `ontograph setup` activates `compact_gnn` automatically |
| 7 | Does GNN inference work offline? | `VERIFIED` | `UV_OFFLINE=1` + dead proxies passed `doctor --gnn` (`phase_w_installation_size.json`) |
| 8 | Does inference require PyTorch? | `VERIFIED` | `torch_loaded = false` across all tests, `n=1,892` eval, and isolated E2E |
| 9 | Does a fresh install activate GNN automatically on eligible requests? | `VERIFIED` | Live STDIO `locate_bug` ran `"actual": "compact_gnn"` with zero `ONTOGRAPH_MODELS_DIR` |
| 10 | Is actual learned inference executed? | `VERIFIED` | `gnn_invocation_count=2`, `delta_from_c1_max_abs=1.455305` (`phase_t`, `phase_u`) |
| 11 | Do learned scores influence final file ranking? | `VERIFIED` | Order flipped `[0,1,2]` → `[1,0,2]` → `[0,2,1]` on perturbation (`phase_t_numerical_parity.json`) |
| 12 | Does the evidence compiler receive learned rankings? | `VERIFIED` | Isolated E2E `locate_bug` returned `880 B` Markdown for `billing.py` ranked by `compact_gnn` |
| 13 | Are exact lookups still optimized? | `VERIFIED` | Adaptive router skips GNN on exact symbol lookups (`phase_j_acceptance.md`); note direct `InferenceEngine.locate_input` ran GNN without MCP router (`phase_u_failure_analysis.md`) |
| 14 | Are missing model errors visible? | `VERIFIED` | `ontograph doctor --gnn` exits `1`, `state=FAILED` (`test_doctor_gnn_fails_on_missing_or_tampered_model`) |
| 15 | Does a missing model fail the release gate? | `VERIFIED` | `check_archive_hygiene()` raises `SystemExit` (`test_archive_hygiene_negative_release_gates`) |
| 16 | What is the total GNN wheel size? | `VERIFIED` | `1,234,885 B` (`1.235 MB` / `1.178 MiB`, under `1.5 MiB` target) |
| 17 | What is the complete clean installation download size? | `VERIFIED` | Wheel `1.235 MB`; complete isolated uncached env `215.885 MB` (`phase_w_installation_size.json`) |
| 18 | What is the total installed disk footprint? | `VERIFIED` | `3.52 MiB` package (`542.60 KiB` GNN dir); `205.88 MiB` complete tool env |
| 19 | What is the incremental memory overhead? | `VERIFIED` | `+23.42 MiB` (`41.40 MiB` idle → `64.82 MiB` loaded; `65.29 MiB` peak) |
| 20 | What is the measured GNN inference latency? | `VERIFIED` | Warm selftest `p50=0.84 ms` / `p95=0.96 ms`; `1,890` real graphs `p50=8.34 ms` / `p95=61.63 ms` |
| 21 | What is actual end-to-end retrieval latency? | `VERIFIED` | Local vague bug `7.45 ms` warm; isolated cold STDIO `locate_bug` `376.99–416.33 ms` |
| 22 | How does packaged GNN compare with `light_c1`? | `VERIFIED` | `n=1,892`: `0.6116` vs `0.5490` `nDCG@10` (`+0.0626`), `0.4963` vs `0.4218` `Hit@1` (`+0.0745`) |
| 23 | How does packaged GNN compare with original local GNN? | `VERIFIED` | Bit-exact `max_abs_error=0.0` (exact 4-decimal match to Phase 3 PyTorch receipt) |
| 24 | How does it compare with native coding agents? | `UNVERIFIED` | Historical Phase J clean cohort (`-27.65%` TPST) lacked per-run `actual_ranker`; fresh `U0` vs `U3` live-LLM run not authorized |
| 25 | How many provider-reported tokens are saved? | `UNVERIFIED` | Same attribution caveat as #24 (historical `phase_j_live_runs.jsonl` omits `actual_ranker`) |
| 26 | How many fresh input tokens are saved? | `UNVERIFIED` | Same attribution caveat as #24 |
| 27 | Are task completion rates preserved or improved? | `UNVERIFIED` | Isolated smoke E2E passed; fresh 30-task live-LLM matrix not run |
| 28 | Which tasks regress? | `VERIFIED` | Direct cold `InferenceEngine.locate_input` adds ~`200 ms` lazy SciPy `erf` import on call 1 (`phase_u_failure_analysis.md`) |
| 29 | What remains unverified? | `VERIFIED` | Native Windows/macOS CI runs for `2.1.0`, fresh 30-task live-LLM `U2` vs `U3` token benchmark, external tester round, formal counsel sign-off |
| 30 | Can public install reproduce locally validated GNN? | `VERIFIED` | Isolated wheel, sdist, and rebuilt-from-sdist installs reproduced exact GNN scores (`6e-08` JSON float diff) |
| 31 | Are all essential historical capabilities preserved? | `VERIFIED` | `483` unit/integration/security tests verified after fixing 2 obsolete assertions (`2.0.0` pin & LightGBM checkout lookup) |
| 32 | Are public benchmark claims supported by evidence? | `VERIFIED` | Frozen `n=1,892` reproduced directly on bundled NumPy; historical Phase J/K explicitly scoped without claiming GNN-only attribution |
| 33 | Any undocumented dependencies, downloads, or manual setup? | `VERIFIED` | Zero new dependencies, zero model downloads, zero manual steps |
| 34 | Do all supported install methods resolve the same model? | `VERIFIED` | Wheel, sdist, rebuilt wheel, and git-tree install resolve identical `compact_typed_s42_full_v1` (`sha256: b9be7bbd...`) |
| 35 | Is upgrading from `2.0.0` safe and compatible? | `VERIFIED` | Live PyPI `2.0.0` upgraded in-place to `2.1.0` wheel; immediately passed `doctor --gnn` (`APPLIED`, `bundled_package`) |
