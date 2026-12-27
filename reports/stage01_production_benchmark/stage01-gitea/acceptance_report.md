# Stage 1 Production Benchmark — Acceptance & Stop Report (`stage01-gitea`)

**Verdict:** **`STOPPED_AT_SECTION_4_LEAKAGE_GATE`**
**Live trials executed:** `0 / 8` (zero OpenCode LLM calls, `\$0.00` spent)
**Production OntoGraph modified:** `No` (`/home/loki/Code/OntoGraph` clean; global installations and `~/.config/opencode/` untouched)

---

## 1. Executive Summary

Before defining tasks or executing any live model request against `go-gitea/gitea`, the mandatory **Section 4 Training Data Leakage Audit** and **Section 5 Software Verification** were run against the actual installed environment and local dataset/model artifacts.

Execution **stopped before Task Definition (Section 6) and Live Trials (Sections 10–25)** because:

1. **Direct GNN training overlap confirmed for `go-gitea/gitea`** (Section 4 mandates stopping and recommending an unseen medium repository).
2. **Direct GNN training + prior eval overlap confirmed for `encode/httpx`** (important before planning Stage 2).
3. **`go` toolchain is not installed** on this host, blocking deterministic `go test` verification for both `gitea` (`go 1.27`) and `grafana` (`go 1.27.5`).
4. **Global OpenCode config points to `.venv-ml/bin/ontograph`** (not the public `uv tool` binary `/home/loki/.local/bin/ontograph`), and has no global OpenCode terminal-optimization plugin installed.

All three repositories were shallow-cloned and audited inside `~/Desktop/Testing/` (leaving the pre-existing lowercase `~/Desktop/testing/` untouched). All audit evidence is saved in `~/Desktop/Testing/benchmark-artifacts/stage01-gitea/`.

---

## 2. Workspace & Repository Audit (Section 3)

| Repository | Bucket | Remote URL | Commit SHA (Shallow HEAD) | Tracked Files | Eligible Source Files (by ext) | Eligible Non-Empty SLOC | Disk Size (incl. `.git`) | License (line 1) | Test Framework |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| `httpx` | SMALL | `https://github.com/encode/httpx.git` | `e347fb5e93b91f7cf63a575f595f33db8d90fe20` | 125 | 60 | 14,376 | 6.0M | BSD-3-Clause (`Copyright © 2019, Encode OSS Ltd`) | `pytest` |
| `gitea` | MEDIUM | `https://github.com/go-gitea/gitea.git` | `dea644e018f0314b2b8e41d820822fbe0e8ce593` | 6,917 | 3,624 | 490,248 | 68M | MIT (`Copyright (c) 2016 The Gitea Authors`) | `go test`, Playwright/Vitest (`go` missing) |
| `grafana` | LARGE | `https://github.com/grafana/grafana.git` | `135da22061b1e665b8e7871186b179b2923ca87d` | 26,218 | 18,715 | 3,315,152 | 377M | AGPL-3.0 (`GNU AFFERO GENERAL PUBLIC LICENSE`) | `go test`, Jest/Playwright (`go` missing) |

Full measurements, language breakdowns, and dependency manifests are in [repository_audit.json](file:///home/loki/Desktop/Testing/benchmark-artifacts/stage01-gitea/repository_audit.json).

*Note:* Eligible source file counts use OntoGraph's Level A + Level T extension set without running the OntoGraph indexer, so vendored/generated/size-capped files are not subtracted.

---

## 3. Training Data Leakage Audit Summary (Section 4)

Full evidence, Parquet group counts, rejection entries, shard manifests, and digest verification are in [training_overlap_audit.json](file:///home/loki/Desktop/Testing/benchmark-artifacts/stage01-gitea/training_overlap_audit.json).

| Repository | `OntoGraph-20K-v1.0` | `OntoGraph-20K-v1.1` | Bundled GNN Release Shards (`dataset_digest` match) | Previous Eval Exposure | DeepSeek Exposure | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `encode/httpx` | `train`: 10 cases | `train`: 4 cases; rejected: 3 | YES (`shard_train_0333`) | YES (`phase01/v1.1/generalization`, `phase01/v1.1.1/dev18`) | NOT ESTABLISHED | **OVERLAP (TRAIN + PRIOR EVAL)** |
| `go-gitea/gitea` | `train`: 1 case (`go-gitea__gitea-35692`) | `train`: 1 case; `pilot_100`: 1 case | YES (`shard_train_0000`) | Pilot provenance only | NOT ESTABLISHED | **OVERLAP (TRAIN) — STOP** |
| `grafana/grafana` | None (4 AGPL-3.0 rejected) | None (4 AGPL-3.0 rejected) | No direct row (sibling org repos in `v1.1` test; `clickhouse-grafana` & `grafanalib` in train) | None for core repo | NOT ESTABLISHED | **NO DIRECT OVERLAP (SIBLING ORG PRESENT)** |

Additional fork/alias note:
- `gogs/gogs` (Gitea's upstream ancestor from 2016) has `10` cases in `v1.0` `train` and `1` case (`gogs__gogs-8582`) in `v1.1` `train` (`shard_train_0506`).
- `forgejo/forgejo` is a downstream hard fork of Gitea and must **not** be treated as an independent substitute.

---

## 4. Recommended Unseen Medium Repositories (Verified Clean)

All six candidates below were checked against `OntoGraph-20K-v1.0` and `v1.1` (`train`, `validation`, `test`, `pilot_100`), `canonical_owner`, `benchmark_exclusions_v3.json`, rejection logs, and prior OntoGraph benchmark manifests (`0` hits in every checked source):

### Ready to Run Immediately on This Host (No Go Install Needed)
1. **`mermaid-js/mermaid`** (`TypeScript/Node`, `https://github.com/mermaid-js/mermaid.git`) — Node `v26.15.1` installed; zero overlap.
2. **`vitest-dev/vitest`** (`TypeScript/Node`, `https://github.com/vitest-dev/vitest.git`) — Node `v26.15.1` installed; fast unit tests ideal for T4 terminal-heavy debugging; zero overlap.
3. **`drizzle-team/drizzle-orm`** (`TypeScript/Node`, `https://github.com/drizzle-team/drizzle-orm.git`) — Node `v26.15.1` installed; rich multi-file/cross-layer TS codebase; zero overlap.
4. **`streamlit/streamlit`** (`Python + TypeScript`, `https://github.com/streamlit/streamlit.git`) — Python `3.12.3` + Node `v26.15.1` installed; full-stack multi-language repo; zero overlap.

### Go Alternatives (Require Installing Go First)
5. **`pocketbase/pocketbase`** (`Go + JS`, `https://github.com/pocketbase/pocketbase.git`) — Independent of Gogs/Gitea; zero overlap.
6. **`usememos/memos`** (`Go + TypeScript`, `https://github.com/usememos/memos.git`) — Full-stack independent Go + React/TS app; zero overlap.

*(For a clean SMALL replacement for `encode/httpx`, we can also screen candidates before Stage 2 once approved.)*

---

## 5. Installed Software Verification (Section 5)

Full captured output and hashes are in [environment.json](file:///home/loki/Desktop/Testing/benchmark-artifacts/stage01-gitea/environment.json).

- **OpenCode:** `opencode v2.6.6` (`/home/loki/.nvm/versions/node/v26.15.1/lib/node_modules/@opencode/cli/bin/opencode.exe`).
- **Model catalog check:** `opencode/deepseek-v4.1-flash-free` **is present**.
- **Public OntoGraph package:** `ontograph-mcp==2.1.0` installed via `uv tool` at `/home/loki/.local/bin/ontograph` (`INSTALLER=uv`, no `direct_url.json`, **not** an editable checkout).
- **Bundled GNN integrity:** `compact_typed_s42_full_v1` (`RelGATv2Reranker`, `126,151` params); `ontograph_compact.npz` SHA-256 matches frozen repo weights byte-for-byte.
- **Pure-NumPy / zero-torch:** `ontograph doctor --gnn` → `APPLIED (ok=True)`, `backend=numpy`, `torch_loaded=False`, `load_ms=19.3623`, `inference_ms=226.0913`.
- **MCP defaults & adaptive controller:** `ontograph doctor --mcp` → `MCP SDK 2.4.1`, `compact + markdown` defaults, `3 compact / 7 full`, `selected=compact_gnn`, `weights=verified`, `normal_c1_fallback=False`, `lgb=False, torch=False, onnx=False`.
- **Discrepancies found (not modified):**
  - `~/.config/opencode/opencode.json` and `opencode.jsonc` point to `/home/loki/Code/OntoGraph/.venv-ml/bin/ontograph` instead of `/home/loki/.local/bin/ontograph`.
  - Global OpenCode has no OntoGraph plugin installed (`opencode plugin list` → `No plugins found`).
  - `go` is not installed.

---

## 6. Direct Answers to Section 29 Questions

1. **Tokens per conversation:** `NOT_EXECUTED` (`0 / 8` trials; stopped at Section 4 gate).
2. **Model requests per conversation:** `0` across all 8 scheduled trials.
3. **Fresh and cached tokens:** `NOT_EXECUTED`.
4. **Total token reduction:** `N/A` (no trials run).
5. **Correctness parity:** `N/A` (no trials run).
6. **Tasks consuming more tokens:** `N/A`.
7. **Faster tasks:** `N/A`.
8. **Was GNN invoked in live trials?** `N/A` (only `doctor --gnn` self-test verified `APPLIED`, `numpy`, `torch_loaded=False`).
9. **Did terminal compression activate automatically?** `NO` globally (`opencode plugin list` empty); Arm B trials were not run.
10. **Did the agent reread files?** `N/A`.
11. **Exact production version verified:** `ontograph-mcp==2.1.0` (`uv tool` public wheel, `compact_typed_s42_full_v1`).
12. **Repository training overlaps verified?** **YES** — directly from `OntoGraph-20K-v1.0` and `v1.1` Parquet splits, `release_OntoGraph_20K_graphs_v1` shards, `dataset_digest` match, and rejection/evaluation logs.
13. **Was token accounting complete?** `N/A` (`0` model requests made).
14. **Most significant findings / blockers:**
    - `go-gitea/gitea` and `encode/httpx` are both directly in the bundled GNN training set (`compact_typed_s42_full_v1`).
    - Host lacks `go`, preventing Gitea/Grafana deterministic Go test execution.
    - User's global OpenCode config points to `.venv-ml/bin/ontograph` with `--allowed-root /home/loki/Desktop/testing` and no global terminal-optimization plugin.
15. **Recommendation — repeat Gitea or switch?** **Do NOT run Gitea** as an "unseen" production benchmark. Choose one of the clean unseen medium repositories above (recommended: **`vitest-dev/vitest`** or **`mermaid-js/mermaid`** or **`streamlit/streamlit`** to avoid needing a Go install, or **`pocketbase/pocketbase`** / **`usememos/memos`** if Go is installed first), and approve running the 8-trial Stage 1 benchmark using an isolated OpenCode config referencing `/home/loki/.local/bin/ontograph` and the project-scoped OpenCode plugin.

---

## 7. Artifact Status

Created in `~/Desktop/Testing/benchmark-artifacts/stage01-gitea/`:
- `environment.json`
- `repository_audit.json`
- `training_overlap_audit.json`
- `session_registry.json` (`0 / 8` executed)
- `failure_analysis.md`
- `acceptance_report.md`
- `artifact_checksums.txt`

Deferred (because Section 4 stopped execution before task definition and live trials):
- `benchmark_manifest.json`, `token_accounting_schema.json`, `tasks/T1..T4.md`, `sessions/*`, `benchmark_results.json`, `benchmark_comparison.csv`

---

## 8. Benchmark Validity Gate (Section 28)

- `[BLOCKED]` Eight scheduled parent trials executed (`0 / 8` executed — intentionally halted at Section 4 leakage gate)
- `[PASS]` Original user configuration preserved untouched
- `[PASS]` Production OntoGraph source repo (`/home/loki/Code/OntoGraph`) and frozen artifacts untouched
- `[PASS]` Zero unauthorized retries, zero hidden model substitutions, zero benchmark-specific tuning
- `[PASS]` Zero fabricated metrics or synthetic session data
- `[PASS]` Pre-existing `~/Desktop/testing/` untouched
