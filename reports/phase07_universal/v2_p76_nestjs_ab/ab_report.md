# Blind `nestjs/nest (unseen TypeScript)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T07:59:11.762384+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_nestjs_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `53cf37e` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `6/6` (stopped on quota: `False`)
- **nestjs/nest (unseen TypeScript) cold index:** `16752.54 ms`, files=`2761`, nodes=`136626`, edges=`49944`, call_edges=`6594`, RSS=`298.6 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 39,968 (med 39,968, 28,666–51,271) | 43,026 (med 43,026, 35,368–50,685) [`+7.7%`] | 35,362 (med 35,362, 32,272–38,453) [`-11.5%`] |
| `cache_read_tokens` | 119,198 (med 119,198, 68,555–169,840) | 140,312 (med 140,312, 122,548–158,077) [`+17.7%`] | 120,556 (med 120,556, 113,393–127,718) [`+1.1%`] |
| `cumulative_input` | 159,166 (med 159,166, 97,221–221,111) | 183,339 (med 183,339, 157,916–208,762) [`+15.2%`] | 155,918 (med 155,918, 145,665–166,171) [`-2.0%`] |
| `cache_hit_ratio` | 0.736 (med 0.737, 0.705–0.768) | 0.766 (med 0.767, 0.757–0.776) [`+4.1%`] | 0.774 (med 0.774, 0.769–0.778) [`+5.2%`] |
| `output_tokens` | 4,359 (med 4,359, 3,952–4,766) | 6,476 (med 6,476, 6,208–6,743) [`+48.5%`] | 5,093 (med 5,093, 4,569–5,617) [`+16.8%`] |
| `thinking_tokens` | 584 (med 584, 472–695) | 2,168 (med 2,168, 1,615–2,721) [`+271.6%`] | 897 (med 897, 807–987) [`+53.7%`] |
| `total_tokens` | 44,328 (med 44,328, 32,618–56,037) | 49,502 (med 49,502, 42,111–56,893) [`+11.7%`] | 40,456 (med 40,456, 36,841–44,070) [`-8.7%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 7.00 (med 7.00, 6.00–8.00) | 9.00 (med 9.00, 8.00–10.00) [`+28.6%`] | 8.00 (med 8.00, 8.00–8.00) [`+14.3%`] |
| `duration_seconds` | 32.22 (med 32.22, 30.63–33.80) | 51.45 (med 51.45, 40.30–62.59) [`+59.7%`] | 39.38 (med 39.38, 30.83–47.92) [`+22.2%`] |
| `native_calls_total` | 16.00 (med 16.00, 12.00–20.00) | 16.50 (med 16.50, 13.00–20.00) [`+3.1%`] | 14.00 (med 14.00, 14.00–14.00) [`-12.5%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 0.00 (med 0.00, 0.00–0.00) | 3,221 (med 3,221, 0–6,442) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Task: `nestjs_task1_route_specificity_conflicts`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 51,271 (med 51,271, 51,271–51,271) | 50,685 (med 50,685, 50,685–50,685) [`-1.1%`] | 38,453 (med 38,453, 38,453–38,453) [`-25.0%`] |
| `cache_read_tokens` | 169,840 (med 169,840, 169,840–169,840) | 158,077 (med 158,077, 158,077–158,077) [`-6.9%`] | 127,718 (med 127,718, 127,718–127,718) [`-24.8%`] |
| `cumulative_input` | 221,111 (med 221,111, 221,111–221,111) | 208,762 (med 208,762, 208,762–208,762) [`-5.6%`] | 166,171 (med 166,171, 166,171–166,171) [`-24.9%`] |
| `cache_hit_ratio` | 0.768 (med 0.768, 0.768–0.768) | 0.757 (med 0.757, 0.757–0.757) [`-1.4%`] | 0.769 (med 0.769, 0.769–0.769) [`+0.1%`] |
| `output_tokens` | 4,766 (med 4,766, 4,766–4,766) | 6,208 (med 6,208, 6,208–6,208) [`+30.3%`] | 5,617 (med 5,617, 5,617–5,617) [`+17.9%`] |
| `thinking_tokens` | 695 (med 695, 695–695) | 1,615 (med 1,615, 1,615–1,615) [`+132.4%`] | 807 (med 807, 807–807) [`+16.1%`] |
| `total_tokens` | 56,037 (med 56,037, 56,037–56,037) | 56,893 (med 56,893, 56,893–56,893) [`+1.5%`] | 44,070 (med 44,070, 44,070–44,070) [`-21.4%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 8.00 (med 8.00, 8.00–8.00) | 10.00 (med 10.00, 10.00–10.00) [`+25.0%`] | 8.00 (med 8.00, 8.00–8.00) [`+0.0%`] |
| `duration_seconds` | 33.80 (med 33.80, 33.80–33.80) | 62.59 (med 62.59, 62.59–62.59) [`+85.2%`] | 47.92 (med 47.92, 47.92–47.92) [`+41.8%`] |
| `native_calls_total` | 20.00 (med 20.00, 20.00–20.00) | 20.00 (med 20.00, 20.00–20.00) [`+0.0%`] | 14.00 (med 14.00, 14.00–14.00) [`-30.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 0.00 (med 0.00, 0.00–0.00) | 0.00 (med 0.00, 0.00–0.00) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Task: `nestjs_task2_circular_dep_settlement`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 28,666 (med 28,666, 28,666–28,666) | 35,368 (med 35,368, 35,368–35,368) [`+23.4%`] | 32,272 (med 32,272, 32,272–32,272) [`+12.6%`] |
| `cache_read_tokens` | 68,555 (med 68,555, 68,555–68,555) | 122,548 (med 122,548, 122,548–122,548) [`+78.8%`] | 113,393 (med 113,393, 113,393–113,393) [`+65.4%`] |
| `cumulative_input` | 97,221 (med 97,221, 97,221–97,221) | 157,916 (med 157,916, 157,916–157,916) [`+62.4%`] | 145,665 (med 145,665, 145,665–145,665) [`+49.8%`] |
| `cache_hit_ratio` | 0.705 (med 0.705, 0.705–0.705) | 0.776 (med 0.776, 0.776–0.776) [`+10.1%`] | 0.778 (med 0.778, 0.778–0.778) [`+10.3%`] |
| `output_tokens` | 3,952 (med 3,952, 3,952–3,952) | 6,743 (med 6,743, 6,743–6,743) [`+70.6%`] | 4,569 (med 4,569, 4,569–4,569) [`+15.6%`] |
| `thinking_tokens` | 472 (med 472, 472–472) | 2,721 (med 2,721, 2,721–2,721) [`+476.5%`] | 987 (med 987, 987–987) [`+109.1%`] |
| `total_tokens` | 32,618 (med 32,618, 32,618–32,618) | 42,111 (med 42,111, 42,111–42,111) [`+29.1%`] | 36,841 (med 36,841, 36,841–36,841) [`+12.9%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 6.00 (med 6.00, 6.00–6.00) | 8.00 (med 8.00, 8.00–8.00) [`+33.3%`] | 8.00 (med 8.00, 8.00–8.00) [`+33.3%`] |
| `duration_seconds` | 30.63 (med 30.63, 30.63–30.63) | 40.30 (med 40.30, 40.30–40.30) [`+31.6%`] | 30.83 (med 30.83, 30.83–30.83) [`+0.7%`] |
| `native_calls_total` | 12.00 (med 12.00, 12.00–12.00) | 13.00 (med 13.00, 13.00–13.00) [`+8.3%`] | 14.00 (med 14.00, 14.00–14.00) [`+16.7%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 0.00 (med 0.00, 0.00–0.00) | 6,442 (med 6,442, 6,442–6,442) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (2/2 runs).
- **`nestjs_task1_route_specificity_conflicts` / `guided` slower on `duration_seconds`:** `+85.2%` vs baseline.
- **`nestjs_task1_route_specificity_conflicts` / `unguided` slower on `duration_seconds`:** `+41.8%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `guided` regression on `cumulative_input`:** `+62.4%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `guided` slower on `duration_seconds`:** `+31.6%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `unguided` regression on `cumulative_input`:** `+49.8%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `unguided` slower on `duration_seconds`:** `+0.7%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `nestjs_task1_route_specificity_conflicts` | `baseline` | 1 | `OK` | 51,271 | 169,840 | 221,111 | 4,766 | 695 | 1 | 33.8 | `run_command` | 20 | 0 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `guided` | 1 | `OK` | 50,685 | 158,077 | 208,762 | 6,208 | 1,615 | 1 | 62.6 | `locate_bug` | 20 | 1 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `unguided` | 1 | `OK` | 38,453 | 127,718 | 166,171 | 5,617 | 807 | 1 | 47.9 | `locate_bug` | 14 | 1 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `baseline` | 1 | `OK` | 28,666 | 68,555 | 97,221 | 3,952 | 472 | 1 | 30.6 | `run_command` | 12 | 0 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `guided` | 1 | `OK` | 35,368 | 122,548 | 157,916 | 6,743 | 2,721 | 1 | 40.3 | `locate_bug` | 13 | 1 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `unguided` | 1 | `OK` | 32,272 | 113,393 | 145,665 | 4,569 | 987 | 1 | 30.8 | `locate_bug` | 14 | 1 | 1.000 |
