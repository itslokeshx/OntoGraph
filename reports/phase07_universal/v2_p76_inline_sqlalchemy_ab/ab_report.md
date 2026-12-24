# Blind `sqlalchemy/sqlalchemy (unseen Python)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T08:07:48.301576+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_sqlalchemy_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `bed55b4` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `6/6` (stopped on quota: `False`)
- **sqlalchemy/sqlalchemy (unseen Python) cold index:** `22115.57 ms`, files=`697`, nodes=`134691`, edges=`64273`, call_edges=`13377`, RSS=`316.84 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 31,912 (med 31,912, 30,329–33,496) | 27,355 (med 27,355, 25,809–28,901) [`-14.3%`] | 31,498 (med 31,498, 25,158–37,837) [`-1.3%`] |
| `cache_read_tokens` | 58,022 (med 58,022, 45,778–70,267) | 66,214 (med 66,214, 56,133–76,295) [`+14.1%`] | 90,975 (med 90,975, 36,480–145,470) [`+56.8%`] |
| `cumulative_input` | 89,935 (med 89,935, 79,274–100,596) | 93,569 (med 93,569, 81,942–105,196) [`+4.0%`] | 122,472 (med 122,472, 61,638–183,307) [`+36.2%`] |
| `cache_hit_ratio` | 0.638 (med 0.638, 0.578–0.699) | 0.705 (med 0.705, 0.685–0.725) [`+10.5%`] | 0.693 (med 0.693, 0.592–0.794) [`+8.6%`] |
| `output_tokens` | 5,880 (med 5,880, 4,101–7,660) | 4,848 (med 4,848, 3,840–5,856) [`-17.6%`] | 5,796 (med 5,796, 4,167–7,424) [`-1.4%`] |
| `thinking_tokens` | 2,300 (med 2,300, 479–4,120) | 1,585 (med 1,585, 476–2,694) [`-31.1%`] | 2,316 (med 2,316, 963–3,669) [`+0.7%`] |
| `total_tokens` | 37,793 (med 37,793, 34,430–41,156) | 32,203 (med 32,203, 31,665–32,741) [`-14.8%`] | 37,293 (med 37,293, 32,582–42,004) [`-1.3%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 5.00 (med 5.00, 4.00–6.00) | 5.50 (med 5.50, 5.00–6.00) [`+10.0%`] | 6.50 (med 6.50, 4.00–9.00) [`+30.0%`] |
| `duration_seconds` | 31.21 (med 31.21, 29.66–32.76) | 27.93 (med 27.93, 23.92–31.95) [`-10.5%`] | 36.54 (med 36.54, 31.88–41.20) [`+17.1%`] |
| `native_calls_total` | 6.00 (med 6.00, 4.00–8.00) | 5.00 (med 5.00, 4.00–6.00) [`-16.7%`] | 7.50 (med 7.50, 6.00–9.00) [`+25.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 8,930 (med 8,930, 8,466–9,395) | 3,631 (med 3,631, 3,597–3,665) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Task: `sqlalchemy_task1_queuepool_overflow_invalidation`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 33,496 (med 33,496, 33,496–33,496) | 25,809 (med 25,809, 25,809–25,809) [`-22.9%`] | 25,158 (med 25,158, 25,158–25,158) [`-24.9%`] |
| `cache_read_tokens` | 45,778 (med 45,778, 45,778–45,778) | 56,133 (med 56,133, 56,133–56,133) [`+22.6%`] | 36,480 (med 36,480, 36,480–36,480) [`-20.3%`] |
| `cumulative_input` | 79,274 (med 79,274, 79,274–79,274) | 81,942 (med 81,942, 81,942–81,942) [`+3.4%`] | 61,638 (med 61,638, 61,638–61,638) [`-22.2%`] |
| `cache_hit_ratio` | 0.578 (med 0.578, 0.578–0.578) | 0.685 (med 0.685, 0.685–0.685) [`+18.5%`] | 0.592 (med 0.592, 0.592–0.592) [`+2.4%`] |
| `output_tokens` | 7,660 (med 7,660, 7,660–7,660) | 5,856 (med 5,856, 5,856–5,856) [`-23.6%`] | 7,424 (med 7,424, 7,424–7,424) [`-3.1%`] |
| `thinking_tokens` | 4,120 (med 4,120, 4,120–4,120) | 2,694 (med 2,694, 2,694–2,694) [`-34.6%`] | 3,669 (med 3,669, 3,669–3,669) [`-10.9%`] |
| `total_tokens` | 41,156 (med 41,156, 41,156–41,156) | 31,665 (med 31,665, 31,665–31,665) [`-23.1%`] | 32,582 (med 32,582, 32,582–32,582) [`-20.8%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 4.00 (med 4.00, 4.00–4.00) | 5.00 (med 5.00, 5.00–5.00) [`+25.0%`] | 4.00 (med 4.00, 4.00–4.00) [`+0.0%`] |
| `duration_seconds` | 32.76 (med 32.76, 32.76–32.76) | 31.95 (med 31.95, 31.95–31.95) [`-2.5%`] | 31.88 (med 31.88, 31.88–31.88) [`-2.7%`] |
| `native_calls_total` | 4.00 (med 4.00, 4.00–4.00) | 4.00 (med 4.00, 4.00–4.00) [`+0.0%`] | 6.00 (med 6.00, 6.00–6.00) [`+50.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 8,466 (med 8,466, 8,466–8,466) | 3,597 (med 3,597, 3,597–3,597) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Task: `sqlalchemy_task2_session_state_machine`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 30,329 (med 30,329, 30,329–30,329) | 28,901 (med 28,901, 28,901–28,901) [`-4.7%`] | 37,837 (med 37,837, 37,837–37,837) [`+24.8%`] |
| `cache_read_tokens` | 70,267 (med 70,267, 70,267–70,267) | 76,295 (med 76,295, 76,295–76,295) [`+8.6%`] | 145,470 (med 145,470, 145,470–145,470) [`+107.0%`] |
| `cumulative_input` | 100,596 (med 100,596, 100,596–100,596) | 105,196 (med 105,196, 105,196–105,196) [`+4.6%`] | 183,307 (med 183,307, 183,307–183,307) [`+82.2%`] |
| `cache_hit_ratio` | 0.699 (med 0.699, 0.699–0.699) | 0.725 (med 0.725, 0.725–0.725) [`+3.7%`] | 0.794 (med 0.794, 0.794–0.794) [`+13.6%`] |
| `output_tokens` | 4,101 (med 4,101, 4,101–4,101) | 3,840 (med 3,840, 3,840–3,840) [`-6.4%`] | 4,167 (med 4,167, 4,167–4,167) [`+1.6%`] |
| `thinking_tokens` | 479 (med 479, 479–479) | 476 (med 476, 476–476) [`-0.6%`] | 963 (med 963, 963–963) [`+101.0%`] |
| `total_tokens` | 34,430 (med 34,430, 34,430–34,430) | 32,741 (med 32,741, 32,741–32,741) [`-4.9%`] | 42,004 (med 42,004, 42,004–42,004) [`+22.0%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 6.00 (med 6.00, 6.00–6.00) | 6.00 (med 6.00, 6.00–6.00) [`+0.0%`] | 9.00 (med 9.00, 9.00–9.00) [`+50.0%`] |
| `duration_seconds` | 29.66 (med 29.66, 29.66–29.66) | 23.92 (med 23.92, 23.92–23.92) [`-19.4%`] | 41.20 (med 41.20, 41.20–41.20) [`+38.9%`] |
| `native_calls_total` | 8.00 (med 8.00, 8.00–8.00) | 6.00 (med 6.00, 6.00–6.00) [`-25.0%`] | 9.00 (med 9.00, 9.00–9.00) [`+12.5%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 9,395 (med 9,395, 9,395–9,395) | 3,665 (med 3,665, 3,665–3,665) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (2/2 runs).
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `guided` regression on `cumulative_input`:** `+3.4%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `guided` regression on `cumulative_input`:** `+4.6%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `unguided` regression on `cumulative_input`:** `+82.2%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `unguided` slower on `duration_seconds`:** `+38.9%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `baseline` | 1 | `OK` | 33,496 | 45,778 | 79,274 | 7,660 | 4,120 | 1 | 32.8 | `run_command` | 4 | 0 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `guided` | 1 | `OK` | 25,809 | 56,133 | 81,942 | 5,856 | 2,694 | 1 | 31.9 | `locate_bug` | 4 | 1 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `unguided` | 1 | `OK` | 25,158 | 36,480 | 61,638 | 7,424 | 3,669 | 1 | 31.9 | `locate_bug` | 6 | 1 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `baseline` | 1 | `OK` | 30,329 | 70,267 | 100,596 | 4,101 | 479 | 1 | 29.7 | `run_command` | 8 | 0 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `guided` | 1 | `OK` | 28,901 | 76,295 | 105,196 | 3,840 | 476 | 1 | 23.9 | `locate_bug` | 6 | 1 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `unguided` | 1 | `OK` | 37,837 | 145,470 | 183,307 | 4,167 | 963 | 1 | 41.2 | `locate_bug` | 9 | 1 | 1.000 |
