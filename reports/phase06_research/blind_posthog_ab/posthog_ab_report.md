# Blind `PostHog/posthog` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T05:18:38.044861+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/posthog_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `93fee28` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph MCP schema overhead (deterministic):** `5,022 B`
- **Runs completed:** `27/27` (stopped on quota: `False`)
- **PostHog cold index:** `912627.22 ms`, files=`73771`, nodes=`2908989`, edges=`1948860`, call_edges=`586508`, RSS=`3126.45 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 44,688 (med 50,078, 15,044–75,099) | 57,859 (med 60,506, 20,343–92,972) [`+29.5%`] | 40,684 (med 30,071, 20,534–65,818) [`-9.0%`] |
| `cache_read_tokens` | 241,381 (med 224,142, 127,240–539,132) | 208,929 (med 198,304, 136,795–294,970) [`-13.4%`] | 219,535 (med 207,443, 155,396–339,112) [`-9.1%`] |
| `cumulative_input` | 286,069 (med 256,416, 142,284–614,231) | 266,788 (med 261,686, 188,818–357,370) [`-6.7%`] | 260,219 (med 253,234, 189,675–403,736) [`-9.0%`] |
| `cache_hit_ratio` | 0.838 (med 0.874, 0.713–0.911) | 0.776 (med 0.810, 0.595–0.895) [`-7.4%`] | 0.842 (med 0.843, 0.741–0.911) [`+0.5%`] |
| `output_tokens` | 6,747 (med 6,520, 5,501–7,985) | 6,804 (med 6,625, 5,972–8,120) [`+0.8%`] | 6,837 (med 7,257, 4,034–8,484) [`+1.3%`] |
| `thinking_tokens` | 3,439 (med 3,137, 2,352–4,922) | 3,624 (med 3,277, 3,091–5,105) [`+5.4%`] | 3,607 (med 4,229, 603–4,959) [`+4.9%`] |
| `total_tokens` | 51,435 (med 58,057, 23,029–82,362) | 64,663 (med 67,094, 26,315–101,092) [`+25.7%`] | 47,520 (med 37,556, 28,105–74,302) [`-7.6%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 6.78 (med 6.00, 4.00–12.00) | 6.44 (med 6.00, 5.00–8.00) [`-4.9%`] | 6.33 (med 6.00, 5.00–9.00) [`-6.6%`] |
| `duration_seconds` | 45.38 (med 44.24, 38.10–58.48) | 64.45 (med 48.74, 37.03–218.16) [`+42.0%`] | 46.08 (med 46.91, 30.16–61.81) [`+1.5%`] |
| `native_calls_total` | 10.11 (med 8.00, 7.00–21.00) | 4.00 (med 4.00, 3.00–5.00) [`-60.4%`] | 9.67 (med 9.00, 7.00–14.00) [`-4.4%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 5.44 (med 5.00, 4.00–7.00) | 0.00 (med 0.00, 0.00–0.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 4.78 (med 5.00, 3.00–7.00) | 0.00 (med 0.00, 0.00–0.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 13,187 (med 14,111, 6,953–18,296) | 0.00 (med 0.00, 0.00–0.00) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 0.0% |
| `runs_ok` | 9/9 | 9/9 | 9/9 |

## Task: `task1_python_backend`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 50,839 (med 57,094, 32,274–63,148) | 62,096 (med 62,400, 60,506–63,382) [`+22.1%`] | 41,877 (med 30,071, 29,741–65,818) [`-17.6%`] |
| `cache_read_tokens` | 202,128 (med 224,142, 141,930–240,312) | 211,530 (med 198,304, 141,317–294,970) [`+4.7%`] | 192,154 (med 193,366, 159,934–223,163) [`-4.9%`] |
| `cumulative_input` | 252,967 (med 256,416, 199,024–303,460) | 273,626 (med 261,686, 201,823–357,370) [`+8.2%`] | 234,031 (med 253,234, 189,675–259,184) [`-7.5%`] |
| `cache_hit_ratio` | 0.793 (med 0.792, 0.713–0.874) | 0.761 (med 0.758, 0.700–0.825) [`-4.0%`] | 0.824 (med 0.843, 0.746–0.881) [`+3.9%`] |
| `output_tokens` | 6,338 (med 6,500, 5,993–6,520) | 7,043 (med 6,752, 6,588–7,788) [`+11.1%`] | 7,328 (med 7,815, 5,685–8,484) [`+15.6%`] |
| `thinking_tokens` | 3,074 (med 3,137, 2,737–3,347) | 3,586 (med 3,244, 3,091–4,422) [`+16.7%`] | 4,142 (med 4,745, 2,723–4,959) [`+34.8%`] |
| `total_tokens` | 57,176 (med 63,594, 38,267–69,668) | 69,139 (med 69,152, 67,094–71,170) [`+20.9%`] | 49,205 (med 37,556, 35,756–74,302) [`-13.9%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 6.00 (med 6.00, 5.00–7.00) | 6.33 (med 6.00, 5.00–8.00) [`+5.5%`] | 5.67 (med 6.00, 5.00–6.00) [`-5.5%`] |
| `duration_seconds` | 40.90 (med 40.37, 38.10–44.24) | 47.17 (med 48.74, 43.87–48.90) [`+15.3%`] | 47.07 (med 42.52, 36.87–61.81) [`+15.1%`] |
| `native_calls_total` | 7.67 (med 8.00, 7.00–8.00) | 4.00 (med 4.00, 4.00–4.00) [`-47.8%`] | 7.33 (med 7.00, 7.00–8.00) [`-4.4%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 5.33 (med 5.00, 5.00–6.00) | 0.00 (med 0.00, 0.00–0.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 5.00 (med 5.00, 4.00–6.00) | 0.00 (med 0.00, 0.00–0.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 11,784 (med 10,760, 10,387–14,205) | 0.00 (med 0.00, 0.00–0.00) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 0.0% |
| `runs_ok` | 3/3 | 3/3 | 3/3 |

## Task: `task2_ts_frontend`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 55,131 (med 57,588, 32,705–75,099) | 58,129 (med 57,029, 55,918–61,441) [`+5.4%`] | 49,354 (med 54,405, 29,034–64,624) [`-10.5%`] |
| `cache_read_tokens` | 356,036 (med 300,498, 228,478–539,132) | 264,500 (med 276,982, 239,192–277,327) [`-25.7%`] | 258,391 (med 280,664, 155,396–339,112) [`-27.4%`] |
| `cumulative_input` | 411,167 (med 333,203, 286,066–614,231) | 322,630 (med 334,011, 295,110–338,768) [`-21.5%`] | 307,745 (med 309,698, 209,801–403,736) [`-25.1%`] |
| `cache_hit_ratio` | 0.859 (med 0.878, 0.799–0.902) | 0.819 (med 0.819, 0.810–0.829) [`-4.7%`] | 0.829 (med 0.840, 0.741–0.906) [`-3.5%`] |
| `output_tokens` | 6,105 (med 5,552, 5,501–7,263) | 6,645 (med 6,625, 6,502–6,807) [`+8.8%`] | 5,528 (med 6,017, 4,034–6,532) [`-9.5%`] |
| `thinking_tokens` | 2,582 (med 2,485, 2,352–2,910) | 3,423 (med 3,277, 3,259–3,732) [`+32.5%`] | 2,266 (med 2,829, 603–3,366) [`-12.2%`] |
| `total_tokens` | 61,236 (med 63,140, 38,206–82,362) | 64,774 (med 63,654, 62,725–67,943) [`+5.8%`] | 54,882 (med 58,439, 35,051–71,156) [`-10.4%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 9.00 (med 8.00, 7.00–12.00) | 7.67 (med 8.00, 7.00–8.00) [`-14.8%`] | 7.00 (med 7.00, 5.00–9.00) [`-22.2%`] |
| `duration_seconds` | 49.00 (med 46.08, 42.44–58.48) | 47.73 (med 49.10, 44.89–49.20) [`-2.6%`] | 41.75 (med 46.91, 30.16–48.17) [`-14.8%`] |
| `native_calls_total` | 14.67 (med 12.00, 11.00–21.00) | 4.67 (med 5.00, 4.00–5.00) [`-68.2%`] | 12.67 (med 13.00, 11.00–14.00) [`-13.6%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 5.67 (med 5.00, 5.00–7.00) | 0.00 (med 0.00, 0.00–0.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 6.33 (med 6.00, 6.00–7.00) | 0.00 (med 0.00, 0.00–0.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 16,763 (med 17,883, 14,111–18,296) | 0.00 (med 0.00, 0.00–0.00) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 0.0% |
| `runs_ok` | 3/3 | 3/3 | 3/3 |

## Task: `task3_cross_boundary`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 28,095 (med 19,162, 15,044–50,078) | 53,352 (med 46,740, 20,343–92,972) [`+89.9%`] | 30,820 (med 20,581, 20,534–51,346) [`+9.7%`] |
| `cache_read_tokens` | 165,978 (med 173,857, 127,240–196,838) | 150,756 (med 142,078, 136,795–173,396) [`-9.2%`] | 208,060 (med 207,443, 205,346–211,391) [`+25.4%`] |
| `cumulative_input` | 194,073 (med 216,000, 142,284–223,935) | 204,108 (med 193,739, 188,818–229,767) [`+5.2%`] | 238,880 (med 231,925, 228,024–256,692) [`+23.1%`] |
| `cache_hit_ratio` | 0.861 (med 0.894, 0.776–0.911) | 0.748 (med 0.752, 0.595–0.895) [`-13.1%`] | 0.874 (med 0.910, 0.800–0.911) [`+1.5%`] |
| `output_tokens` | 7,797 (med 7,979, 7,426–7,985) | 6,724 (med 6,079, 5,972–8,120) [`-13.8%`] | 7,654 (med 7,524, 7,257–8,181) [`-1.8%`] |
| `thinking_tokens` | 4,662 (med 4,852, 4,212–4,922) | 3,862 (med 3,323, 3,159–5,105) [`-17.1%`] | 4,414 (med 4,273, 4,229–4,740) [`-5.3%`] |
| `total_tokens` | 35,891 (med 26,588, 23,029–58,057) | 60,075 (med 52,819, 26,315–101,092) [`+67.4%`] | 38,474 (med 28,715, 28,105–58,603) [`+7.2%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 5.33 (med 6.00, 4.00–6.00) | 5.33 (med 5.00, 5.00–6.00) [`+0.0%`] | 6.33 (med 6.00, 6.00–7.00) [`+18.8%`] |
| `duration_seconds` | 46.25 (med 47.78, 41.37–49.60) | 98.46 (med 40.18, 37.03–218.16) [`+112.9%`] | 49.41 (med 47.94, 42.57–57.74) [`+6.8%`] |
| `native_calls_total` | 8.00 (med 8.00, 7.00–9.00) | 3.33 (med 3.00, 3.00–4.00) [`-58.3%`] | 9.00 (med 9.00, 8.00–10.00) [`+12.5%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 5.33 (med 5.00, 4.00–7.00) | 0.00 (med 0.00, 0.00–0.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 3.00 (med 3.00, 3.00–3.00) | 0.00 (med 0.00, 0.00–0.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 11,015 (med 9,222, 6,953–16,870) | 0.00 (med 0.00, 0.00–0.00) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 0.0% |
| `runs_ok` | 3/3 | 3/3 | 3/3 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `0.0%` (0/9 runs).
- **`task1_python_backend` / `guided` regression on `cumulative_input`:** `+8.2%` vs baseline.
- **`task1_python_backend` / `guided` slower on `duration_seconds`:** `+15.3%` vs baseline.
- **`task1_python_backend` / `unguided` slower on `duration_seconds`:** `+15.1%` vs baseline.
- **`task3_cross_boundary` / `guided` regression on `cumulative_input`:** `+5.2%` vs baseline.
- **`task3_cross_boundary` / `guided` slower on `duration_seconds`:** `+112.9%` vs baseline.
- **`task3_cross_boundary` / `unguided` regression on `cumulative_input`:** `+23.1%` vs baseline.
- **`task3_cross_boundary` / `unguided` slower on `duration_seconds`:** `+6.8%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `task1_python_backend` | `baseline` | 1 | `OK` | 63,148 | 240,312 | 303,460 | 6,520 | 3,347 | 1 | 44.2 | `run_command` | 8 | 0 | 1.000 |
| `task1_python_backend` | `guided` | 1 | `OK` | 62,400 | 294,970 | 357,370 | 6,752 | 3,244 | 1 | 48.9 | `locate_bug` | 4 | 6 | 1.000 |
| `task1_python_backend` | `unguided` | 1 | `OK` | 30,071 | 223,163 | 253,234 | 5,685 | 2,723 | 1 | 36.9 | `run_command` | 7 | 0 | 1.000 |
| `task2_ts_frontend` | `baseline` | 1 | `OK` | 75,099 | 539,132 | 614,231 | 7,263 | 2,910 | 1 | 58.5 | `run_command` | 21 | 0 | 1.000 |
| `task2_ts_frontend` | `guided` | 1 | `OK` | 61,441 | 277,327 | 338,768 | 6,502 | 3,277 | 1 | 49.2 | `locate_bug` | 4 | 7 | 1.000 |
| `task2_ts_frontend` | `unguided` | 1 | `OK` | 54,405 | 155,396 | 209,801 | 4,034 | 603 | 1 | 30.2 | `run_command` | 11 | 0 | 1.000 |
| `task3_cross_boundary` | `baseline` | 1 | `OK` | 15,044 | 127,240 | 142,284 | 7,985 | 4,922 | 1 | 49.6 | `run_command` | 7 | 0 | 1.000 |
| `task3_cross_boundary` | `guided` | 1 | `OK` | 46,740 | 142,078 | 188,818 | 6,079 | 3,159 | 1 | 37.0 | `locate_bug` | 4 | 3 | 1.000 |
| `task3_cross_boundary` | `unguided` | 1 | `OK` | 20,581 | 207,443 | 228,024 | 7,524 | 4,273 | 1 | 57.7 | `run_command` | 8 | 0 | 1.000 |
| `task1_python_backend` | `baseline` | 2 | `OK` | 57,094 | 141,930 | 199,024 | 6,500 | 3,137 | 1 | 38.1 | `run_command` | 7 | 0 | 1.000 |
| `task1_python_backend` | `guided` | 2 | `OK` | 60,506 | 141,317 | 201,823 | 6,588 | 3,091 | 1 | 43.9 | `locate_bug` | 4 | 5 | 1.000 |
| `task1_python_backend` | `unguided` | 2 | `OK` | 29,741 | 159,934 | 189,675 | 7,815 | 4,959 | 1 | 42.5 | `run_command` | 7 | 0 | 1.000 |
| `task2_ts_frontend` | `baseline` | 2 | `OK` | 57,588 | 228,478 | 286,066 | 5,552 | 2,352 | 1 | 42.4 | `run_command` | 11 | 0 | 1.000 |
| `task2_ts_frontend` | `guided` | 2 | `OK` | 55,918 | 239,192 | 295,110 | 6,807 | 3,732 | 1 | 49.1 | `locate_bug` | 5 | 6 | 1.000 |
| `task2_ts_frontend` | `unguided` | 2 | `OK` | 64,624 | 339,112 | 403,736 | 6,532 | 3,366 | 1 | 48.2 | `run_command` | 14 | 0 | 1.000 |
| `task3_cross_boundary` | `baseline` | 2 | `OK` | 50,078 | 173,857 | 223,935 | 7,979 | 4,852 | 1 | 47.8 | `run_command` | 8 | 0 | 1.000 |
| `task3_cross_boundary` | `guided` | 2 | `OK` | 92,972 | 136,795 | 229,767 | 8,120 | 5,105 | 1 | 218.2 | `locate_bug` | 3 | 3 | 1.000 |
| `task3_cross_boundary` | `unguided` | 2 | `OK` | 51,346 | 205,346 | 256,692 | 7,257 | 4,229 | 1 | 47.9 | `run_command` | 9 | 0 | 1.000 |
| `task1_python_backend` | `baseline` | 3 | `OK` | 32,274 | 224,142 | 256,416 | 5,993 | 2,737 | 1 | 40.4 | `run_command` | 8 | 0 | 1.000 |
| `task1_python_backend` | `guided` | 3 | `OK` | 63,382 | 198,304 | 261,686 | 7,788 | 4,422 | 1 | 48.7 | `locate_bug` | 4 | 4 | 1.000 |
| `task1_python_backend` | `unguided` | 3 | `OK` | 65,818 | 193,366 | 259,184 | 8,484 | 4,745 | 1 | 61.8 | `run_command` | 8 | 0 | 1.000 |
| `task2_ts_frontend` | `baseline` | 3 | `OK` | 32,705 | 300,498 | 333,203 | 5,501 | 2,485 | 1 | 46.1 | `run_command` | 12 | 0 | 1.000 |
| `task2_ts_frontend` | `guided` | 3 | `OK` | 57,029 | 276,982 | 334,011 | 6,625 | 3,259 | 1 | 44.9 | `locate_bug` | 5 | 6 | 1.000 |
| `task2_ts_frontend` | `unguided` | 3 | `OK` | 29,034 | 280,664 | 309,698 | 6,017 | 2,829 | 1 | 46.9 | `run_command` | 13 | 0 | 1.000 |
| `task3_cross_boundary` | `baseline` | 3 | `OK` | 19,162 | 196,838 | 216,000 | 7,426 | 4,212 | 1 | 41.4 | `run_command` | 9 | 0 | 1.000 |
| `task3_cross_boundary` | `guided` | 3 | `OK` | 20,343 | 173,396 | 193,739 | 5,972 | 3,323 | 1 | 40.2 | `locate_bug` | 3 | 3 | 1.000 |
| `task3_cross_boundary` | `unguided` | 3 | `OK` | 20,534 | 211,391 | 231,925 | 8,181 | 4,740 | 1 | 42.6 | `run_command` | 10 | 0 | 1.000 |

## Forensic Trace Analysis & Phase 6.1 Low-RAM Indexing Receipt

### 1. PostHog Cold-Indexing Fix (Before vs. After on `77,619` Entries / `743.85 MB`)
During initial blind setup on `PostHog/posthog` (`91bf421c`), `phase6-frontier` (`95a97cc`) hit a runaway RSS blowup (`> 11.65 GiB` RSS, `1.3 GiB` swap, laptop freeze at `537s`) caused by:
1. Unbounded `raw_expr` / `receiver_expr` extraction on nested fluent calls (`services/mcp/src/generated/experiments/api.ts`: `1.49 MB` → `21.75 MB` `raw_expr` + `9.24 MB` `receiver_expr`, duplicated 6× into `UNRESOLVED` nodes and `refs`).
2. `inv.contents` retaining all `743.85 MB` raw bytes + duplicate UTF-8 decoded `obs.text` (`1.97 GiB` immediately after discovery).
3. Unbounded `ProcessPoolExecutor` buffers, non-slotted AST/graph dataclasses, giant in-memory `bulk_rows` FTS lists, and holding `3.59M` `ReferenceSite` + `1.96M` `UNRESOLVED` `GraphNode` objects in RAM simultaneously during `resolve_all_calls`.

After structural fixes (`59aac6a`, `319 passed, 11 skipped`, `ruff`/`mypy` clean, zero diff on frozen Phase 3 artifacts):
- **Discovery RSS:** `1,970 MiB` → **`169 MiB`** (`-91.4%`).
- **Post-parse RSS (`75,040` files):** `6,382 MiB` → **`2,943 MiB`** (`-53.9%`).
- **Peak indexing RSS:** `> 11,652 MiB` (freeze) → **`5,599 MiB`** (`min_avail = 6,436 MiB`, completed cleanly with `0` failed files).
- **Steady MCP serving RSS (`gen:1:52cf4fbf8894`):** **`140.33 MiB`** (`949,883` OGCSR nodes, `1,948,263` forward edges, `3,589,314` refs, `torch_imported = false`).

### 2. Why `guided` Cut Native Calls `-60.4%` & Cumulative Input `-6.7%` Yet Regressed on Fresh Input (`+29.5%`) and Mean Latency (`+42.0%`)
Direct inspection of raw `.ndjson` traces reveals four exact mechanisms:
1. **Call-1 `compact_gnn` localization on 75,040 files was fast (`2.89s–3.38s`) and accurate:**
   - `task1_python_backend`: ranked `posthog/models/event_filter_config.py` `#2` with `posthog/api/event_filter_config.py` linked on Call 1 (`3.36s`).
   - `task2_ts_frontend`: ranked `frontend/src/scenes/data-management/ingestion-warnings/ingestionWarningsLogic.ts` **`#1`** (`3.38s`).
   - `task3_cross_boundary`: ranked **all three** full-stack target files (`deadLetterQueueLogic.ts`, `MetricsTab.tsx`, `posthog/api/dead_letter_queue.py`) **`#1, #2, #3`** (`2.89s–3.27s`).
2. **Median vs. mean latency distortion from a single API stall (`task3_cross_boundary__guided__r2`):**
   - `locate_bug` took `2.89s` and two `find_symbol` calls took `0.01s–0.02s`; step 16 (`agent_response`) then stalled **`178.42s`** inside the LLM API and dropped the prefix cache (`step 18: input_tokens = 43,346, cache_read_tokens = 0`).
   - On Task 3 **medians**, `guided` beat `baseline` on both latency (**`40.18s` vs `47.78s`, `-15.9%`**) and cumulative input (**`193,739` vs `216,000`, `-10.3%`**).
3. **`agy` lazy MCP schema tax + redundant post-read calls:**
   - Every `guided` session spent an entire extra Turn 1 executing `4–7` `read_file` calls on `~/.gemini/antigravity-cli/mcp/ontograph/*.json` before calling `locate_bug`, then still read full target files natively (`3–5` `read_file` calls) AND made `2–5` follow-up `find_symbol` / `trace_dependencies` calls afterward.
   - `task1_python_backend__guided__r1` logged `1` caller-argument `INVALID_INPUT` error (`symbol` vs `query` conflict on `find_symbol`); all other `42/43` MCP calls succeeded with zero server errors.
4. **Zero unguided adoption (`0/9 = 0.0%`):**
   - Because `agy` hides OntoGraph tools behind lazy `call_mcp_tool` schemas instead of eager top-level tools, `unguided` sessions defaulted immediately to eager `run_command` (`grep`) on all 9 runs and never invoked OntoGraph once.
