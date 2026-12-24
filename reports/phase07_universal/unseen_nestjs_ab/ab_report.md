# Blind `nestjs/nest (unseen TypeScript)` Headless `agy` A/B Benchmark Report

- **Generated:** `2026-12-24T06:37:38.904321+00:00`
- **Model:** `gemini-helium-medium` (`--mode plan --output-format stream-json --no-server --disable-slash-commands`)
- **Target workspace:** `/home/loki/benchmarks/unseen_nestjs_nogit` (`.git` stripped: `True`)
- **OntoGraph commit / binary:** `4a4f972` / `/home/loki/Code/OntoGraph/.venv/bin/ontograph`
- **OntoGraph profile / wire / budget / rules:** `compact` / `markdown` / `deep` / rules=`True`
- **OntoGraph MCP schema overhead (deterministic):** `2,101 B`
- **Runs completed:** `12/12` (stopped on quota: `False`)
- **nestjs/nest (unseen TypeScript) cold index:** `16752.54 ms`, files=`2761`, nodes=`136626`, edges=`49944`, call_edges=`6594`, RSS=`298.6 MiB`, `torch_imported=False`

## Overall (Equal-Weighted Across Tasks)

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 41,772 (med 40,832, 34,430–50,991) | 46,977 (med 44,799, 36,692–61,618) [`+12.5%`] | 40,490 (med 39,926, 35,416–46,693) [`-3.1%`] |
| `cache_read_tokens` | 155,857 (med 155,004, 96,275–217,144) | 215,616 (med 210,282, 165,122–276,778) [`+38.3%`] | 165,062 (med 159,964, 130,852–209,467) [`+5.9%`] |
| `cumulative_input` | 197,628 (med 195,837, 130,705–268,135) | 262,593 (med 255,081, 201,814–338,396) [`+32.9%`] | 205,552 (med 199,890, 166,268–256,160) [`+4.0%`] |
| `cache_hit_ratio` | 0.782 (med 0.790, 0.737–0.810) | 0.821 (med 0.818, 0.813–0.833) [`+5.0%`] | 0.801 (med 0.800, 0.787–0.818) [`+2.4%`] |
| `output_tokens` | 6,536 (med 6,508, 5,956–7,175) | 6,536 (med 6,690, 5,889–6,876) [`+0.0%`] | 5,415 (med 5,320, 4,657–6,363) [`-17.1%`] |
| `thinking_tokens` | 2,247 (med 2,690, 757–2,850) | 1,874 (med 1,797, 1,392–2,508) [`-16.6%`] | 914 (med 898, 755–1,104) [`-59.3%`] |
| `total_tokens` | 48,308 (med 47,533, 40,386–57,780) | 53,514 (med 51,168, 43,224–68,494) [`+10.8%`] | 45,905 (med 44,736, 41,093–53,056) [`-5.0%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 8.25 (med 8.50, 6.00–10.00) | 11.00 (med 10.50, 10.00–13.00) [`+33.3%`] | 9.25 (med 9.50, 8.00–10.00) [`+12.1%`] |
| `duration_seconds` | 55.68 (med 53.44, 47.05–68.80) | 51.76 (med 51.77, 47.82–55.66) [`-7.0%`] | 46.27 (med 44.86, 41.28–54.09) [`-16.9%`] |
| `native_calls_total` | 16.75 (med 18.50, 10.00–20.00) | 10.00 (med 9.50, 4.00–17.00) [`-40.3%`] | 12.75 (med 12.50, 10.00–16.00) [`-23.9%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 10.75 (med 11.00, 4.00–17.00) | 2.25 (med 2.00, 2.00–3.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 25,692 (med 25,928, 18,295–32,615) | 15,976 (med 13,971, 11,118–24,842) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 4/4 | 4/4 | 4/4 |

## Task: `nestjs_task1_route_specificity_conflicts`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 47,612 (med 47,612, 44,234–50,991) | 55,609 (med 55,609, 49,600–61,618) [`+16.8%`] | 41,054 (med 41,054, 35,416–46,693) [`-13.8%`] |
| `cache_read_tokens` | 196,874 (med 196,874, 176,605–217,144) | 261,838 (med 261,838, 246,897–276,778) [`+33.0%`] | 170,160 (med 170,160, 130,852–209,467) [`-13.6%`] |
| `cumulative_input` | 244,487 (med 244,487, 220,839–268,135) | 317,446 (med 317,446, 296,497–338,396) [`+29.8%`] | 211,214 (med 211,214, 166,268–256,160) [`-13.6%`] |
| `cache_hit_ratio` | 0.805 (med 0.805, 0.800–0.810) | 0.825 (med 0.825, 0.818–0.833) [`+2.5%`] | 0.802 (med 0.802, 0.787–0.818) [`-0.4%`] |
| `output_tokens` | 6,982 (med 6,982, 6,789–7,175) | 6,382 (med 6,382, 5,889–6,876) [`-8.6%`] | 6,020 (med 6,020, 5,677–6,363) [`-13.8%`] |
| `thinking_tokens` | 1,725 (med 1,725, 757–2,693) | 1,950 (med 1,950, 1,392–2,508) [`+13.0%`] | 930 (med 930, 755–1,104) [`-46.1%`] |
| `total_tokens` | 54,594 (med 54,594, 51,409–57,780) | 61,992 (med 61,992, 55,489–68,494) [`+13.6%`] | 47,074 (med 47,074, 41,093–53,056) [`-13.8%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 9.00 (med 9.00, 8.00–10.00) | 12.00 (med 12.00, 11.00–13.00) [`+33.3%`] | 9.00 (med 9.00, 8.00–10.00) [`+0.0%`] |
| `duration_seconds` | 47.42 (med 47.42, 47.05–47.80) | 49.25 (med 49.25, 47.82–50.69) [`+3.9%`] | 47.69 (med 47.69, 41.28–54.09) [`+0.6%`] |
| `native_calls_total` | 19.50 (med 19.50, 19.00–20.00) | 15.50 (med 15.50, 14.00–17.00) [`-20.5%`] | 14.50 (med 14.50, 13.00–16.00) [`-25.6%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 5.50 (med 5.50, 4.00–7.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 20,136 (med 20,136, 18,295–21,977) | 12,968 (med 12,968, 11,118–14,819) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Task: `nestjs_task2_circular_dep_settlement`

| Metric | `baseline` | `guided` | `unguided` |
|---|---:|---:|---:|
| `input_tokens` | 35,930 (med 35,930, 34,430–37,431) | 38,345 (med 38,345, 36,692–39,998) [`+6.7%`] | 39,926 (med 39,926, 38,319–41,532) [`+11.1%`] |
| `cache_read_tokens` | 114,840 (med 114,840, 96,275–133,404) | 169,394 (med 169,394, 165,122–173,667) [`+47.5%`] | 159,964 (med 159,964, 158,917–161,011) [`+39.3%`] |
| `cumulative_input` | 150,770 (med 150,770, 130,705–170,835) | 207,740 (med 207,740, 201,814–213,665) [`+37.8%`] | 199,890 (med 199,890, 199,330–200,449) [`+32.6%`] |
| `cache_hit_ratio` | 0.759 (med 0.759, 0.737–0.781) | 0.816 (med 0.816, 0.813–0.818) [`+7.5%`] | 0.800 (med 0.800, 0.793–0.808) [`+5.4%`] |
| `output_tokens` | 6,091 (med 6,091, 5,956–6,226) | 6,690 (med 6,690, 6,532–6,849) [`+9.8%`] | 4,810 (med 4,810, 4,657–4,964) [`-21.0%`] |
| `thinking_tokens` | 2,769 (med 2,769, 2,688–2,850) | 1,797 (med 1,797, 1,730–1,864) [`-35.1%`] | 898 (med 898, 896–901) [`-67.5%`] |
| `total_tokens` | 42,022 (med 42,022, 40,386–43,657) | 45,036 (med 45,036, 43,224–46,847) [`+7.2%`] | 44,736 (med 44,736, 42,976–46,496) [`+6.5%`] |
| `num_turns` | 1.00 (med 1.00, 1.00–1.00) | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] | 1.00 (med 1.00, 1.00–1.00) [`+0.0%`] |
| `llm_steps` | 7.50 (med 7.50, 6.00–9.00) | 10.00 (med 10.00, 10.00–10.00) [`+33.3%`] | 9.50 (med 9.50, 9.00–10.00) [`+26.7%`] |
| `duration_seconds` | 63.94 (med 63.94, 59.08–68.80) | 54.26 (med 54.26, 52.85–55.66) [`-15.1%`] | 44.86 (med 44.86, 44.25–45.47) [`-29.8%`] |
| `native_calls_total` | 14.00 (med 14.00, 10.00–18.00) | 4.50 (med 4.50, 4.00–5.00) [`-67.9%`] | 11.00 (med 11.00, 10.00–12.00) [`-21.4%`] |
| `mcp_schema_reads` | 0.00 (med 0.00, 0.00–0.00) | 4.00 (med 4.00, 4.00–4.00) | 2.00 (med 2.00, 2.00–2.00) |
| `mcp_calls_total` | 0.00 (med 0.00, 0.00–0.00) | 16.00 (med 16.00, 15.00–17.00) | 2.50 (med 2.50, 2.00–3.00) |
| `mcp_payload_bytes` | 0.00 (med 0.00, 0.00–0.00) | 31,248 (med 31,248, 29,880–32,615) | 18,982 (med 18,982, 13,123–24,842) |
| `correctness_score` | 1.000 (med 1.000, 1.000–1.000) | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] | 1.000 (med 1.000, 1.000–1.000) [`+0.0%`] |
| `call_1_adoption_rate` | 0.0% | 100.0% | 100.0% |
| `runs_ok` | 2/2 | 2/2 | 2/2 |

## Honest Notes & Per-Run Breakdown

- **Unguided Call-1 OntoGraph adoption:** `100.0%` (4/4 runs).
- **`nestjs_task1_route_specificity_conflicts` / `guided` regression on `cumulative_input`:** `+29.8%` vs baseline.
- **`nestjs_task1_route_specificity_conflicts` / `guided` slower on `duration_seconds`:** `+3.9%` vs baseline.
- **`nestjs_task1_route_specificity_conflicts` / `unguided` slower on `duration_seconds`:** `+0.6%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `guided` regression on `cumulative_input`:** `+37.8%` vs baseline.
- **`nestjs_task2_circular_dep_settlement` / `unguided` regression on `cumulative_input`:** `+32.6%` vs baseline.

| Task | Arm | Rep | Status | Fresh In | Cached In | Cumul In | Output | Think | Turns | Sec | Call-1 | Native | MCP | Score |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `nestjs_task1_route_specificity_conflicts` | `baseline` | 1 | `OK` | 44,234 | 176,605 | 220,839 | 7,175 | 2,693 | 1 | 47.0 | `run_command` | 20 | 0 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `guided` | 1 | `OK` | 61,618 | 276,778 | 338,396 | 6,876 | 2,508 | 1 | 50.7 | `locate_bug` | 17 | 7 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `unguided` | 1 | `OK` | 46,693 | 209,467 | 256,160 | 6,363 | 755 | 1 | 54.1 | `locate_bug` | 16 | 2 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `baseline` | 1 | `OK` | 37,431 | 133,404 | 170,835 | 6,226 | 2,850 | 1 | 59.1 | `run_command` | 18 | 0 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `guided` | 1 | `OK` | 36,692 | 165,122 | 201,814 | 6,532 | 1,864 | 1 | 52.9 | `locate_bug` | 4 | 15 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `unguided` | 1 | `OK` | 41,532 | 158,917 | 200,449 | 4,964 | 896 | 1 | 45.5 | `locate_bug` | 12 | 2 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `baseline` | 2 | `OK` | 50,991 | 217,144 | 268,135 | 6,789 | 757 | 1 | 47.8 | `run_command` | 19 | 0 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `guided` | 2 | `OK` | 49,600 | 246,897 | 296,497 | 5,889 | 1,392 | 1 | 47.8 | `locate_bug` | 14 | 4 | 1.000 |
| `nestjs_task1_route_specificity_conflicts` | `unguided` | 2 | `OK` | 35,416 | 130,852 | 166,268 | 5,677 | 1,104 | 1 | 41.3 | `locate_bug` | 13 | 2 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `baseline` | 2 | `OK` | 34,430 | 96,275 | 130,705 | 5,956 | 2,688 | 1 | 68.8 | `run_command` | 10 | 0 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `guided` | 2 | `OK` | 39,998 | 173,667 | 213,665 | 6,849 | 1,730 | 1 | 55.7 | `locate_bug` | 5 | 17 | 1.000 |
| `nestjs_task2_circular_dep_settlement` | `unguided` | 2 | `OK` | 38,319 | 161,011 | 199,330 | 4,657 | 901 | 1 | 44.3 | `locate_bug` | 10 | 3 | 1.000 |
