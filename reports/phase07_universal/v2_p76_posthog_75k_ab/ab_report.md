# Blind `https://github.com/PostHog/posthog.git` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T08:01:35.560568+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/posthog_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `53cf37e` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `3/9` (stopped on quota: `False`)
- **https://github.com/PostHog/posthog.git cold index:** `912627.22 ms`, files=`73771`, nodes=`2908989`, edges=`1948860`, call_edges=`586508`, RSS=`3126.45 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 63,333 (med 63,333, 63,333–63,333) | 43,094 (med 43,094, 43,094–43,094) [`-32.0%`] | 18,372 (med 18,372, 18,372–18,372) [`-71.0%`] |
| `cache_read_tokens` | 193,654 (med 193,654, 193,654–193,654) | 96,372 (med 96,372, 96,372–96,372) [`-50.2%`] | 201,470 (med 201,470, 201,470–201,470) [`+4.0%`] |
| `cumulative_input` | 256,987 (med 256,987, 256,987–256,987) | 139,466 (med 139,466, 139,466–139,466) [`-45.7%`] | 219,842 (med 219,842, 219,842–219,842) [`-14.4%`] |
| `cache_hit_ratio` | 0.754 (med 0.754, 0.754–0.754) | 0.691 (med 0.691, 0.691–0.691) [`-8.4%`] | 0.916 (med 0.916, 0.916–0.916) [`+21.5%`] |
| `output_tokens` | 7,356 (med 7,356, 7,356–7,356) | 4,846 (med 4,846, 4,846–4,846) [`-34.1%`] | 5,291 (med 5,291, 5,291–5,291) [`-28.1%`] |
| `thinking_tokens` | 3,607 (med 3,607, 3,607–3,607) | 2,345 (med 2,345, 2,345–2,345) [`-35.0%`] | 2,626 (med 2,626, 2,626–2,626) [`-27.2%`] |
| `total_tokens` | 70,689 (med 70,689, 70,689–70,689) | 47,940 (med 47,940, 47,940–47,940) [`-32.2%`] | 23,663 (med 23,663, 23,663–23,663) [`-66.5%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 6.00 (med 6.00, 6.00–6.00) | 4.00 (med 4.00, 4.00–4.00) [`-33.3%`] | 6.00 (med 6.00, 6.00–6.00) [`+0.0%`] |
| `duration_seconds` | 42.63 (med 42.63, 42.63–42.63) | 29.12 (med 29.12, 29.12–29.12) [`-31.7%`] | 44.84 (med 44.84, 44.84–44.84) [`+5.2%`] |
| `native_calls_total` | 7.00 (med 7.00, 7.00–7.00) | 2.00 (med 2.00, 2.00–2.00) [`-71.4%`] | 4.00 (med 4.00, 4.00–4.00) [`-42.9%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 5,310 (med 5,310, 5,310–5,310) | 0.00 (med 0.00, 0.00–0.00) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 0.938 (med 0.938, 0.938–0.938) [`-6.2%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Task: `task1_python_backend`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 63,333 (med 63,333, 63,333–63,333) | 43,094 (med 43,094, 43,094–43,094) [`-32.0%`] | 18,372 (med 18,372, 18,372–18,372) [`-71.0%`] |
| `cache_read_tokens` | 193,654 (med 193,654, 193,654–193,654) | 96,372 (med 96,372, 96,372–96,372) [`-50.2%`] | 201,470 (med 201,470, 201,470–201,470) [`+4.0%`] |
| `cumulative_input` | 256,987 (med 256,987, 256,987–256,987) | 139,466 (med 139,466, 139,466–139,466) [`-45.7%`] | 219,842 (med 219,842, 219,842–219,842) [`-14.4%`] |
| `cache_hit_ratio` | 0.754 (med 0.754, 0.754–0.754) | 0.691 (med 0.691, 0.691–0.691) [`-8.4%`] | 0.916 (med 0.916, 0.916–0.916) [`+21.5%`] |
| `output_tokens` | 7,356 (med 7,356, 7,356–7,356) | 4,846 (med 4,846, 4,846–4,846) [`-34.1%`] | 5,291 (med 5,291, 5,291–5,291) [`-28.1%`] |
| `thinking_tokens` | 3,607 (med 3,607, 3,607–3,607) | 2,345 (med 2,345, 2,345–2,345) [`-35.0%`] | 2,626 (med 2,626, 2,626–2,626) [`-27.2%`] |
| `total_tokens` | 70,689 (med 70,689, 70,689–70,689) | 47,940 (med 47,940, 47,940–47,940) [`-32.2%`] | 23,663 (med 23,663, 23,663–23,663) [`-66.5%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 6.00 (med 6.00, 6.00–6.00) | 4.00 (med 4.00, 4.00–4.00) [`-33.3%`] | 6.00 (med 6.00, 6.00–6.00) [`+0.0%`] |
| `duration_seconds` | 42.63 (med 42.63, 42.63–42.63) | 29.12 (med 29.12, 29.12–29.12) [`-31.7%`] | 44.84 (med 44.84, 44.84–44.84) [`+5.2%`] |
| `native_calls_total` | 7.00 (med 7.00, 7.00–7.00) | 2.00 (med 2.00, 2.00–2.00) [`-71.4%`] | 4.00 (med 4.00, 4.00–4.00) [`-42.9%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 5,310 (med 5,310, 5,310–5,310) | 0.00 (med 0.00, 0.00–0.00) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 0.938 (med 0.938, 0.938–0.938) [`-6.2%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 1/1 | 1/1 | 1/1 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (1/1 runs).
- **`task1_python_backend` / `unguided` slower on `duration_seconds`:** `+5.2%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `task1_python_backend` | `baseline` | 1 | `OK` | 63,333 | 193,654 | 256,987 | 7,356 | 3,607 | 1 | 42.6 | `run_command` | 7 | 0 | 1.000 |
| `task1_python_backend` | `guided` | 1 | `OK` | 43,094 | 96,372 | 139,466 | 4,846 | 2,345 | 1 | 29.1 | `locate_bug` | 2 | 1 | 1.000 |
| `task1_python_backend` | `unguided` | 1 | `OK` | 18,372 | 201,470 | 219,842 | 5,291 | 2,626 | 1 | 44.8 | `locate_bug` | 4 | 1 | 0.938 |
