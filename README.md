# OntoGraph

**Selected Architecture: C3 — Tiered Local-First Multi-View Code Intelligence Engine** (with **Architecture C4: LightGBM LambdaMART** as the mandatory production fallback).

OntoGraph is a local-first, read-only, model-agnostic MCP code intelligence engine designed to localize bugs across private polyglot repositories (100–50,000+ files) on ordinary 4-core / 8–16 GB laptops without cloud indexing, live per-language LSP daemons, or prompt-prefix cache invalidation.

For the binding v1 engineering specification, see [`docs/blueprints/v1-final-architecture.pdf`](docs/blueprints/v1-final-architecture.pdf), and for the full 71-page research investigation, see [`docs/research/ontograph-research.pdf`](docs/research/ontograph-research.pdf). See [`docs/README.md`](docs/README.md) for the full documentation index and [`docs/plan/implementation-plan.html`](docs/plan/implementation-plan.html) for the interactive sprint tracker. The superseded Phase 1–2 prototype is preserved in git history under `archive/v1/` (prior to `c604527`).

---

## Why Architecture C3 (+ C4 Fallback)

| Candidate | Summary | Verdict | Rationale |
| --- | --- | --- | --- |
| **C3** | Tiered `blink-code-16M-int8` + Tree-sitter ontology + lazy `bge-small` ONNX + pure-CSR `Rel-GATv2-Res` | **Selected Primary** | Best weighted balance across latency, 50K-file laptop footprint, zero-lexical/UI recall, and prefix-cache cost. |
| **C4** | Identical to C3, replacing `Rel-GATv2-Res` with LightGBM LambdaMART (`< 3 ms` CPU) | **Mandatory Fallback** | Near-tied on non-GNN regimes (`9.04` vs `9.12` when academic GNN weight = `0%`); ships automatically if message passing fails the 7-arm causal ablation gate. |
| **C1** | Lexical + graph + scalar `Rel-GATv2` (zero embeddings) | Rejected | Fastest cold start, but weakest on paraphrase, zero-lexical, and silent UI bugs. |
| **C2** | Exhaustive transformer chunk embeddings + GATv2 (prior v1 prototype & roadmap) | Rejected | Caused multi-minute cold stalls (`111–186 s` on small repos; projected `8.3 min–5.8 h` at 5K–50K files) and 256-token MiniLM truncation. |
| **C5** | Local 4B–7B agentic explorer sub-agent (`LocAgent` / `FastContext` pattern) | Rejected | Exceeds 4-core / 8 GB laptop RAM and latency constraints. |
| **C6** | Live LSP / SCIP compiler-first graph (`Serena` / `Sourcegraph` pattern) | Rejected | Activation timeouts and `~2 GB`/language RAM; pre-built `index.scip` may still be imported optionally when present. |

---

## Chosen Architecture Overview

```text
User Prompt / Error Log
   │
   ▼  Flow C + D (Adaptive Hybrid Direct MCP + Progressive Disclosure; opt-in Flow E hooks)
Diagnostic Evidence Distiller (50 MB / 500K-line streaming cap)
   │  Drain3 deduplication • Multilingual stack frames • Local .js.map VLQ • Secret redaction
   ▼
Four-Lane Non-Displacing Candidate Selector (max 512 subgraph nodes)
   ├─ Lane 1: Protected Exact-Evidence Anchors (≤ 48 files, NEVER evicted)
   ├─ Lane 2: Global Flat RRF (FTS5 BM25F + Symbol Dict + Tier-1 blink-code-16M-int8, ≤ 160 files)
   │          └─ Adaptive Tier-2 Gate: lazy bge-small-en-v1.5 INT8 ONNX (top-64, 1.2 s timeout)
   ├─ Lane 3: Hub-Dampened 2-Hop CSR Expansion (≤ 96 files; cannot displace Lanes 1–2)
   └─ Lane 4: Virtual Query Super-Node + broaden_candidates fallback (up to K = 1,000)
   │
   ▼  40 Domain-Invariant Query-Conditioned Scalar Features
Pure-NumPy / SciPy CSR Rel-GATv2-Res (125,185 params, 0.50 MB)  ──(fallback)──▶  LightGBM C4
   │
   ▼  Append-Only Hierarchical Cited Spans (~1,200–1,800 tokens, structured_mode="off" default)
Official MCP SDK v2 Server (5 read-only tools • stdio default / 127.0.0.1 Streamable HTTP)
```

### Core Subsystem Selections

1. **Request Flow — Architecture C + D (with opt-in E):**
   - **C (Adaptive Hybrid Direct MCP):** OntoGraph parses raw natural-language queries locally and deterministically while allowing host agents to pass optional structured hints (`suspected_symbols`, `log_file_path`, `explicit_files`) in Turn 1 at zero extra LLM call cost.
   - **D (Iterative Progressive Disclosure):** Initial `locate_bug` returns compact cited anchors; follow-up calls (`expand_context`, `trace_dependencies`, `find_symbol`) fetch verbatim spans or widen candidates without rewriting earlier conversation turns.
   - **E (Opt-in Host Hooks):** Optional `UserPromptSubmit` / `beforeSubmitPrompt` companion hooks for Claude Code and Cursor; never required and never blocks grep/read fallback.
   - **Rejected Flow B (LLM-First Rewrite):** Adds extra LLM round-trips and prefix-cache cost.

2. **Storage & Minimum Typed Ontology (Outside Repository):**
   - All persistent index state lives outside the target repo in `~/.cache/ontograph/<workspace_id>/`:
     - **SQLite 3 WAL + code-aware FTS5** (`unicode61 tokenchars "_"`, weighted `path_tokens`, `symbol_tokens`, `literal_tokens`, `body_tokens`).
     - **Atomic versioned `mmap` CSR/CSC adjacency binaries** (`graph_gen_<N>.csr` with CRC32 verification and `tmp + fsync + rename` publication).
     - **Content-addressed `embedding_cache`** keyed by `(SHA256(card_schema_ver || normalized_ast_card), model_id)` and shared across branches/worktrees.
   - **6 Node Types:** `Package`, `File`, `Symbol` (`class | interface | function | method | component | hook | model | route_handler`), `Route`, `Test`, and query-time `Evidence`. Source text remains on disk and is read via exact byte offsets.
   - **8 Directed Relation Types** (each carrying `confidence ∈ (0, 1]` and `provenance`): `CONTAINS`, `IMPORTS`, `CALLS` (6-strategy cascade `0.95` → `0.35`), `INHERITS_IMPLEMENTS`, `BINDS_UI_EVENT`, `HTTP_BRIDGE`, `TESTS`, and async `CO_CHANGES`.

3. **Tiered Embedding Strategy — Family I + J:**
   - **Tier 1 (Always-On):** `minishlab/blink-code-16M-int8` (`model2vec`, 16M params, 256-dim INT8, MIT) over compact AST cards (1 file + up to 6 symbol cards/file). Calculated cold CPU indexing is `~3.5 s` at 5K files (`~35.0 s` at 50K files) with `< 15 ms` full-repo SIMD scan at 50K files.
   - **Tier 2 (Adaptive Lazy):** `BAAI/bge-small-en-v1.5` INT8 ONNX (33.4M params, 384-dim, 512 tokens, MIT) invoked only when Lane 1 has zero exact anchors, BM25F top-margin `< 0.15`, and `latency_budget_ms >= 1500` (top-64 candidate cards, `1.2 s` hard timeout).
   - Explicitly rejects `all-MiniLM-L6-v2` (256-token truncation, weaker retrieval) and `jina-code-embeddings-0.5b` (non-commercial `CC-BY-NC-4.0` license).

4. **Four-Lane Non-Displacing Candidate Selection:**
   - Fixes the v1 prototype's displacement bug (where 2-hop graph hubs evicted flat hits, dropping coverage from `33/33` to `30/33`) by enforcing strict lane isolation inside the `N ≤ 512` subgraph (`≤ 304` files, `≤ 180` symbol/route/test nodes, `≤ 27` evidence nodes, `1` virtual `Query` super-node).
   - Lane 3 hub-dampened CSR traversal (`confidence / sqrt(deg(u) * deg(v))`) can **never** evict Lane 1 or Lane 2 files.

5. **Learned Reranking & Pure-CSR CPU Runtime (`Rel-GATv2-Res` / C4 Gate):**
   - Uses **40 domain-invariant query-conditioned scalar features** (zero raw high-dimensional embeddings fed into the GNN) across exact anchors (8), lexical signals (8), tiered semantic scores (6), structural priors (10), and node metadata (8).
   - **`Rel-GATv2-Res`:** `in_dim=40`, `h=96`, `L=2`, `H=4`, `n_rels=8` (`125,185` params, `0.50 MB` FP32 `.npz` weights), conditioning GATv2 attention on static confidence `log(w_e + 1e-6)` and predicting a bounded residual `s_base + gamma * delta_gnn`.
   - Executed in pure NumPy + SciPy CSR-SpMM (no PyTorch or PyG in the production wheel; total deployed footprint `~150 MB` default, `~200 MB` with `[onnx]`).
   - Controlled CPU microbenchmark on synthetic graphs (`avg_deg=12, L=2, H=4`): **`12.39 ms` p50** (`14.97 ms` p95) at `N=300` and **`20.82 ms` p50** (`25.39 ms` p95) at `N=512` with `8.65 MB` peak activation RAM.
   - **Scientific Honesty Gate:** `Rel-GATv2-Res` (C3) becomes the default ranker **only** if it outperforms LightGBM LambdaMART (Arm 2), a 125K feature-matched Residual MLP (Arm 3), and an Edge-Shuffled Null Control (Arm 7) with repo-clustered paired bootstrap `95% CI > 0`; otherwise **C4 (LightGBM)** ships as default.

6. **Prefix-Cache-Safe MCP v2 Surface & Security Boundary:**
   - Exposes **5 read-only tools** (`~450–550` schema tokens total, `mcp >= 2.3.0` `MCPServer`):
     - `locate_bug`
     - `expand_context`
     - `find_symbol`
     - `trace_dependencies`
     - `get_index_status`
   - Preserves LLM prompt-prefix KV caches: byte-identical tool schemas, strictly append-only verbatim anchor spans (Ranks 1–3) + 1-line citations (Ranks 4–8), `structured_mode="off"` default to prevent `structuredContent` + `TextContent` duplication, and session-scoped deduplication.
   - Read-only security boundary: canonical `WorkspaceJail` (`os.path.realpath`), zero code/build-script execution, secret/PII redaction, zero-width Unicode stripping, `<untrusted_code_span>` / `<untrusted_log_evidence>` delimiters, and loopback-only (`127.0.0.1`) Streamable HTTP with per-session Bearer tokens when HTTP is enabled.

---

## Repository Layout

```text
OntoGraph/
├── pyproject.toml                  # uv/Hatch config; runtime deps + [onnx], [train], [dev] extras
├── src/ontograph/
│   ├── core/                       # Typed domain models, SnapshotID, config, WorkspaceJail
│   ├── indexer/                    # Discovery, XXH3/Merkle diff, Tree-sitter CST, 6-strategy resolver, watcher
│   ├── storage/                    # SQLite 3 WAL + FTS5, atomic mmap CSR/CSC publisher, embedding_cache
│   ├── diagnostics/                # Drain3 distiller, multilingual stack parsers, local .js.map VLQ, redactor
│   ├── embeddings/                 # Tier-1 blink-code-16M-int8 + Tier-2 lazy bge-small ONNX + SHA-256 checks
│   ├── retrieval/                  # Four-Lane Non-Displacing selector, CSR traversal, 40-feature extractor
│   ├── ranking/                    # Pure-NumPy/SciPy CSR Rel-GATv2-Res, LightGBM C4 fallback, calibration
│   ├── context/                    # Append-only cited span packer, byte-exact verifier, session deduplicator
│   ├── mcp_server/                 # Thin (<150-line) Official MCP SDK v2 adapter (5 read-only tools)
│   └── cli/                        # ontograph init, sync, status, locate, model pin, doctor
├── training/                       # Offline only (excluded from runtime wheel): Git mirrors, LeakageAuditor, PyG trainer
├── benchmarks/                     # 100–50K cgroup systems suite, 12-stress suite, Level-1 & Level-3 harnesses
├── docs/
│   ├── README.md                   # Documentation index (active spec vs. reference inputs)
│   ├── adr/                        # Frozen ADRs (C3/C4, SQLite+CSR, Tiered Embeddings, MCP Hygiene) & threat model
│   ├── blueprints/                 # Binding v1 final architecture spec + reference blueprint PDFs
│   ├── plan/                       # Interactive 21-day sprint tracker (implementation-plan.html)
│   └── research/                   # Foundational research PDF (ontograph-research.pdf)
├── manifests/                      # SHA-256 checksummed repo scale & dataset split manifests
├── receipts/                       # Archived stage verification receipts (receipts/stage_<N>.json)
└── tests/                          # 18-category QA suite + mutation & negative-control checks
```

---

## Implementation Roadmap (Stages 0–9)

Every stage closes only with a reproducible verification receipt (`receipts/stage_<N>.json`):

- [ ] **Stage 0 — Research & ADRs:** Freeze ADRs (`001`–`004`), threat model, SHA-256 repo/dataset manifests, and `LeakageAuditor` negative-control checks.
- [ ] **Stage 1 — Repository Intelligence:** Build `WorkspaceJail`, parallel Tree-sitter CST extractors, 6-strategy confidence resolver, SQLite WAL + FTS5 + `mmap` CSR storage, and incremental watcher.
- [ ] **Stage 2 — Diagnostic Distiller & Retrieval Baseline:** Build streaming Drain3/stack/VLQ/redactor pipeline, Tier-1 `blink-code-16M-int8` + Tier-2 lazy ONNX, Four-Lane selector, and LightGBM C4 baseline.
- [ ] **Stage 3 — Leakage-Audited Training Data:** Build scrubbed bare-mirror Git pool (`SWE-rebench`, `Multi-SWE-RL`, `BeetleBox`), graded causal labels, 5-stratum hard negatives + 10% no-gold stratum, and deterministic shards.
- [ ] **Stage 4 — GNN Training & 7-Arm Ablation:** Train `Rel-GATv2-Res`, run 7-arm causal ablation + `PathSwap` diagnostics, export `.npz`, verify `atol < 1e-5` parity with SciPy CSR, and evaluate the C3 vs C4 activation gate.
- [ ] **Stage 5 — Prefix-Cache-Safe Context Packer:** Implement byte-exact verbatim anchor spans, session deduplication, `structured_mode="off|compact"`, and `<untrusted_*>` quarantine.
- [ ] **Stage 6 — MCP SDK v2 Server & Multi-Host CLI:** Build 5-tool `MCPServer` (stdio + loopback Streamable HTTP) and `ontograph init` rules/hooks for Claude Code, Cursor, VS Code Copilot, and Antigravity.
- [ ] **Stage 7 — Systems & Level-3 Agent Benchmarks:** Execute 4-core / 8 GB cgroup benchmarks (100–50K repos), 12-scenario stress suite, and cache-isolated Level-3 evaluation (`SWE-bench Multilingual`, `SWE-bench Pro V2`, `ContextBench`, `ARB`).
- [ ] **Stage 8 — Cross-OS Packaging & Hardening:** Ship reproducible wheels (`uv build`), CycloneDX SBOM, permissive-license audit, `ontograph doctor`, and design-partner pilot onboarding.
- [ ] **Stage 9 — Replication & Telemetry:** Publish single-command replication scripts and privacy-audited pilot telemetry reports.

---

## Mandatory Release Gates & Measurement Honesty

All live-repository timings and end-to-end agent metrics remain **unmeasured** until Stage 7 executes on pinned checkouts under 4-core / 8 GB resource caps. Mandatory gates to pass before release:

| Metric | Mandatory Release Gate (Fail = Block) | Competitive Target |
| --- | --- | --- |
| **Verified Issue Resolution** | Non-inferior (`LCB_0.95 > -2.0 pp` vs unmodified agent) | `+3 pp` to `+8 pp` on unfamiliar multi-file repos |
| **End-to-End Billed CPS** | `<= -10%` on multi-file repos (`0.05x–0.10x` cache read) | `-20%` to `-35%` billed CPS |
| **Candidate Recall (`K = 200`)** | `>= 85%` All-Gold (`LocBench` & `SWE-bench Multilingual`) | `>= 92%` All-Gold; `0%` Lane 1–2 displacement |
| **Warm `locate_bug` Latency** | `p95 < 500 ms` (5K) / `< 1,200 ms` (50K) | `p50 < 150 ms`, `p95 < 350 ms` (5K) / `< 700 ms` (50K) |
| **GNN-Only CPU Inference** | `p95 < 100 ms` (`N = 512`) | `p50 < 30 ms` (`20.82 ms` measured in synthetic microbench) |
| **Initial Indexing (4c / 8 GB)** | First usable `< 5 s` (5K) / `< 30 s` (50K); Full `< 30 s` (5K) / `< 180 s` (50K) | Full `< 15 s` (5K) / `< 90 s` (50K) |
| **Single-File Incremental Edit** | `p95 < 250 ms` | `p50 < 60 ms`, `p95 < 120 ms` |
| **Peak / Warm RAM (50K Files)** | `< 1.5 GB` peak / `< 600 MB` warm | `< 750 MB` peak / `< 300 MB` warm |
