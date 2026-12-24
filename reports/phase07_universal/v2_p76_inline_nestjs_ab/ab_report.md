# Blind `nestjs/nest (unseen TypeScript)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T08:08:56.201209+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_nestjs_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `137b41c` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `1/6` (stopped on quota: `False`)
- **nestjs/nest (unseen TypeScript) cold index:** `16752.54 ms`, files=`2761`, nodes=`136626`, edges=`49944`, call_edges=`6594`, RSS=`298.6 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 40,734 (med 40,734, 40,734–40,734) | — | — |
| `cache_read_tokens` | 160,789 (med 160,789, 160,789–160,789) | — | — |
| `cumulative_input` | 201,523 (med 201,523, 201,523–201,523) | — | — |
| `cache_hit_ratio` | 0.798 (med 0.798, 0.798–0.798) | — | — |
| `output_tokens` | 5,023 (med 5,023, 5,023–5,023) | — | — |
| `thinking_tokens` | 805 (med 805, 805–805) | — | — |
| `total_tokens` | 45,757 (med 45,757, 45,757–45,757) | — | — |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | — | — |
| `llm_steps` | 9.00 (med 9.00, 9.00–9.00) | — | — |
| `duration_seconds` | 59.24 (med 59.24, 59.24–59.24) | — | — |
| `native_calls_total` | 19.00 (med 19.00, 19.00–19.00) | — | — |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | — | — |
| `call_1_adoption_rate` | 0.0% | — | — |
| `runs_ok` | 1/1 | 0/0 | 0/0 |

## Task: `nestjs_task1_route_specificity_conflicts`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 40,734 (med 40,734, 40,734–40,734) | — | — |
| `cache_read_tokens` | 160,789 (med 160,789, 160,789–160,789) | — | — |
| `cumulative_input` | 201,523 (med 201,523, 201,523–201,523) | — | — |
| `cache_hit_ratio` | 0.798 (med 0.798, 0.798–0.798) | — | — |
| `output_tokens` | 5,023 (med 5,023, 5,023–5,023) | — | — |
| `thinking_tokens` | 805 (med 805, 805–805) | — | — |
| `total_tokens` | 45,757 (med 45,757, 45,757–45,757) | — | — |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | — | — |
| `llm_steps` | 9.00 (med 9.00, 9.00–9.00) | — | — |
| `duration_seconds` | 59.24 (med 59.24, 59.24–59.24) | — | — |
| `native_calls_total` | 19.00 (med 19.00, 19.00–19.00) | — | — |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | — | — |
| `call_1_adoption_rate` | 0.0% | — | — |
| `runs_ok` | 1/1 | 0/0 | 0/0 |

## Honest Notes & Per-Run Breakdown


| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `nestjs_task1_route_specificity_conflicts` | `baseline` | 1 | `OK` | 40,734 | 160,789 | 201,523 | 5,023 | 805 | 1 | 59.2 | `run_command` | 19 | 0 | 1.000 |
