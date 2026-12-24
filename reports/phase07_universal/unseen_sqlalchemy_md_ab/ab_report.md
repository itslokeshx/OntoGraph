# Blind `sqlalchemy/sqlalchemy (unseen Python)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T07:24:41.217949+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_sqlalchemy_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `f3e631f` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `6/6` (stopped on quota: `False`)
- **sqlalchemy/sqlalchemy (unseen Python) cold index:** `22115.57 ms`, files=`697`, nodes=`134691`, edges=`64273`, call_edges=`13377`, RSS=`316.84 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 31,060 (med 31,060, 28,637–33,483) | 30,744 (med 30,744, 29,780–31,708) [`-1.0%`] | 42,213 (med 42,213, 30,241–54,185) [`+35.9%`] |
| `cache_read_tokens` | 53,494 (med 53,494, 45,791–61,198) | 90,622 (med 90,622, 78,217–103,026) [`+69.4%`] | 86,381 (med 86,381, 77,664–95,098) [`+61.5%`] |
| `cumulative_input` | 84,554 (med 84,554, 79,274–89,835) | 121,366 (med 121,366, 107,997–134,734) [`+43.5%`] | 128,594 (med 128,594, 107,905–149,283) [`+52.1%`] |
| `cache_hit_ratio` | 0.629 (med 0.629, 0.578–0.681) | 0.744 (med 0.745, 0.724–0.765) [`+18.3%`] | 0.678 (med 0.678, 0.637–0.720) [`+7.8%`] |
| `output_tokens` | 5,546 (med 5,546, 3,645–7,447) | 6,408 (med 6,408, 5,091–7,724) [`+15.5%`] | 6,454 (med 6,454, 4,388–8,520) [`+16.4%`] |
| `thinking_tokens` | 2,238 (med 2,238, 530–3,945) | 2,403 (med 2,403, 1,434–3,372) [`+7.4%`] | 2,866 (med 2,866, 1,228–4,504) [`+28.1%`] |
| `total_tokens` | 36,606 (med 36,606, 32,282–40,930) | 37,152 (med 37,152, 36,799–37,504) [`+1.5%`] | 48,667 (med 48,667, 34,629–62,705) [`+33.0%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 4.50 (med 4.50, 4.00–5.00) | 7.00 (med 7.00, 6.00–8.00) [`+55.6%`] | 7.00 (med 7.00, 6.00–8.00) [`+55.6%`] |
| `duration_seconds` | 27.03 (med 27.03, 21.40–32.66) | 42.21 (med 42.21, 39.58–44.84) [`+56.2%`] | 40.86 (med 40.86, 30.02–51.69) [`+51.2%`] |
| `native_calls_total` | 6.00 (med 6.00, 4.00–8.00) | 9.50 (med 9.50, 8.00–11.00) [`+58.3%`] | 8.00 (med 8.00, 5.00–11.00) [`+33.3%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 2.00 (med 2.00, 1.00–3.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 9,999 (med 9,999, 7,428–12,570) | 6,382 (med 6,382, 4,145–8,620) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Task: `sqlalchemy_task1_queuepool_overflow_invalidation`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 33,483 (med 33,483, 33,483–33,483) | 29,780 (med 29,780, 29,780–29,780) [`-11.1%`] | 54,185 (med 54,185, 54,185–54,185) [`+61.8%`] |
| `cache_read_tokens` | 45,791 (med 45,791, 45,791–45,791) | 78,217 (med 78,217, 78,217–78,217) [`+70.8%`] | 95,098 (med 95,098, 95,098–95,098) [`+107.7%`] |
| `cumulative_input` | 79,274 (med 79,274, 79,274–79,274) | 107,997 (med 107,997, 107,997–107,997) [`+36.2%`] | 149,283 (med 149,283, 149,283–149,283) [`+88.3%`] |
| `cache_hit_ratio` | 0.578 (med 0.578, 0.578–0.578) | 0.724 (med 0.724, 0.724–0.724) [`+25.3%`] | 0.637 (med 0.637, 0.637–0.637) [`+10.2%`] |
| `output_tokens` | 7,447 (med 7,447, 7,447–7,447) | 7,724 (med 7,724, 7,724–7,724) [`+3.7%`] | 8,520 (med 8,520, 8,520–8,520) [`+14.4%`] |
| `thinking_tokens` | 3,945 (med 3,945, 3,945–3,945) | 3,372 (med 3,372, 3,372–3,372) [`-14.5%`] | 4,504 (med 4,504, 4,504–4,504) [`+14.2%`] |
| `total_tokens` | 40,930 (med 40,930, 40,930–40,930) | 37,504 (med 37,504, 37,504–37,504) [`-8.4%`] | 62,705 (med 62,705, 62,705–62,705) [`+53.2%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 4.00 (med 4.00, 4.00–4.00) | 6.00 (med 6.00, 6.00–6.00) [`+50.0%`] | 8.00 (med 8.00, 8.00–8.00) [`+100.0%`] |
| `duration_seconds` | 32.66 (med 32.66, 32.66–32.66) | 44.84 (med 44.84, 44.84–44.84) [`+37.3%`] | 51.69 (med 51.69, 51.69–51.69) [`+58.3%`] |
| `native_calls_total` | 4.00 (med 4.00, 4.00–4.00) | 11.00 (med 11.00, 11.00–11.00) [`+175.0%`] | 11.00 (med 11.00, 11.00–11.00) [`+175.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 7,428 (med 7,428, 7,428–7,428) | 8,620 (med 8,620, 8,620–8,620) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Task: `sqlalchemy_task2_session_state_machine`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 28,637 (med 28,637, 28,637–28,637) | 31,708 (med 31,708, 31,708–31,708) [`+10.7%`] | 30,241 (med 30,241, 30,241–30,241) [`+5.6%`] |
| `cache_read_tokens` | 61,198 (med 61,198, 61,198–61,198) | 103,026 (med 103,026, 103,026–103,026) [`+68.3%`] | 77,664 (med 77,664, 77,664–77,664) [`+26.9%`] |
| `cumulative_input` | 89,835 (med 89,835, 89,835–89,835) | 134,734 (med 134,734, 134,734–134,734) [`+50.0%`] | 107,905 (med 107,905, 107,905–107,905) [`+20.1%`] |
| `cache_hit_ratio` | 0.681 (med 0.681, 0.681–0.681) | 0.765 (med 0.765, 0.765–0.765) [`+12.3%`] | 0.720 (med 0.720, 0.720–0.720) [`+5.7%`] |
| `output_tokens` | 3,645 (med 3,645, 3,645–3,645) | 5,091 (med 5,091, 5,091–5,091) [`+39.7%`] | 4,388 (med 4,388, 4,388–4,388) [`+20.4%`] |
| `thinking_tokens` | 530 (med 530, 530–530) | 1,434 (med 1,434, 1,434–1,434) [`+170.6%`] | 1,228 (med 1,228, 1,228–1,228) [`+131.7%`] |
| `total_tokens` | 32,282 (med 32,282, 32,282–32,282) | 36,799 (med 36,799, 36,799–36,799) [`+14.0%`] | 34,629 (med 34,629, 34,629–34,629) [`+7.3%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 5.00 (med 5.00, 5.00–5.00) | 8.00 (med 8.00, 8.00–8.00) [`+60.0%`] | 6.00 (med 6.00, 6.00–6.00) [`+20.0%`] |
| `duration_seconds` | 21.40 (med 21.40, 21.40–21.40) | 39.58 (med 39.58, 39.58–39.58) [`+85.0%`] | 30.02 (med 30.02, 30.02–30.02) [`+40.3%`] |
| `native_calls_total` | 8.00 (med 8.00, 8.00–8.00) | 8.00 (med 8.00, 8.00–8.00) [`+0.0%`] | 5.00 (med 5.00, 5.00–5.00) [`-37.5%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 3.00 (med 3.00, 3.00–3.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 12,570 (med 12,570, 12,570–12,570) | 4,145 (med 4,145, 4,145–4,145) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (2/2 runs).
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `guided` regression on `cumulative_input`:** `+36.2%` vs baseline.
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `guided` slower on `duration_seconds`:** `+37.3%` vs baseline.
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `unguided` regression on `cumulative_input`:** `+88.3%` vs baseline.
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `unguided` slower on `duration_seconds`:** `+58.3%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `guided` regression on `cumulative_input`:** `+50.0%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `guided` slower on `duration_seconds`:** `+85.0%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `unguided` regression on `cumulative_input`:** `+20.1%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `unguided` slower on `duration_seconds`:** `+40.3%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `baseline` | 1 | `OK` | 33,483 | 45,791 | 79,274 | 7,447 | 3,945 | 1 | 32.7 | `run_command` | 4 | 0 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `guided` | 1 | `OK` | 29,780 | 78,217 | 107,997 | 7,724 | 3,372 | 1 | 44.8 | `locate_bug` | 11 | 1 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `unguided` | 1 | `OK` | 54,185 | 95,098 | 149,283 | 8,520 | 4,504 | 1 | 51.7 | `locate_bug` | 11 | 1 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `baseline` | 1 | `OK` | 28,637 | 61,198 | 89,835 | 3,645 | 530 | 1 | 21.4 | `run_command` | 8 | 0 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `guided` | 1 | `OK` | 31,708 | 103,026 | 134,734 | 5,091 | 1,434 | 1 | 39.6 | `locate_bug` | 8 | 3 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `unguided` | 1 | `OK` | 30,241 | 77,664 | 107,905 | 4,388 | 1,228 | 1 | 30.0 | `locate_bug` | 5 | 1 | 1.000 |
