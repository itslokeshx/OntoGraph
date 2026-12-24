# Blind `nestjs/nest (unseen TypeScript)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T06:25:12.194797+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_nestjs_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `4a4f972` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `balanced` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `3/3` (stopped on quota: `False`)
- **nestjs/nest (unseen TypeScript) cold index:** `16752.54 ms`, files=`2761`, nodes=`136626`, edges=`49944`, call_edges=`6594`, RSS=`298.6 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 36,079 (med 36,079, 36,079–36,079) | 41,801 (med 41,801, 41,801–41,801) [`+15.9%`] | 37,559 (med 37,559, 37,559–37,559) [`+4.1%`] |
| `cache_read_tokens` | 105,441 (med 105,441, 105,441–105,441) | 154,983 (med 154,983, 154,983–154,983) [`+47.0%`] | 113,210 (med 113,210, 113,210–113,210) [`+7.4%`] |
| `cumulative_input` | 141,520 (med 141,520, 141,520–141,520) | 196,784 (med 196,784, 196,784–196,784) [`+39.0%`] | 150,769 (med 150,769, 150,769–150,769) [`+6.5%`] |
| `cache_hit_ratio` | 0.745 (med 0.745, 0.745–0.745) | 0.788 (med 0.788, 0.788–0.788) [`+5.8%`] | 0.751 (med 0.751, 0.751–0.751) [`+0.8%`] |
| `output_tokens` | 5,521 (med 5,521, 5,521–5,521) | 7,278 (med 7,278, 7,278–7,278) [`+31.8%`] | 4,730 (med 4,730, 4,730–4,730) [`-14.3%`] |
| `thinking_tokens` | 755 (med 755, 755–755) | 3,378 (med 3,378, 3,378–3,378) [`+347.4%`] | 883 (med 883, 883–883) [`+16.9%`] |
| `total_tokens` | 41,600 (med 41,600, 41,600–41,600) | 49,079 (med 49,079, 49,079–49,079) [`+18.0%`] | 42,289 (med 42,289, 42,289–42,289) [`+1.7%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 7.00 (med 7.00, 7.00–7.00) | 8.00 (med 8.00, 8.00–8.00) [`+14.3%`] | 7.00 (med 7.00, 7.00–7.00) [`+0.0%`] |
| `duration_seconds` | 58.53 (med 58.53, 58.53–58.53) | 49.33 (med 49.33, 49.33–49.33) [`-15.7%`] | 36.15 (med 36.15, 36.15–36.15) [`-38.2%`] |
| `native_calls_total` | 16.00 (med 16.00, 16.00–16.00) | 7.00 (med 7.00, 7.00–7.00) [`-56.2%`] | 11.00 (med 11.00, 11.00–11.00) [`-31.2%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 8.00 (med 8.00, 8.00–8.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 39,931 (med 39,931, 39,931–39,931) | 14,244 (med 14,244, 14,244–14,244) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Task: `nestjs_task1_route_specificity_conflicts`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 36,079 (med 36,079, 36,079–36,079) | 41,801 (med 41,801, 41,801–41,801) [`+15.9%`] | 37,559 (med 37,559, 37,559–37,559) [`+4.1%`] |
| `cache_read_tokens` | 105,441 (med 105,441, 105,441–105,441) | 154,983 (med 154,983, 154,983–154,983) [`+47.0%`] | 113,210 (med 113,210, 113,210–113,210) [`+7.4%`] |
| `cumulative_input` | 141,520 (med 141,520, 141,520–141,520) | 196,784 (med 196,784, 196,784–196,784) [`+39.0%`] | 150,769 (med 150,769, 150,769–150,769) [`+6.5%`] |
| `cache_hit_ratio` | 0.745 (med 0.745, 0.745–0.745) | 0.788 (med 0.788, 0.788–0.788) [`+5.8%`] | 0.751 (med 0.751, 0.751–0.751) [`+0.8%`] |
| `output_tokens` | 5,521 (med 5,521, 5,521–5,521) | 7,278 (med 7,278, 7,278–7,278) [`+31.8%`] | 4,730 (med 4,730, 4,730–4,730) [`-14.3%`] |
| `thinking_tokens` | 755 (med 755, 755–755) | 3,378 (med 3,378, 3,378–3,378) [`+347.4%`] | 883 (med 883, 883–883) [`+16.9%`] |
| `total_tokens` | 41,600 (med 41,600, 41,600–41,600) | 49,079 (med 49,079, 49,079–49,079) [`+18.0%`] | 42,289 (med 42,289, 42,289–42,289) [`+1.7%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 7.00 (med 7.00, 7.00–7.00) | 8.00 (med 8.00, 8.00–8.00) [`+14.3%`] | 7.00 (med 7.00, 7.00–7.00) [`+0.0%`] |
| `duration_seconds` | 58.53 (med 58.53, 58.53–58.53) | 49.33 (med 49.33, 49.33–49.33) [`-15.7%`] | 36.15 (med 36.15, 36.15–36.15) [`-38.2%`] |
| `native_calls_total` | 16.00 (med 16.00, 16.00–16.00) | 7.00 (med 7.00, 7.00–7.00) [`-56.2%`] | 11.00 (med 11.00, 11.00–11.00) [`-31.2%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 8.00 (med 8.00, 8.00–8.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 39,931 (med 39,931, 39,931–39,931) | 14,244 (med 14,244, 14,244–14,244) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (1/1 runs).
- **`nestjs_task1_route_specificity_conflicts` / `guided` regression on `cumulative_input`:** `+39.0%` vs baseline.
- **`nestjs_task1_route_specificity_conflicts` / `unguided` regression on `cumulative_input`:** `+6.5%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `nestjs_task1_route_specificity_conflicts` | `baseline` | 1 | `OK` | 36,079 | 105,441 | 141,520 | 5,521 | 755 | 1 | 58.5 | `run_command` | 16 | 0 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `guided` | 1 | `OK` | 41,801 | 154,983 | 196,784 | 7,278 | 3,378 | 1 | 49.3 | `locate_bug` | 7 | 8 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `unguided` | 1 | `OK` | 37,559 | 113,210 | 150,769 | 4,730 | 883 | 1 | 36.2 | `locate_bug` | 11 | 2 | 1.000 |
