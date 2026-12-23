# OntoGraph Scripts Index

Scripts remain flat in `scripts/` so historical reproduction commands in `reports/` and `notebooks/` stay valid.

## Phase 5 — MCP Efficiency, Replay & Profiling
- `replay_phase05a_mcp.py` — Deterministic replay harness extracting native MCP calls from a recorded OpenCode v2 session JSON and substituting freshly issued expansion handles.
- `benchmark_phase05a_mcp.py` — Aegis Cloud warm/cold/concurrency/memory profiling harness using isolated temp caches for cold indexing.

## Phase 4 — Benchmarks & Workflow Evaluation
- `benchmark_phase04a_inference.py` — CPU inference latency, RSS, and `1,951`-case parity receipts.
- `benchmark_phase04b_diagnostics.py` — `500` / `5,000` / `50,000`-line diagnostic distillation benchmarks.
- `benchmark_phase04c_intelligence.py` — General codebase intelligence latency and retrieval metrics.
- `benchmark_phase04d_packing.py` — `ontograph-pack-v1` budget compliance, byte reduction, and p95 overhead.
- `benchmark_phase04e_mcp.py` — STDIO & loopback Streamable HTTP MCP overhead benchmarks.
- `benchmark_phase04f_scalability.py` — Concurrency and `100`–`50,000`-file scalability stress suite.
- `evaluate_phase04g_workflows.py` — Representative coding-workflow and IDE lifecycle evaluation.

## Website Data Export
- `export_website_demo_data.py` — Exports real MCP responses, install manifest, and benchmark metrics to `website/src/data/`.

## Phase 3 — Graph Generation, Packaging & Held-Out Evaluation
- `phase03_resilience.py` — Shared atomic staging, network backoff, thermal, swap, and battery guards.
- `build_phase03_eligibility_manifest.py` — Build split eligibility manifests from frozen corpus.
- `prepare_phase03_graphs.py` — Per-case graph compilation and feature extraction worker.
- `run_phase03_batch.py` — Resumable, memory-aware batch graph generator.
- `phase03_ctl.py` — Train/val generation daemon control CLI (`data/phase03/full_generation/`).
- `phase03_test_ctl.py` — Isolated held-out test daemon control CLI (`data/phase03_test_out/`).
- `finalize_phase03_full.py` — Finalize train/val generation manifests.
- `accept_and_package_phase03c.py` — Verify and package train/val graph release.
- `accept_and_package_phase03_test.py` — Verify and package isolated held-out test release.
- `evaluate_phase03_test.py` — Frozen held-out test evaluator (`E2E n = 1,892`, paired bootstrap CIs).
- `run_phase03_pilot.py` · `recover_pilot_to_full.py` — Historical Phase 3B pilot & recovery helpers.

## Phase 1–2 — Historical Validation & Reproducibility
- `generate_phase01_reports.py` — Phase 1 acceptance receipt generator.
- `run_m20_benchmarks.py` · `run_real_repos.py` · `run_semantic_repair_eval.py` — Phase 1/v1.1 benchmark runners.
- `run_generalization_eval.py` · `run_v111_validation.py` — Historical checkpoint generalization checks.
- `run_phase02_eval.py` · `run_phase02_validation.py` — Phase 2 retrieval evaluation and 10-family validation.
