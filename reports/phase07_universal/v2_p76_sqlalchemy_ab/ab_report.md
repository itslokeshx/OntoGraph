# Blind `sqlalchemy/sqlalchemy (unseen Python)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T07:54:19.953511+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_sqlalchemy_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `53cf37e` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `6/6` (stopped on quota: `False`)
- **sqlalchemy/sqlalchemy (unseen Python) cold index:** `22115.57 ms`, files=`697`, nodes=`134691`, edges=`64273`, call_edges=`13377`, RSS=`316.84 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 29,727 (med 29,727, 26,263–33,191) | 34,989 (med 34,989, 30,928–39,050) [`+17.7%`] | 28,292 (med 28,292, 26,423–30,161) [`-4.8%`] |
| `cache_read_tokens` | 63,809 (med 63,809, 63,360–64,258) | 106,358 (med 106,358, 71,431–141,284) [`+66.7%`] | 64,102 (med 64,102, 57,016–71,189) [`+0.5%`] |
| `cumulative_input` | 93,536 (med 93,536, 89,623–97,449) | 141,346 (med 141,346, 102,359–180,334) [`+51.1%`] | 92,394 (med 92,394, 83,439–101,350) [`-1.2%`] |
| `cache_hit_ratio` | 0.683 (med 0.683, 0.659–0.707) | 0.740 (med 0.741, 0.698–0.783) [`+8.3%`] | 0.693 (med 0.693, 0.683–0.702) [`+1.5%`] |
| `output_tokens` | 5,704 (med 5,704, 4,771–6,637) | 6,415 (med 6,415, 5,294–7,536) [`+12.5%`] | 4,578 (med 4,578, 4,207–4,950) [`-19.7%`] |
| `thinking_tokens` | 2,304 (med 2,304, 1,298–3,310) | 2,303 (med 2,303, 753–3,853) [`-0.0%`] | 838 (med 838, 797–879) [`-63.6%`] |
| `total_tokens` | 35,431 (med 35,431, 31,034–39,828) | 41,404 (med 41,404, 36,222–46,586) [`+16.9%`] | 32,870 (med 32,870, 31,373–34,368) [`-7.2%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 4.50 (med 4.50, 4.00–5.00) | 7.50 (med 7.50, 6.00–9.00) [`+66.7%`] | 5.50 (med 5.50, 5.00–6.00) [`+22.2%`] |
| `duration_seconds` | 33.08 (med 33.08, 26.43–39.74) | 41.45 (med 41.45, 33.24–49.66) [`+25.3%`] | 29.03 (med 29.03, 25.94–32.11) [`-12.3%`] |
| `native_calls_total` | 5.00 (med 5.00, 4.00–6.00) | 9.50 (med 9.50, 6.00–13.00) [`+90.0%`] | 7.00 (med 7.00, 6.00–8.00) [`+40.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 0.00 (med 0.00, 0.00–0.00) | 5,102 (med 5,102, 0–10,204) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Task: `sqlalchemy_task1_queuepool_overflow_invalidation`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 33,191 (med 33,191, 33,191–33,191) | 30,928 (med 30,928, 30,928–30,928) [`-6.8%`] | 26,423 (med 26,423, 26,423–26,423) [`-20.4%`] |
| `cache_read_tokens` | 64,258 (med 64,258, 64,258–64,258) | 71,431 (med 71,431, 71,431–71,431) [`+11.2%`] | 57,016 (med 57,016, 57,016–57,016) [`-11.3%`] |
| `cumulative_input` | 97,449 (med 97,449, 97,449–97,449) | 102,359 (med 102,359, 102,359–102,359) [`+5.0%`] | 83,439 (med 83,439, 83,439–83,439) [`-14.4%`] |
| `cache_hit_ratio` | 0.659 (med 0.659, 0.659–0.659) | 0.698 (med 0.698, 0.698–0.698) [`+5.9%`] | 0.683 (med 0.683, 0.683–0.683) [`+3.6%`] |
| `output_tokens` | 6,637 (med 6,637, 6,637–6,637) | 5,294 (med 5,294, 5,294–5,294) [`-20.2%`] | 4,950 (med 4,950, 4,950–4,950) [`-25.4%`] |
| `thinking_tokens` | 3,310 (med 3,310, 3,310–3,310) | 753 (med 753, 753–753) [`-77.2%`] | 879 (med 879, 879–879) [`-73.4%`] |
| `total_tokens` | 39,828 (med 39,828, 39,828–39,828) | 36,222 (med 36,222, 36,222–36,222) [`-9.1%`] | 31,373 (med 31,373, 31,373–31,373) [`-21.2%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 4.00 (med 4.00, 4.00–4.00) | 6.00 (med 6.00, 6.00–6.00) [`+50.0%`] | 5.00 (med 5.00, 5.00–5.00) [`+25.0%`] |
| `duration_seconds` | 39.74 (med 39.74, 39.74–39.74) | 33.24 (med 33.24, 33.24–33.24) [`-16.4%`] | 25.94 (med 25.94, 25.94–25.94) [`-34.7%`] |
| `native_calls_total` | 4.00 (med 4.00, 4.00–4.00) | 6.00 (med 6.00, 6.00–6.00) [`+50.0%`] | 8.00 (med 8.00, 8.00–8.00) [`+100.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 0.00 (med 0.00, 0.00–0.00) | 10,204 (med 10,204, 10,204–10,204) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Task: `sqlalchemy_task2_session_state_machine`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 26,263 (med 26,263, 26,263–26,263) | 39,050 (med 39,050, 39,050–39,050) [`+48.7%`] | 30,161 (med 30,161, 30,161–30,161) [`+14.8%`] |
| `cache_read_tokens` | 63,360 (med 63,360, 63,360–63,360) | 141,284 (med 141,284, 141,284–141,284) [`+123.0%`] | 71,189 (med 71,189, 71,189–71,189) [`+12.4%`] |
| `cumulative_input` | 89,623 (med 89,623, 89,623–89,623) | 180,334 (med 180,334, 180,334–180,334) [`+101.2%`] | 101,350 (med 101,350, 101,350–101,350) [`+13.1%`] |
| `cache_hit_ratio` | 0.707 (med 0.707, 0.707–0.707) | 0.783 (med 0.783, 0.783–0.783) [`+10.8%`] | 0.702 (med 0.702, 0.702–0.702) [`-0.7%`] |
| `output_tokens` | 4,771 (med 4,771, 4,771–4,771) | 7,536 (med 7,536, 7,536–7,536) [`+58.0%`] | 4,207 (med 4,207, 4,207–4,207) [`-11.8%`] |
| `thinking_tokens` | 1,298 (med 1,298, 1,298–1,298) | 3,853 (med 3,853, 3,853–3,853) [`+196.8%`] | 797 (med 797, 797–797) [`-38.6%`] |
| `total_tokens` | 31,034 (med 31,034, 31,034–31,034) | 46,586 (med 46,586, 46,586–46,586) [`+50.1%`] | 34,368 (med 34,368, 34,368–34,368) [`+10.7%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 5.00 (med 5.00, 5.00–5.00) | 9.00 (med 9.00, 9.00–9.00) [`+80.0%`] | 6.00 (med 6.00, 6.00–6.00) [`+20.0%`] |
| `duration_seconds` | 26.43 (med 26.43, 26.43–26.43) | 49.66 (med 49.66, 49.66–49.66) [`+87.9%`] | 32.11 (med 32.11, 32.11–32.11) [`+21.5%`] |
| `native_calls_total` | 6.00 (med 6.00, 6.00–6.00) | 13.00 (med 13.00, 13.00–13.00) [`+116.7%`] | 6.00 (med 6.00, 6.00–6.00) [`+0.0%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 0.00 (med 0.00, 0.00–0.00) | 0.00 (med 0.00, 0.00–0.00) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (2/2 runs).
- **`sqlalchemy_task1_queuepool_overflow_invalidation` / `guided` regression on `cumulative_input`:** `+5.0%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `guided` regression on `cumulative_input`:** `+101.2%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `guided` slower on `duration_seconds`:** `+87.9%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `unguided` regression on `cumulative_input`:** `+13.1%` vs baseline.
- **`sqlalchemy_task2_session_state_machine` / `unguided` slower on `duration_seconds`:** `+21.5%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `baseline` | 1 | `OK` | 33,191 | 64,258 | 97,449 | 6,637 | 3,310 | 1 | 39.7 | `read_file` | 4 | 0 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `guided` | 1 | `OK` | 30,928 | 71,431 | 102,359 | 5,294 | 753 | 1 | 33.2 | `locate_bug` | 6 | 1 | 1.000 |
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `unguided` | 1 | `OK` | 26,423 | 57,016 | 83,439 | 4,950 | 879 | 1 | 25.9 | `locate_bug` | 8 | 1 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `baseline` | 1 | `OK` | 26,263 | 63,360 | 89,623 | 4,771 | 1,298 | 1 | 26.4 | `run_command` | 6 | 0 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `guided` | 1 | `OK` | 39,050 | 141,284 | 180,334 | 7,536 | 3,853 | 1 | 49.7 | `locate_bug` | 13 | 1 | 1.000 |
| `sqlalchemy_task2_session_state_machine` | `unguided` | 1 | `OK` | 30,161 | 71,189 | 101,350 | 4,207 | 797 | 1 | 32.1 | `locate_bug` | 6 | 1 | 1.000 |
