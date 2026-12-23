# Phase 5E Acceptance Report: End-to-End Coding-Agent Evaluation Harness and Pilot

Verdict: **`PASS_WITH_WARNINGS`** (harness, pre-registered 90-session protocol, isolation guards, unit tests, and 7-session live pilot/diagnostic verified; full-scale 90-session evaluation **not** launched pending explicit approval).

Branch: `phase5` (base commit `8d14292849d4b6c25532b135e18c6ab04100c861`)
Model: `opencode/deepseek-v4.1-flash-free` via OpenCode `v2.6.6` (`--standalone --archived --agent plan --auto --format json`)
Date: `2026-12-23`

## 1. Existing Implementation Inspected

- Reused `ontograph.api.get_index_status` and `ontograph.config.workspace_id_for` for snapshot capture and workspace identity.
- Reused OpenCode v2 `tools.ontograph.*(...)` Code Mode parsing conventions from [replay_phase05a_mcp.py](file:///home/loki/Code/OntoGraph/scripts/replay_phase05a_mcp.py).
- Verified existing repository cache states:
  - `aegis-cloud` (`165,000` files): `ready=True`, `snap=gen:1:ca4a980271bb`, `freshness=verified`, pre-existing `aegis-cloud/opencode.json` present.
  - `nexus-commerce` (`170,000` files): `ready=True`, `snap=gen:1:1f2795d3308a`, `freshness=verified`.
  - `titan-polyglot` (`165,000` files): not yet indexed (`cache` absent).
  - `OntoGraph` (`584` admitted files, `8d14292`): `ready=True`, `snap=gen:2:0669138ef9a0`, `freshness=verified`, pre-existing `OntoGraph/opencode.json` present.
  - `SoulSync` (`319` non-ignored files, `47c9047`): not yet indexed (`cache` absent).
- Verified OpenCode `v2.6.6` runtime behavior:
  - `OPENCODE_CONFIG_DIR` alone overrides `~/.config/opencode/opencode.jsonc`, **but project-level `<repo>/opencode.json` still loads** unless `OPENCODE_DISABLE_PROJECT_CONFIG=1` is set.
  - Built-in `--agent plan` denies `edit` on `*` while permitting read/search/MCP tools, guaranteeing read-only evaluation without mutating repositories.
  - `opencode mcp list --standalone` only reports connected runtime servers; `opencode debug config --standalone` is required to pre-flight verify configured MCP servers.
- Did **not** read `/home/loki/Desktop/testing/ontograph_500k_suite/ground_truth_manifest.json`, held-out Phase 3 labels, or frozen Phase 3 reports.

## 2. Problems Reproduced and Evidence

1. **OpenCode v2.6.6 baseline contamination hazard:** `aegis-cloud/opencode.json` and `~/.config/opencode/opencode.jsonc` both register `ontograph`. Without `OPENCODE_DISABLE_PROJECT_CONFIG=1` and an isolated `OPENCODE_CONFIG_DIR`, `without_ontograph` runs silently load OntoGraph MCP. Verified fixed via live `opencode debug config --standalone` dry-run checks across all 6 pilot configurations (including `aegis-cloud`, where `without_ontograph` reported `""` and `with_ontograph` reported `"ontograph"`).
2. **OpenCode v2.6.6 session export schema mismatch:** Initial smoke run (`smoke_aegis.json`) parsed `score=0.0` on both arms because OpenCode `v2.6.6` exports message kind in `msg["type"] == "assistant"` instead of `msg["role"] == "assistant"`. Fixed in [phase05e_harness.py](file:///home/loki/Code/OntoGraph/eval/phase05e_harness.py), covered by `test_parse_opencode_v26_type_assistant_messages`, and re-scored cleanly to `0.8875` on both arms (`smoke_aegis_rescored.json`).
3. **Zero spontaneous MCP adoption in OpenCode v2.6.6 Code Mode (`0/3` neutral `with_ontograph` runs):** Even though live `--print-logs` probe confirmed `mcp connected server=ontograph tools=7` (`lc.st="READY"`, `files=165000`, `edges=440000`, all 3 rankers verified & available), the agent made `0` OntoGraph calls in all 3 blind tool-neutral `with_ontograph` pilot runs, defaulting exclusively to native `read`/`shell`/`grep`/`glob`. In OpenCode v2.6.6 Code Mode, MCP tools are hidden behind `execute` + `search({ namespace: "ontograph" })` rather than exposed as top-level tools.
4. **Rubric path-echo false negatives:** On `cr_aegis_usage_attrerror` (both arms: `0.8875`) and `cr_nexus_shipping_typeerror` (`with_ontograph`: `0.85`), manual spot-checking showed complete symbol and concept hits (`100%`) after reading the crash logs; points were deducted solely because the final text did not echo the prompt-supplied log path verbatim.
5. **Confusing envelope type in `get_index_status`:** Live MCP probe returned `"type": "status_error"` alongside `"st": "OK"` and `"lc": {"st": "READY"}`. Left unchanged in Phase 5E (documented for follow-up).

## 3. Files Changed and Why

- [phase05e_agent_eval_protocol.md](file:///home/loki/Code/OntoGraph/docs/contracts/phase05e_agent_eval_protocol.md) — Pre-registered 5-category × 5-repo × 15-task × 2-arm × 3-repeat (`90`-session) protocol, pilot gate, isolation rules, leak checks, and statistical/rubric limitations.
- [phase05e_tasks.json](file:///home/loki/Code/OntoGraph/eval/phase05e_tasks.json) — 15 tool-neutral task prompts (3 per category, 3 per repo); zero answers, zero OntoGraph/MCP tool hints.
- [phase05e_rubric.json](file:///home/loki/Code/OntoGraph/eval/phase05e_rubric.json) — Offline post-hoc scoring rubric grounded strictly in inspected source files (never derived from `ground_truth_manifest.json`, never passed to agents).
- [phase05e_harness.py](file:///home/loki/Code/OntoGraph/eval/phase05e_harness.py) — Stdlib-plus-existing-helper harness: snapshot capture/comparison, isolated OpenCode config/env builders, OpenCode v2.6.6 session parser (tokens, direct & Code Mode MCP calls, native tools, duplicates, `already_sent`, active `"ranker"`/`"fb"`, baseline contamination check, leak scanner), offline rubric scorer, and paired aggregator.
- [run_phase05e_agent_eval.py](file:///home/loki/Code/OntoGraph/scripts/run_phase05e_agent_eval.py) — CLI runner supporting `--pilot`, `--tasks`, `--arms`, `--repeats`, `--model`, `--timeout-s`, `--dry-run`, `--score-only`, rubric-in-workspace guard, and JSON receipt output.
- [test_phase5e_harness.py](file:///home/loki/Code/OntoGraph/tests/phase05/test_phase5e_harness.py) — 8 unit and isolation tests covering parsing, `type: "assistant"` format, direct MCP contamination, leak detection, prompt neutrality, rubric-in-workspace refusal, snapshot mismatch, scoring, and paired aggregation.
- Pilot receipts (`reports/phase05/phase05e_pilot/`, `600 KB` total, scanned clean for secrets and forbidden manifest names):
  - `smoke_aegis.json`, `smoke_aegis_rescored.json`, `pilot_nexus.json`, `diag_nexus_inventory_with_mcp.json`
  - `sessions/*.session.json` (6 blind tool-neutral pilot exports)
  - `diag_sessions/bl_nexus_inventory__with_ontograph__r1.session.json` (1 explicitly separated non-blind invocation check)

No `src/` code, `pyproject.toml`, `uv.lock`, model weights, 40-slot feature schema, held-out datasets, or frozen Phase 3 reports were modified.

## 4. Commands Actually Executed

- `git status --short && git branch -vv && git log -n 5 --oneline`
- `opencode --version && opencode run --help && opencode session export --help`
- `OPENCODE_CONFIG_DIR="$TMPD" OPENCODE_DISABLE_PROJECT_CONFIG=1 opencode debug config --standalone` (isolated baseline check in `aegis-cloud` and `OntoGraph`)
- `.venv/bin/python scripts/run_phase05e_agent_eval.py --pilot --dry-run --repeats 1 --out /tmp/phase5e_dry_run.json`
- `.venv/bin/ruff check eval/phase05e_harness.py scripts/run_phase05e_agent_eval.py tests/phase05/test_phase5e_harness.py`
- `.venv/bin/mypy eval/phase05e_harness.py scripts/run_phase05e_agent_eval.py tests/phase05/test_phase5e_harness.py`
- `.venv/bin/pytest -q -rs tests/phase05/test_phase5e_harness.py`
- `.venv/bin/python scripts/run_phase05e_agent_eval.py --tasks cr_aegis_usage_attrerror --repeats 1 --timeout-s 180 --raw-dir reports/phase05/phase05e_pilot/sessions --out reports/phase05/phase05e_pilot/smoke_aegis.json`
- `.venv/bin/python scripts/run_phase05e_agent_eval.py --score-only reports/phase05/phase05e_pilot/sessions --out reports/phase05/phase05e_pilot/smoke_aegis_rescored.json`
- Live `--print-logs` MCP probe verifying `mcp connected server=ontograph tools=7` on `aegis-cloud`
- `.venv/bin/python scripts/run_phase05e_agent_eval.py --tasks bl_nexus_inventory,cr_nexus_shipping_typeerror --repeats 1 --timeout-s 240 --raw-dir reports/phase05/phase05e_pilot/sessions --out reports/phase05/phase05e_pilot/pilot_nexus.json`
- Non-blind diagnostic run (`--arms with --repeats 1`) on `bl_nexus_inventory` -> `diag_nexus_inventory_with_mcp.json`
- `.venv/bin/pytest -q -rs`
- `sha256sum reports/phase03/*.json` and `git diff main --stat -- pyproject.toml uv.lock reports/phase03 docs/contracts/phase03* artifacts/`

## 5. Actual Test and Benchmark Results

### Static checks and tests
- `ruff check` (3 Phase 5E Python files): `All checks passed!`
- `mypy` (3 Phase 5E Python files): `Success: no issues found in 3 source files`
- `pytest -q -rs tests/phase05/test_phase5e_harness.py`: `8 passed in 0.53s`
- Full suite `pytest -q -rs`: `222 passed, 10 skipped in 48.39s` (the 10 skips are pre-existing optional ML imports `torch`/`lightgbm`/`safetensors` absent in `.venv`).

### Primary tool-neutral pilot (`n=1` per arm per task — `6` sessions)

| Task | Arm | Status | Rubric Score | Fresh In | Cached In | Total In | Output | Wall (s) | MCP Calls | Native Calls | Dup | Ranker | Zero-OG OK | Leak Clean | Snap OK |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cr_aegis_usage_attrerror` | `without_ontograph` | OK | `0.8875` | `22,715` | `44,800` | `67,515` | `1,321` | `29.543` | `0` | `9` | `0` | `None` | `True` | `True` | `True` |
| `cr_aegis_usage_attrerror` | `with_ontograph` | OK | `0.8875` | `25,644` | `42,240` | `67,884` | `1,177` | `28.108` | `0` | `8` | `0` | `None` | `n/a` | `True` | `True` |
| `bl_nexus_inventory` | `without_ontograph` | OK | `1.0000` | `36,116` | `87,936` | `124,052` | `1,160` | `70.825` | `0` | `6` | `0` | `None` | `True` | `True` | `True` |
| `bl_nexus_inventory` | `with_ontograph` | OK | `1.0000` | `28,094` | `101,376` | `129,470` | `1,727` | `59.287` | `0` | `16` | `0` | `None` | `n/a` | `True` | `True` |
| `cr_nexus_shipping_typeerror` | `without_ontograph` | OK | `1.0000` | `10,296` | `43,776` | `54,072` | `1,740` | `34.387` | `0` | `16` | `0` | `None` | `True` | `True` | `True` |
| `cr_nexus_shipping_typeerror` | `with_ontograph` | OK | `0.8500` | `29,444` | `99,584` | `129,028` | `2,347` | `79.650` | `0` | `19` | `0` | `None` | `n/a` | `True` | `True` |

Pilot integrity: `0` errors, `0` timeouts, `0` baseline contamination, `0` leaks, `0` snapshot changes, **`0/3` spontaneous MCP adoption** in `with_ontograph`.

### Separate non-blind live MCP invocation diagnostic (`n=1`, **not** pooled into neutral pilot)

Prompt explicitly instructed the agent to start with the connected `ontograph` MCP server (`locate_bug`) on `bl_nexus_inventory` (`nexus-commerce`, `170,000` files, `.venv-ml/bin/python`, `bug_mode=auto`, `budget=balanced`):

- `status`: `OK`, `correctness_score`: `1.0`, `all_required_hit`: `True`
- `fresh_input_tokens`: `15,270`, `cached_input_tokens`: `31,744`, `total_input_tokens`: `47,014`, `output_tokens`: `1,199`, `reasoning_tokens`: `1,737`
- `execution_wall_s`: `38.335s` (`session_span_ms`: `36,902`)
- `mcp_calls_total`: `7` (`locate_bug`: `1`, `find_symbol`: `3`, `trace_dependencies`: `3`, batched via `Promise.allSettled`)
- `native_tool_calls_total`: `6` (`execute`: `1` Code Mode `search`, `read`: `4`, `grep`: `1`)
- `duplicate_evidence_count`: `0`, `already_sent_hits`: `0`, `duplicate_evidence_ratio`: `0.0`
- `active_ranker`: `compact_gnn` (`sel="auto_selected_compact_gnn"`, `deg=False`, `fallback_reasons=[]`, `untrusted=True`)
- `locate_bug` top ranking:
  1. `src/server/services/inventoryService.ts` (complete lines 1–17 included)
  2. `src/server/repositories/orderRepo.ts`
  3. `src/server/controllers/orderController.ts` (with confirmed edge `handleCreateOrder CALLS reserveStock`)
  4. `src/server/services/shippingService.ts`
  5. `prisma/schema.prisma`
  6. `src/app/api/checkout/coupon/route.ts`
  7. `src/server/services/pricingService.ts`

## 6. Before/After Comparison

- **Historical pre-Phase-5A `nexus-commerce` inventory session vs Phase 5E non-blind live diagnostic (different model snapshots/dates, contextual reference only — not a controlled A/B):**
  - Historical `with` (pre-5A): `154,183` total input tokens, `22,087` fresh, `55.524s`, `26` MCP calls, `inventoryService.ts` rank `3`, `orderController.ts` rank `6`.
  - Phase 5E non-blind diagnostic (`with`, `compact_gnn`, `n=1`): `47,014` total input tokens, `15,270` fresh, `38.335s`, `7` MCP calls (`0` duplicates), `inventoryService.ts` rank `1`, `orderController.ts` rank `3`.
- **Same-session pilot `bl_nexus_inventory` (`n=1`):**
  - `without_ontograph`: `124,052` total in (`36,116` fresh), `70.825s`, `6` native calls, `score=1.0`.
  - Blind `with_ontograph` (`0` MCP calls used): `129,470` total in (`28,094` fresh), `59.287s`, `16` native calls, `score=1.0`.
  - Non-blind `with_ontograph` (`7` MCP calls, `compact_gnn`): `47,014` total in (`15,270` fresh), `38.335s`, `6` native calls, `score=1.0` (`-62.1%` total input, `-57.7%` fresh input, `-45.9%` wall time vs this run's baseline — **single non-blind sample, not a statistical claim**).
- **Large run-to-run variance observed even without MCP calls:** On `cr_nexus_shipping_typeerror`, `with_ontograph` (which made `0` MCP calls!) consumed `129,028` total in / `79.650s` vs `54,072` / `34.387s` for `without_ontograph` (`+138.6%` tokens, `+131.6%` time), demonstrating substantial free-tier model variance that requires `n >= 3` repeats per arm in full-scale evaluation.

## 7. Security and Compatibility Findings

- **Baseline isolation verified:** `OPENCODE_DISABLE_PROJECT_CONFIG=1` + isolated `OPENCODE_CONFIG_DIR` blocked both `~/.config/opencode/opencode.jsonc` and `aegis-cloud/opencode.json`; `baseline_zero_ontograph_verified=True` on all 3 baseline runs.
- **Rubric/manifest isolation verified:** Runner refuses to run against `OntoGraph` when `eval/phase05e_rubric.json` resides inside the workspace (verified by `test_runner_refuses_rubric_inside_workspace`). Post-hoc scanner found zero occurrences of `ground_truth_manifest.json` or `phase05e_rubric.json` across all 7 exported sessions.
- **Read-only guarantee:** `--agent plan` denied edits and all 7 live runs reported `snapshot_unchanged=True`.
- **Untrusted content flag:** Live `locate_bug` output preserved `"untrusted": true`.
- **Secret scan:** Clean across `reports/phase05/phase05e_pilot/`.
- **Frozen artifacts intact:** `git diff main --stat -- pyproject.toml uv.lock reports/phase03 docs/contracts/phase03* artifacts/` is empty. Verified SHA-256 digests:
  - `reports/phase03/test_final_evaluation.json`: `b72878960d07b0d74dac192618643f9f80df11f8801e3008bc331ab3ec6cb010`
  - `reports/phase03/phase03c_final_acceptance.json`: `7a4c266ef6aa08a8d25eca6ea7f3fe247950c8d44b2e7ad257ac69c5c35e7339`

## 8. Remaining Limitations and Warnings

1. **Full-scale 90-session evaluation not yet executed:** At ~`30–80s` per session, 90 sessions require roughly `45–120` minutes plus free-tier queueing/rate-limit headroom. Stopped at pilot gate as instructed.
2. **Spontaneous MCP adoption gap (`0/3`) in OpenCode v2.6.6 Code Mode:** Before investing in 90 neutral sessions, decide whether the OpenCode integration should ship an optional `AGENTS.md`/system-instruction snippet or evaluate clients that expose MCP tools natively at top level, OR measure both *unprompted adoption* and *guided-use performance* as explicit separate arms.
3. **Unindexed repos for full-scale matrix:** `titan-polyglot` (`165,000` files) and `SoulSync` (`319` files) need read-only OntoGraph indexes before full-scale `with_ontograph` runs.
4. **`OntoGraph` self-evaluation checkout:** Full-scale runs for the 3 `OntoGraph` tasks must run against a detached read-only checkout of commit `8d14292` (prior to adding `eval/phase05e_rubric.json`).
5. **Statistical & rubric caveats:** Pilot sample size is `n=1` (and full-scale `n=3` remains descriptive, not formal significance testing). Automated rubric checks require human review (evidenced by the prompt-log-path false negatives).
6. **Minor API envelope wart:** `get_index_status` returns `"type": "status_error"` even when `"st": "OK"`; worth cleaning up in a later scoped task.
7. **Carried-forward warnings:** `.venv-ml` lacks `pytest` (10 skipped tests in `.venv`), pre-existing `opencode.json`/`.bak` files untouched, macOS/native Windows unverified, PyPI `ontograph` name collision unresolved, `requirements-ml-cpu.txt` pins use `==` (not `--require-hashes`), model weights remain outside wheels.

## 9. Git Status

All Phase 5E files are staged/committed solely on branch `phase5` (no push, no merge to `main`). Pre-existing `opencode.json`/`.bak` and frozen Phase 3 artifacts remain untouched.

## 10. Acceptance Verdict

**`PASS_WITH_WARNINGS`** — The Phase 5E harness, pre-registered 90-session protocol, baseline/rubric/read-only isolation controls, unit tests (`222 passed, 10 skipped`), and live 7-session pilot/diagnostic all passed with zero errors, leaks, contamination, or snapshot mutations. Warnings remain because full-scale 90-session evaluation has not been executed yet, `titan-polyglot` and `SoulSync` are unindexed, `n=1` pilot results are descriptive only, and OpenCode v2.6.6 Code Mode exhibited `0/3` spontaneous MCP adoption under blind tool-neutral prompts despite strong non-blind `compact_gnn` performance on `bl_nexus_inventory`. **STOPPED after Phase 5E awaiting approval before indexing remaining repos or launching full-scale 90-session runs.**
