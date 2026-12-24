# Blind `PostHog/posthog` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T04:51:31.878856+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/posthog_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `93fee28` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph MCP schema overhead (deterministic):** `5,022 B`
- **Runs completed:** `2/2` (stopped on quota: `False`)
- **PostHog cold index:** `912627.22 ms`, files=`73771`, nodes=`2908989`, edges=`1948860`, call_edges=`586508`, RSS=`3126.45 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` |
|---|---:|---:|
| `input_tokens` | 59,890 (med 59,890, 59,890–59,890) | 60,992 (med 60,992, 60,992–60,992) [`+1.8%`] |
| `cache_read_tokens` | 144,426 (med 144,426, 144,426–144,426) | 197,806 (med 197,806, 197,806–197,806) [`+37.0%`] |
| `cumulative_input` | 204,316 (med 204,316, 204,316–204,316) | 258,798 (med 258,798, 258,798–258,798) [`+26.7%`] |
| `cache_hit_ratio` | 0.707 (med 0.707, 0.707–0.707) | 0.764 (med 0.764, 0.764–0.764) [`+8.1%`] |
| `output_tokens` | 7,398 (med 7,398, 7,398–7,398) | 7,184 (med 7,184, 7,184–7,184) [`-2.9%`] |
| `thinking_tokens` | 4,359 (med 4,359, 4,359–4,359) | 3,608 (med 3,608, 3,608–3,608) [`-17.2%`] |
| `total_tokens` | 67,288 (med 67,288, 67,288–67,288) | 68,176 (med 68,176, 68,176–68,176) [`+1.3%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 5.00 (med 5.00, 5.00–5.00) | 6.00 (med 6.00, 6.00–6.00) [`+20.0%`] |
| `duration_seconds` | 45.22 (med 45.22, 45.22–45.22) | 52.25 (med 52.25, 52.25–52.25) [`+15.5%`] |
| `native_calls_total` | 7.00 (med 7.00, 7.00–7.00) | 4.00 (med 4.00, 4.00–4.00) [`-42.9%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 7.00 (med 7.00, 7.00–7.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 11,913 (med 11,913, 11,913–11,913) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 |

## Task: `task1_python_backend`

| Metric | `baseline` | `guided` |
|---|---:|---:|
| `input_tokens` | 59,890 (med 59,890, 59,890–59,890) | 60,992 (med 60,992, 60,992–60,992) [`+1.8%`] |
| `cache_read_tokens` | 144,426 (med 144,426, 144,426–144,426) | 197,806 (med 197,806, 197,806–197,806) [`+37.0%`] |
| `cumulative_input` | 204,316 (med 204,316, 204,316–204,316) | 258,798 (med 258,798, 258,798–258,798) [`+26.7%`] |
| `cache_hit_ratio` | 0.707 (med 0.707, 0.707–0.707) | 0.764 (med 0.764, 0.764–0.764) [`+8.1%`] |
| `output_tokens` | 7,398 (med 7,398, 7,398–7,398) | 7,184 (med 7,184, 7,184–7,184) [`-2.9%`] |
| `thinking_tokens` | 4,359 (med 4,359, 4,359–4,359) | 3,608 (med 3,608, 3,608–3,608) [`-17.2%`] |
| `total_tokens` | 67,288 (med 67,288, 67,288–67,288) | 68,176 (med 68,176, 68,176–68,176) [`+1.3%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 5.00 (med 5.00, 5.00–5.00) | 6.00 (med 6.00, 6.00–6.00) [`+20.0%`] |
| `duration_seconds` | 45.22 (med 45.22, 45.22–45.22) | 52.25 (med 52.25, 52.25–52.25) [`+15.5%`] |
| `native_calls_total` | 7.00 (med 7.00, 7.00–7.00) | 4.00 (med 4.00, 4.00–4.00) [`-42.9%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 7.00 (med 7.00, 7.00–7.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 11,913 (med 11,913, 11,913–11,913) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 |

## Honest Notes & Per-Run Breakdown

- **`task1_python_backend` / `guided` regression on `cumulative_input`:** `+26.7%` vs baseline.
- **`task1_python_backend` / `guided` slower on `duration_seconds`:** `+15.5%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `task1_python_backend` | `baseline` | 1 | `OK` | 59,890 | 144,426 | 204,316 | 7,398 | 4,359 | 1 | 45.2 | `run_command` | 7 | 0 | 1.000 |
| `task1_python_backend` | `guided` | 1 | `OK` | 60,992 | 197,806 | 258,798 | 7,184 | 3,608 | 1 | 52.2 | `locate_bug` | 4 | 4 | 1.000 |
