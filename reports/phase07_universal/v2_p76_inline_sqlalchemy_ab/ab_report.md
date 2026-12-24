# Blind `sqlalchemy/sqlalchemy (unseen Python)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T08:04:30.467679+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_sqlalchemy_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `bed55b4` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `1/6` (stopped on quota: `False`)
- **sqlalchemy/sqlalchemy (unseen Python) cold index:** `22115.57 ms`, files=`697`, nodes=`134691`, edges=`64273`, call_edges=`13377`, RSS=`316.84 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 33,496 (med 33,496, 33,496–33,496) | — | — |
| `cache_read_tokens` | 45,778 (med 45,778, 45,778–45,778) | — | — |
| `cumulative_input` | 79,274 (med 79,274, 79,274–79,274) | — | — |
| `cache_hit_ratio` | 0.578 (med 0.578, 0.578–0.578) | — | — |
| `output_tokens` | 7,660 (med 7,660, 7,660–7,660) | — | — |
| `thinking_tokens` | 4,120 (med 4,120, 4,120–4,120) | — | — |
| `total_tokens` | 41,156 (med 41,156, 41,156–41,156) | — | — |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | — | — |
| `llm_steps` | 4.00 (med 4.00, 4.00–4.00) | — | — |
| `duration_seconds` | 32.76 (med 32.76, 32.76–32.76) | — | — |
| `native_calls_total` | 4.00 (med 4.00, 4.00–4.00) | — | — |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | — | — |
| `call_1_adoption_rate` | 0.0% | — | — |
| `runs_ok` | 1/1 | 0/0 | 0/0 |

## Task: `sqlalchemy_task1_queuepool_overflow_invalidation`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 33,496 (med 33,496, 33,496–33,496) | — | — |
| `cache_read_tokens` | 45,778 (med 45,778, 45,778–45,778) | — | — |
| `cumulative_input` | 79,274 (med 79,274, 79,274–79,274) | — | — |
| `cache_hit_ratio` | 0.578 (med 0.578, 0.578–0.578) | — | — |
| `output_tokens` | 7,660 (med 7,660, 7,660–7,660) | — | — |
| `thinking_tokens` | 4,120 (med 4,120, 4,120–4,120) | — | — |
| `total_tokens` | 41,156 (med 41,156, 41,156–41,156) | — | — |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | — | — |
| `llm_steps` | 4.00 (med 4.00, 4.00–4.00) | — | — |
| `duration_seconds` | 32.76 (med 32.76, 32.76–32.76) | — | — |
| `native_calls_total` | 4.00 (med 4.00, 4.00–4.00) | — | — |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | — | — |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | — | — |
| `call_1_adoption_rate` | 0.0% | — | — |
| `runs_ok` | 1/1 | 0/0 | 0/0 |

## Honest Notes & Per-Run Breakdown


| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `sqlalchemy_task1_queuepool_overflow_invalidation` | `baseline` | 1 | `OK` | 33,496 | 45,778 | 79,274 | 7,660 | 4,120 | 1 | 32.8 | `run_command` | 4 | 0 | 1.000 |
