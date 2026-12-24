# Blind `nestjs/nest (unseen TypeScript)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T07:20:12.284910+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_nestjs_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `f3e631f` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `6/6` (stopped on quota: `False`)
- **nestjs/nest (unseen TypeScript) cold index:** `16752.54 ms`, files=`2761`, nodes=`136626`, edges=`49944`, call_edges=`6594`, RSS=`298.6 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 39,966 (med 39,966, 30,201–49,730) | 35,789 (med 35,789, 33,741–37,837) [`-10.4%`] | 35,532 (med 35,532, 31,068–39,996) [`-11.1%`] |
| `cache_read_tokens` | 101,900 (med 101,900, 68,900–134,900) | 129,530 (med 129,530, 128,521–130,538) [`+27.1%`] | 129,458 (med 129,458, 88,913–170,003) [`+27.0%`] |
| `cumulative_input` | 141,866 (med 141,866, 99,101–184,630) | 165,318 (med 165,318, 164,279–166,358) [`+16.5%`] | 164,990 (med 164,990, 119,981–209,999) [`+16.3%`] |
| `cache_hit_ratio` | 0.713 (med 0.713, 0.695–0.731) | 0.784 (med 0.784, 0.773–0.795) [`+10.0%`] | 0.775 (med 0.775, 0.741–0.809) [`+8.7%`] |
| `output_tokens` | 4,310 (med 4,310, 3,816–4,804) | 5,543 (med 5,543, 5,244–5,842) [`+28.6%`] | 5,190 (med 5,190, 4,696–5,683) [`+20.4%`] |
| `thinking_tokens` | 559 (med 559, 508–610) | 838 (med 838, 791–886) [`+50.0%`] | 1,644 (med 1,644, 657–2,630) [`+194.0%`] |
| `total_tokens` | 44,276 (med 44,276, 34,017–54,534) | 41,332 (med 41,332, 39,583–43,081) [`-6.7%`] | 40,722 (med 40,722, 36,751–44,692) [`-8.0%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 6.50 (med 6.50, 6.00–7.00) | 8.50 (med 8.50, 8.00–9.00) [`+30.8%`] | 8.00 (med 8.00, 7.00–9.00) [`+23.1%`] |
| `duration_seconds` | 31.49 (med 31.49, 27.24–35.74) | 40.80 (med 40.80, 38.51–43.09) [`+29.6%`] | 38.58 (med 38.58, 36.77–40.38) [`+22.5%`] |
| `native_calls_total` | 13.50 (med 13.50, 10.00–17.00) | 6.50 (med 6.50, 1.00–12.00) [`-51.9%`] | 8.00 (med 8.00, 4.00–12.00) [`-40.7%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 3.50 (med 3.50, 3.00–4.00) | 3.50 (med 3.50, 3.00–4.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 9.00 (med 9.00, 1.00–17.00) | 2.50 (med 2.50, 1.00–4.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 18,892 (med 18,892, 7,625–30,159) | 12,330 (med 12,330, 8,358–16,302) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Task: `nestjs_task1_route_specificity_conflicts`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 49,730 (med 49,730, 49,730–49,730) | 37,837 (med 37,837, 37,837–37,837) [`-23.9%`] | 39,996 (med 39,996, 39,996–39,996) [`-19.6%`] |
| `cache_read_tokens` | 134,900 (med 134,900, 134,900–134,900) | 128,521 (med 128,521, 128,521–128,521) [`-4.7%`] | 170,003 (med 170,003, 170,003–170,003) [`+26.0%`] |
| `cumulative_input` | 184,630 (med 184,630, 184,630–184,630) | 166,358 (med 166,358, 166,358–166,358) [`-9.9%`] | 209,999 (med 209,999, 209,999–209,999) [`+13.7%`] |
| `cache_hit_ratio` | 0.731 (med 0.731, 0.731–0.731) | 0.773 (med 0.773, 0.773–0.773) [`+5.8%`] | 0.809 (med 0.809, 0.809–0.809) [`+10.7%`] |
| `output_tokens` | 4,804 (med 4,804, 4,804–4,804) | 5,244 (med 5,244, 5,244–5,244) [`+9.2%`] | 4,696 (med 4,696, 4,696–4,696) [`-2.2%`] |
| `thinking_tokens` | 610 (med 610, 610–610) | 791 (med 791, 791–791) [`+29.7%`] | 657 (med 657, 657–657) [`+7.7%`] |
| `total_tokens` | 54,534 (med 54,534, 54,534–54,534) | 43,081 (med 43,081, 43,081–43,081) [`-21.0%`] | 44,692 (med 44,692, 44,692–44,692) [`-18.1%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 7.00 (med 7.00, 7.00–7.00) | 8.00 (med 8.00, 8.00–8.00) [`+14.3%`] | 9.00 (med 9.00, 9.00–9.00) [`+28.6%`] |
| `duration_seconds` | 35.74 (med 35.74, 35.74–35.74) | 38.51 (med 38.51, 38.51–38.51) [`+7.8%`] | 36.77 (med 36.77, 36.77–36.77) [`+2.9%`] |
| `native_calls_total` | 17.00 (med 17.00, 17.00–17.00) | 12.00 (med 12.00, 12.00–12.00) [`-29.4%`] | 12.00 (med 12.00, 12.00–12.00) [`-29.4%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 3.00 (med 3.00, 3.00–3.00) | 3.00 (med 3.00, 3.00–3.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 7,625 (med 7,625, 7,625–7,625) | 8,358 (med 8,358, 8,358–8,358) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Task: `nestjs_task2_circular_dep_settlement`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 30,201 (med 30,201, 30,201–30,201) | 33,741 (med 33,741, 33,741–33,741) [`+11.7%`] | 31,068 (med 31,068, 31,068–31,068) [`+2.9%`] |
| `cache_read_tokens` | 68,900 (med 68,900, 68,900–68,900) | 130,538 (med 130,538, 130,538–130,538) [`+89.5%`] | 88,913 (med 88,913, 88,913–88,913) [`+29.1%`] |
| `cumulative_input` | 99,101 (med 99,101, 99,101–99,101) | 164,279 (med 164,279, 164,279–164,279) [`+65.8%`] | 119,981 (med 119,981, 119,981–119,981) [`+21.1%`] |
| `cache_hit_ratio` | 0.695 (med 0.695, 0.695–0.695) | 0.795 (med 0.795, 0.795–0.795) [`+14.4%`] | 0.741 (med 0.741, 0.741–0.741) [`+6.6%`] |
| `output_tokens` | 3,816 (med 3,816, 3,816–3,816) | 5,842 (med 5,842, 5,842–5,842) [`+53.1%`] | 5,683 (med 5,683, 5,683–5,683) [`+48.9%`] |
| `thinking_tokens` | 508 (med 508, 508–508) | 886 (med 886, 886–886) [`+74.4%`] | 2,630 (med 2,630, 2,630–2,630) [`+417.7%`] |
| `total_tokens` | 34,017 (med 34,017, 34,017–34,017) | 39,583 (med 39,583, 39,583–39,583) [`+16.4%`] | 36,751 (med 36,751, 36,751–36,751) [`+8.0%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 6.00 (med 6.00, 6.00–6.00) | 9.00 (med 9.00, 9.00–9.00) [`+50.0%`] | 7.00 (med 7.00, 7.00–7.00) [`+16.7%`] |
| `duration_seconds` | 27.24 (med 27.24, 27.24–27.24) | 43.09 (med 43.09, 43.09–43.09) [`+58.2%`] | 40.38 (med 40.38, 40.38–40.38) [`+48.2%`] |
| `native_calls_total` | 10.00 (med 10.00, 10.00–10.00) | 1.00 (med 1.00, 1.00–1.00) [`-90.0%`] | 4.00 (med 4.00, 4.00–4.00) [`-60.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 4.00 (med 4.00, 4.00–4.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 17.00 (med 17.00, 17.00–17.00) | 4.00 (med 4.00, 4.00–4.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 30,159 (med 30,159, 30,159–30,159) | 16,302 (med 16,302, 16,302–16,302) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (2/2 runs).
- **`nestjs_task1_route_specificity_conflicts` / `guided` slower on `duration_seconds`:** `+7.8%` vs baseline.
- **`nestjs_task1_route_specificity_conflicts` / `unguided` regression on `cumulative_input`:** `+13.7%` vs baseline.
- **`nestjs_task1_route_specificity_conflicts` / `unguided` slower on `duration_seconds`:** `+2.9%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `guided` regression on `cumulative_input`:** `+65.8%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `guided` slower on `duration_seconds`:** `+58.2%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `unguided` regression on `cumulative_input`:** `+21.1%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `unguided` slower on `duration_seconds`:** `+48.2%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `nestjs_task1_route_specificity_conflicts` | `baseline` | 1 | `OK` | 49,730 | 134,900 | 184,630 | 4,804 | 610 | 1 | 35.7 | `run_command` | 17 | 0 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `guided` | 1 | `OK` | 37,837 | 128,521 | 166,358 | 5,244 | 791 | 1 | 38.5 | `locate_bug` | 12 | 1 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `unguided` | 1 | `OK` | 39,996 | 170,003 | 209,999 | 4,696 | 657 | 1 | 36.8 | `locate_bug` | 12 | 1 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `baseline` | 1 | `OK` | 30,201 | 68,900 | 99,101 | 3,816 | 508 | 1 | 27.2 | `run_command` | 10 | 0 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `guided` | 1 | `OK` | 33,741 | 130,538 | 164,279 | 5,842 | 886 | 1 | 43.1 | `locate_bug` | 1 | 17 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `unguided` | 1 | `OK` | 31,068 | 88,913 | 119,981 | 5,683 | 2,630 | 1 | 40.4 | `locate_bug` | 4 | 4 | 1.000 |
