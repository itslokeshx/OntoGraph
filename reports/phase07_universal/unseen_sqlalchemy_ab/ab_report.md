# Blind `sqlalchemy/sqlalchemy (unseen Python)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T06:53:47.499870+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_sqlalchemy_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `4a4f972` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `12/12` (stopped on quota: `False`)
- **sqlalchemy/sqlalchemy (unseen Python) cold index:** `22115.57 ms`, files=`697`, nodes=`134691`, edges=`64273`, call_edges=`13377`, RSS=`316.84 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 30,338 (med 30,680, 26,501–33,494) | 37,821 (med 35,434, 32,391–48,025) [`+24.7%`] | 33,673 (med 33,842, 31,699–35,308) [`+11.0%`] |
| `cache_read_tokens` | 40,071 (med 44,060, 21,561–50,605) | 148,211 (med 121,954, 91,043–257,891) [`+269.9%`] | 95,856 (med 94,202, 77,925–117,094) [`+139.2%`] |
| `cumulative_input` | 70,410 (med 73,688, 55,017–79,247) | 186,032 (med 157,388, 123,434–305,916) [`+164.2%`] | 129,529 (med 126,908, 111,897–152,402) [`+84.0%`] |
| `cache_hit_ratio` | 0.557 (med 0.596, 0.392–0.645) | 0.782 (med 0.775, 0.738–0.843) [`+40.4%`] | 0.737 (med 0.742, 0.696–0.768) [`+32.3%`] |
| `output_tokens` | 5,492 (med 5,552, 3,489–7,373) | 6,484 (med 5,661, 3,744–10,870) [`+18.1%`] | 5,819 (med 5,818, 4,382–7,260) [`+6.0%`] |
| `thinking_tokens` | 2,193 (med 2,181, 406–4,003) | 1,895 (med 952, 553–5,124) [`-13.6%`] | 1,986 (med 1,952, 776–3,266) [`-9.4%`] |
| `total_tokens` | 35,830 (med 36,094, 30,266–40,867) | 44,305 (med 41,095, 36,135–58,895) [`+23.6%`] | 39,492 (med 39,182, 38,374–41,232) [`+10.2%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 4.00 (med 4.00, 3.00–5.00) | 9.00 (med 8.00, 7.00–13.00) [`+125.0%`] | 7.00 (med 7.00, 6.00–8.00) [`+75.0%`] |
| `duration_seconds` | 42.89 (med 37.35, 24.95–71.89) | 54.43 (med 45.73, 34.43–91.84) [`+26.9%`] | 45.06 (med 44.01, 41.66–50.55) [`+5.1%`] |
| `native_calls_total` | 4.75 (med 4.50, 4.00–6.00) | 4.00 (med 4.00, 2.00–6.00) [`-15.8%`] | 6.00 (med 5.50, 5.00–8.00) [`+26.3%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.25 (med 2.00, 2.00–3.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 11.00 (med 10.50, 2.00–21.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 27,516 (med 28,270, 8,035–45,488) | 8,207 (med 7,398, 6,547–11,485) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 4/4 | 4/4 | 4/4 |

## Task: `sqlalchemy_task1_queuepool_overflow_invalidation`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 33,475 (med 33,475, 33,456–33,494) | 42,750 (med 42,750, 37,474–48,025) [`+27.7%`] | 32,836 (med 32,836, 31,699–33,972) [`-1.9%`] |
| `cache_read_tokens` | 33,657 (med 33,657, 21,561–45,753) | 192,728 (med 192,728, 127,565–257,891) [`+472.6%`] | 86,045 (med 86,045, 77,925–94,165) [`+155.7%`] |
| `cumulative_input` | 67,132 (med 67,132, 55,017–79,247) | 235,478 (med 235,478, 165,039–305,916) [`+250.8%`] | 118,880 (med 118,880, 111,897–125,864) [`+77.1%`] |
| `cache_hit_ratio` | 0.485 (med 0.485, 0.392–0.577) | 0.808 (med 0.808, 0.773–0.843) [`+66.6%`] | 0.722 (med 0.722, 0.696–0.748) [`+48.9%`] |
| `output_tokens` | 7,356 (med 7,356, 7,340–7,373) | 8,703 (med 8,703, 6,536–10,870) [`+18.3%`] | 7,117 (med 7,117, 6,974–7,260) [`-3.3%`] |
| `thinking_tokens` | 3,966 (med 3,966, 3,928–4,003) | 2,870 (med 2,870, 615–5,124) [`-27.6%`] | 3,185 (med 3,185, 3,104–3,266) [`-19.7%`] |
| `total_tokens` | 40,832 (med 40,832, 40,796–40,867) | 51,452 (med 51,452, 44,010–58,895) [`+26.0%`] | 39,952 (med 39,952, 38,673–41,232) [`-2.1%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 3.50 (med 3.50, 3.00–4.00) | 10.50 (med 10.50, 8.00–13.00) [`+200.0%`] | 6.50 (med 6.50, 6.00–7.00) [`+85.7%`] |
| `duration_seconds` | 37.35 (med 37.35, 35.81–38.90) | 69.19 (med 69.19, 46.54–91.84) [`+85.2%`] | 44.01 (med 44.01, 43.74–44.28) [`+17.8%`] |
| `native_calls_total` | 4.00 (med 4.00, 4.00–4.00) | 3.00 (med 3.00, 2.00–4.00) [`-25.0%`] | 7.00 (med 7.00, 6.00–8.00) [`+75.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.50 (med 2.50, 2.00–3.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 19.50 (med 19.50, 18.00–21.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 44,772 (med 44,772, 44,056–45,488) | 9,016 (med 9,016, 6,547–11,485) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Task: `sqlalchemy_task2_session_state_machine`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 27,202 (med 27,202, 26,501–27,903) | 32,892 (med 32,892, 32,391–33,394) [`+20.9%`] | 34,510 (med 34,510, 33,713–35,308) [`+26.9%`] |
| `cache_read_tokens` | 46,486 (med 46,486, 42,366–50,605) | 103,694 (med 103,694, 91,043–116,344) [`+123.1%`] | 105,666 (med 105,666, 94,239–117,094) [`+127.3%`] |
| `cumulative_input` | 73,688 (med 73,688, 68,867–78,508) | 136,586 (med 136,586, 123,434–149,738) [`+85.4%`] | 140,177 (med 140,177, 127,952–152,402) [`+90.2%`] |
| `cache_hit_ratio` | 0.630 (med 0.630, 0.615–0.645) | 0.757 (med 0.757, 0.738–0.777) [`+20.2%`] | 0.752 (med 0.752, 0.737–0.768) [`+19.4%`] |
| `output_tokens` | 3,627 (med 3,627, 3,489–3,765) | 4,265 (med 4,265, 3,744–4,786) [`+17.6%`] | 4,522 (med 4,522, 4,382–4,661) [`+24.7%`] |
| `thinking_tokens` | 420 (med 420, 406–434) | 920 (med 920, 553–1,288) [`+119.2%`] | 788 (med 788, 776–799) [`+87.5%`] |
| `total_tokens` | 30,829 (med 30,829, 30,266–31,392) | 37,158 (med 37,158, 36,135–38,180) [`+20.5%`] | 39,032 (med 39,032, 38,374–39,690) [`+26.6%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 4.50 (med 4.50, 4.00–5.00) | 7.50 (med 7.50, 7.00–8.00) [`+66.7%`] | 7.50 (med 7.50, 7.00–8.00) [`+66.7%`] |
| `duration_seconds` | 48.42 (med 48.42, 24.95–71.89) | 39.67 (med 39.67, 34.43–44.92) [`-18.1%`] | 46.11 (med 46.11, 41.66–50.55) [`-4.8%`] |
| `native_calls_total` | 5.50 (med 5.50, 5.00–6.00) | 5.00 (med 5.00, 4.00–6.00) [`-9.1%`] | 5.00 (med 5.00, 5.00–5.00) [`-9.1%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 2.50 (med 2.50, 2.00–3.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 10,260 (med 10,260, 8,035–12,484) | 7,398 (med 7,398, 7,313–7,482) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (4/4 runs).
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `guided` regression on `cumulative_input`:** `+250.8%` vs baseline.
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `guided` slower on `duration_seconds`:** `+85.2%` vs baseline.
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `unguided` regression on `cumulative_input`:** `+77.1%` vs baseline.
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `unguided` slower on `duration_seconds`:** `+17.8%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `guided` regression on `cumulative_input`:** `+85.4%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `unguided` regression on `cumulative_input`:** `+90.2%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `baseline` | 1 | `OK` | 33,456 | 21,561 | 55,017 | 7,340 | 4,003 | 1 | 35.8 | `run_command` | 4 | 0 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `guided` | 1 | `OK` | 48,025 | 257,891 | 305,916 | 10,870 | 5,124 | 1 | 91.8 | `locate_bug` | 4 | 21 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `unguided` | 1 | `OK` | 31,699 | 94,165 | 125,864 | 6,974 | 3,104 | 1 | 43.7 | `locate_bug` | 8 | 2 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `baseline` | 1 | `OK` | 26,501 | 42,366 | 68,867 | 3,765 | 434 | 1 | 71.9 | `run_command` | 5 | 0 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `guided` | 1 | `OK` | 33,394 | 116,344 | 149,738 | 4,786 | 1,288 | 1 | 44.9 | `locate_bug` | 6 | 3 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `unguided` | 1 | `OK` | 35,308 | 117,094 | 152,402 | 4,382 | 776 | 1 | 50.6 | `locate_bug` | 5 | 2 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `baseline` | 2 | `OK` | 33,494 | 45,753 | 79,247 | 7,373 | 3,928 | 1 | 38.9 | `run_command` | 4 | 0 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `guided` | 2 | `OK` | 37,474 | 127,565 | 165,039 | 6,536 | 615 | 1 | 46.5 | `locate_bug` | 2 | 18 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `unguided` | 2 | `OK` | 33,972 | 77,925 | 111,897 | 7,260 | 3,266 | 1 | 44.3 | `locate_bug` | 6 | 2 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `baseline` | 2 | `OK` | 27,903 | 50,605 | 78,508 | 3,489 | 406 | 1 | 25.0 | `run_command` | 6 | 0 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `guided` | 2 | `OK` | 32,391 | 91,043 | 123,434 | 3,744 | 553 | 1 | 34.4 | `locate_bug` | 4 | 2 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `unguided` | 2 | `OK` | 33,713 | 94,239 | 127,952 | 4,661 | 799 | 1 | 41.7 | `locate_bug` | 5 | 2 | 1.000 |
