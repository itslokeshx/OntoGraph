# Stage 1 Failure & Pre-Run Blocker Analysis (`stage01-gitea`)

**Status:** `STOPPED_BEFORE_LIVE_EVALUATION` (Section 4 Leakage Audit Gate + Host Environment Blockers)
**Live trials executed:** `0 / 8`
**Live LLM API requests:** `0` (`$0.00` spent)

---

## 1. Primary Blocker (Mandatory STOP Gate) — Direct GNN Training-Set Overlap for `go-gitea/gitea`

Under Section 4 of the benchmark protocol:
> *"If Gitea overlaps GNN training or model-selection data, stop and recommend an equivalent unseen medium repository."*

Direct, irrefutable overlap was confirmed from local manifests, Parquet splits, release shard manifests, and model digest linkage:

- **Bundled production model:** `compact_typed_s42_full_v1` (`RelGATv2Reranker`, `126,151` params, `ontograph_compact.npz` SHA-256 `b9be7bbd6239f129db46933952f4eea0f999bd2e15068fd30f60eac83eb67640`, byte-for-byte identical to frozen `artifacts/models/compact_typed_s42_full_v1/ontograph_compact.npz`).
- **Dataset digest match:** `dataset_digest` in the installed model manifest is `c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`, matching `cache_digest` of `data/phase03/release_OntoGraph_20K_graphs_v1` (`train: 13,227`, `validation: 1,951`, `test_split_included: false`) in `reports/phase03/training_implementation_report.json`.
- **Confirmed `go-gitea/gitea` training entries:**
  - `Corpus/OntoGraph-20K-v1.0/train.parquet`: `go-gitea__gitea-35692` (`base_commit=c30d74d0f9d088e3ede41f9fd4b48a0c0b0af3f0`, `repo_family_id=dbid:72495579`, `source=logics-swe-env-2.5k`)
  - `Corpus/OntoGraph-20K-v1.1/train.parquet`: `go-gitea__gitea-35692`
  - `Corpus/OntoGraph-20K-v1.1/pilot_100.parquet`: `go-gitea__gitea-35692`
  - `data/phase03/eligibility/eligible_cases.jsonl` (line 833): `split="train"`, `in_pilot_100=true`, `status="eligible"`
  - `data/phase03/pilot_ckpt.jsonl` (line 35) & `reports/phase03/phase03c_pilot_provenance.json` (line 521): `split="train"`, `status="ok"`
  - `data/phase03/release_OntoGraph_20K_graphs_v1/shards/train/shard_train_0000.manifest.json`: listed in `succeeded_ids` (`split="train"`)
  - Local cache snapshot: `data/phase03/repos/go-gitea__gitea@c30d74d0f9d0`
- **Upstream ancestor overlap:** `gogs/gogs` (`dbid:16752620`, upstream repository from which Gitea forked in 2016) also has `10` cases in `OntoGraph-20K-v1.0/train.parquet` and `1` case (`gogs__gogs-8582`) in `OntoGraph-20K-v1.1/train.parquet` and `shard_train_0506.manifest.json`.
- **Related downstream fork warning:** `forgejo/forgejo` is absent from the datasets, but it is a downstream hard fork of Gitea and is **not** an independent substitute.

---

## 2. Secondary Repository Overlap Findings (`httpx` and `grafana`)

- **`encode/httpx` (SMALL):** **Direct training overlap + prior evaluation overlap.**
  - `OntoGraph-20K-v1.0/train.parquet`: `10` cases (`dbid:179492861`, `source=swe-rebench-v2.1`).
  - `OntoGraph-20K-v1.1/train.parquet`: `4` cases (`encode__httpx-199`, `encode__httpx-603`, `encode__httpx-968`, `encode__httpx-2481`), all in `data/phase03/release_OntoGraph_20K_graphs_v1/shards/train/shard_train_0333.manifest.json`.
  - `OntoGraph-20K-v1.1/rejected_cases.jsonl`: `3` rejected cases (`encode__httpx-1044`, `-3187`, `-718`).
  - Previous evaluation exposure: `reports/phase01/v1.1/generalization/` and `reports/phase01/v1.1.1/dev18_comparison.json`.
  - Name-collision/sibling repos in `test`: `colin-b/httpx_auth` (`1` case, `v1.0` & `v1.1` test), `projectdiscovery/httpx` (`1` case in `v1.0` test; `1` rejected in `v1.1`).
- **`grafana/grafana` (LARGE):** **No direct repo overlap, but sibling org / ecosystem overlap.**
  - `grafana/grafana` itself was **rejected** from training (`Corpus/archive/filtered/fullstack_rejections.jsonl`: `4` cases `grafana__grafana-24580`, `-21734`, `-23120`, `-24497`, `reason=non_allowed_or_unverified_license`, `detail=AGPL-3.0`). Zero rows appear in `v1.0` or `v1.1` Parquet splits.
  - Sibling `grafana/*` org repos appear in `v1.0` `train` (`athena-datasource`, `dskit`, `grafana-operator`, `grafana-plugin-sdk-go`, `grafana-zabbix`, `k6-operator`, `tanka`, `x-ray-datasource`) and `v1.1` `test` (all of those minus `grafana-operator` and `k6-operator`, plus renamed `grafana-cold-storage/agent`, formerly `grafana/agent`).
  - Related ecosystem repos in `v1.1` `train`: `altinity/clickhouse-grafana` (`pilot_100`, `shard_train_0000`) and `weaveworks/grafanalib` (`3` cases, `shard_train_0442`).
- **DeepSeek V4.1 Flash exposure:** **NOT ESTABLISHED.** No independent evidence confirms `httpx`, `gitea`, or `grafana` are unseen by the LLM itself.

---

## 3. Confirmed Environment & Configuration Blockers (Section 5)

1. **Missing Go toolchain (`go: command not found`):**
   - `gitea/go.mod` specifies `go 1.27` and `grafana/go.mod` specifies `go 1.27.5`.
   - No `go` binary was found on `PATH`, `/usr/local/go/bin`, `~/go`, `/usr`, `/opt`, or `~/.local`.
   - Deterministic Go acceptance/regression tests (`go test`) cannot run without installing Go. Per Section 5, global installations were not modified.
2. **Global OpenCode configuration points to a dev venv, not production `uv tool`:**
   - Both `~/.config/opencode/opencode.json` and `~/.config/opencode/opencode.jsonc` configure the `ontograph` MCP server using `/home/loki/Code/OntoGraph/.venv-ml/bin/ontograph` rather than `/home/loki/.local/bin/ontograph` (`ontograph-mcp==2.1.0` installed from PyPI via `uv tool`).
   - Both files also pass `--allowed-root /home/loki/Desktop/testing` (lowercase), whereas the requested benchmark workspace is `/home/loki/Desktop/Testing` (capitalized; distinct on Linux).
   - Per Section 5, global configs were left untouched. Future Arm B runs must use an isolated OpenCode config pointing explicitly to `/home/loki/.local/bin/ontograph`.
3. **Automatic terminal optimization plugin not installed globally in OpenCode:**
   - `opencode plugin list` reports `No plugins found`. Neither `~/.config/opencode/plugins/` nor `~/.config/opencode/plugin/` exists.
   - Earlier in the session, `ontograph status` reported `OpenCode [READY]` and `Terminal opt: Active (OpenCode)` targeting `/home/loki/Desktop/testing/ontograph_500k_suite/titan-polyglot/opencode.json`; that directory ceased to exist during the session (untouched by this run), after which `ontograph status --json` reported `connection_state: FAILED` for OpenCode and `terminal_optimization: CLI fallback`.
   - Future Arm B trials should explicitly install/verify the standard project-scoped OpenCode plugin (`execute.after`) inside the isolated Arm B environment — never rely on global state.
4. **Pre-existing lowercase `~/Desktop/testing/` directory:**
   - Contained unrelated repositories (`django`, `express`, `SoulSync`, `ontograph_500k_suite`). Left untouched; all new benchmark clones and artifacts reside in `~/Desktop/Testing/`.
