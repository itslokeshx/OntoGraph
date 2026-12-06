# OntoGraph: Ontology-Guided Heterogeneous Code Graph & AST Context Pruning MCP Engine

**Authors:** Lokesh A, Jai Bharath T, Jagannathan M, Mohan Raj E  
**Institution:** Department of Computer Science and Engineering, University College of Engineering, Kanchipuram  
**Guide:** Dr. G. Mani  
**Project Version:** v1.0.0 (Stages 01–05 Completed)

---

## 1. Abstract

Modern Large Language Model (LLM) coding agents struggle with repository-scale software engineering because they lack a persistent structural map of the codebase. Instead, they issue repeated lexical `grep` and file-read tool calls that inflate token consumption, increase latency, and degrade reasoning quality through context dilution. Existing neural fault localization approaches such as BugCerberus (*IEEE TSE*, April 2026) mitigate localization errors using multi-stage fine-tuned 8B LLMs (24B parameters total requiring A100-class GPUs), making them impractical for local developer laptops.

We present **OntoGraph**, a local, offline-capable code intelligence and Model Context Protocol (MCP) engine built on a lossless multi-language Tree-sitter code ontology (SQLite schema 8). OntoGraph combines identifier-aware BM25 retrieval, cached frozen `all-MiniLM-L6-v2` (384-d) semantic embeddings, deterministic PageRank centrality, multi-language diagnostic extraction, and a compact **777,538-parameter** (3.02 MB) 2-layer Heterogeneous Graph Attention Network (`HeteroConv` + `GATv2Conv`) trained with multi-positive listwise softmax loss over `<= 300`-node 2-hop ego-graphs. Ranked files pass through a deterministic AST Context Pruner that preserves the top editable target file verbatim while collapsing supporting neighbors into compact structural skeletons under a strict token budget.

On a zero-leakage frozen evaluation split of 29 eligible `SWE-bench_Lite` test issues across five real repositories (`flask`, `requests`, `seaborn`, `pylint`, `pytest`), 2-hop ontology expansion lifted candidate `gold_in_graph_rate` from **72.41%** to **100.00%**, and the Heterogeneous GNN improved **Recall@5 from 0.5517 to 0.7931 (+0.2414)** and **MRR from 0.4157 to 0.5931 (+0.1774)** over the strongest hybrid+graph baseline while running in **8.22 ms warm median CPU latency**. On a strictly repository-disjoint 17-issue validation split across four unseen repositories, the GNN improved **Recall@1 from 0.4118 to 0.6471** and **MRR from 0.6313 to 0.7548**. The AST Context Pruner achieved **85.98% median retrieved-context token reduction** vs. naive full-file slices (51,910 → 5,393 tokens) and **98.31% reduction** vs. full repositories (739,362 tokens). Live paid-API LLM session resolution benchmarks are prepared via a reproducible `mini-SWE-agent` harness and explicitly reported as pending API credentials.

---

## 2. Problem Statement & Research Motivation

AI coding assistants (Cursor, VS Code Copilot, Cline) excel at synthesizing patches once the faulty file is in context, yet routinely expend 8–15 exploratory tool calls and tens of thousands of input tokens locating relevant files in 100+ file repositories. Naive full-repository stuffing fails due to context-window cost, latency, and "lost-in-the-middle" degradation, while aggressive token-level text compressors risk deleting exact syntax required for valid unified diffs.

The core research question of OntoGraph is: **Can a lossless local code ontology paired with a sub-million-parameter Heterogeneous GNN and verbatim-preserving AST context pruner provide high-recall localization and 70–95% retrieved-context compression on an ordinary CPU laptop over MCP?**

---

## 3. Related Work

- **BugCerberus (Primary Base Paper):** J. Chang, X. Zhou, L. Wang, D. Lo, and B. Li, *"Bridging Bug Localization and Issue Fixing: A Hierarchical Localization Framework Leveraging Large Language Models,"* *IEEE Transactions on Software Engineering (TSE)*, Vol. 52, No. 4, pp. 1531–1548, April 2026 (DOI: `10.1109/TSE.2026.3668601`). BugCerberus trains three `Llama-3-8B-Instruct` checkpoints (24B total parameters, ~30 hours on an A100-40GB GPU) in a hard-gated cascade. OntoGraph targets Pareto efficiency: ~778K trainable GNN parameters (~30,000× smaller), `<10 ms` CPU inference, and multi-language full-stack coverage (JS/TS/TSX/React/Express/Python/Go/Java/Rust).
- **HetFL:** X. Chen et al., *IEEE TSE*, Vol. 50, No. 11, pp. 2884–2905, Nov. 2024 (DOI: `10.1109/TSE.2024.3454605`) — establishes heterogeneous graph neural modeling for software fault localization.
- **LongCodeZip:** Y. Shi et al., *40th IEEE/ACM ASE*, Nov. 2025 (DOI: `10.1109/ASE63991.2025.00020`) — achieves 4.3×–5.6× single-file code compression.
- **Skip the Compressor:** X. Yang et al., Oct. 2026 (`arXiv:2610.21073`) — demonstrates that keeping pre-routed target files **verbatim** outperforms blind compression of entire contexts, directly motivating OntoGraph's Top-1 verbatim + neighbor-skeleton pruning policy.
- **Production Context Engines:** Aider RepoMap (PageRank over symbol tags), Cursor Merkle-tree incremental indexing, Serena MCP, and SWE-Pruner (`arXiv:2601.16746`).

---

## 4. System Architecture

OntoGraph follows a modular, local-first 4-layer architecture without microservices or external databases:

1. **Stage 01 — Lossless Multi-Language Ontology (`indexer/`, SQLite Schema 8):** Tree-sitter parsing across 18 configured languages (`python`, `javascript`, `typescript`, `tsx`, `java`, `go`, `cpp`, `rust`, plus defs/file-tier languages), byte-for-byte lossless source archival, SHA-256 Merkle incremental sync, trusted (`conf >= 0.5`) vs. speculative edge views, pre-`base_commit` git co-change mining, and full-stack web linking (`RENDERS`, `UI_BINDS_HANDLER`, `FETCHES_API_ROUTE`, `HANDLES_ROUTE` for React/JSX, Express, FastAPI, and Next.js).
2. **Stage 02 — Hybrid Retrieval & 2-Hop Ego-Graph Slicer (`engine/features.py`, `engine/traceback.py`, `engine/ranker.py`, `engine/ego_slicer.py`):** Identifier-aware BM25 (`camelCase` / `snake_case`), frozen `all-MiniLM-L6-v2` (384-d) embeddings cached in a sidecar SQLite database (`.cache.db.features.db`) keyed by `(entity_key, content_hash)`, deterministic PageRank over trusted edges, multi-language stack-trace extraction, and `<= 300`-node 2-hop heterogeneous ego-graph construction.
3. **Stage 03 — Heterogeneous GNN Reranker (`engine/gnn_model.py`, `models/ontograph_gnn.pt`):** 2-layer `HeteroConv` (`GATv2Conv`, `hidden_dim=128`, `4` heads, residual LayerNorm, `777,538` trainable parameters) over 2 node types (`File`, `Symbol`) and 10 typed relations, with a learnable baseline-residual scoring head trained via multi-positive listwise softmax loss.
4. **Stage 04 — AST Context Pruner, RepoMap & MCP Server (`engine/pruner.py`, `engine/repomap.py`, `mcp_server/server.py`):** Token-budgeted `tiktoken:cl100k_base` pruner (Top-1 verbatim target + prefix-stable neighbor skeletons + blast-radius FENCE + explicit `budget_overflow` detection), Personalized PageRank RepoMap for general non-bug tasks, and a local `stdio` MCP server exposing `localize_and_prune` and `get_repo_context`.

---

## 5. Experimental Methodology & Zero-Leakage Protocol

### 5.1 Dataset Construction (`reports/stage02/`)
- **Frozen Final Evaluation Split (`frozen_eval_manifest.json`):** 30 `SWE-bench_Lite` test issues across 5 real repositories (`pallets/flask`: 3, `psf/requests`: 6, `mwaskom/seaborn`: 4, `pylint-dev/pylint`: 6, `pytest-dev/pytest`: 11). One issue whose gold file was newly created in the fix patch was explicitly logged as ineligible, yielding **29 eligible issues**. Frozen before GNN development and never used for tuning.
- **Repository-Disjoint Validation Split (`val_manifest.json`):** 17 `SWE-bench_Lite` dev issues across 4 completely unseen repositories (`marshmallow-code/marshmallow`: 2, `pylint-dev/astroid`: 5, `pvlib/pvlib-python`: 5, `pydicom/pydicom`: 5).
- **Training Split (`train_manifest.json`):** 56 non-Lite `SWE-bench` issues strictly excluding all 300 `SWE-bench_Lite` test IDs, all validation IDs, all overlapping `(repo, base_commit)` snapshots, and duplicate problem hashes.
- **Leakage Audit (`reports/stage02/leakage_audit.json`):** Verified `0` ID overlap across all splits, `0` repo overlap between `val` and `frozen_eval`, exact `base_commit` checkout (`git rev-parse HEAD == base_commit`), and `git log` strictly before `base_commit` (`include_base=False`) for co-change edges.

---

## 6. Verified Experimental Results

### 6.1 Stage 01 — Lossless Graph Foundation (Frozen at `6a7ea73`)
- **Automated Regression Suite:** 126/126 tests passing (`0` skipped).
- **Trusted-Edge Precision (`conf >= 0.5`):** **60/60 (100.0%)** combined (20/20 human-verified Rust/Go `--seed 3` + 40/40 AI-audited schema-8 `--seed 4` across `click`, `express`, `zustand`, `gson`).
- **Frozen-Oracle Recall (100% conditional precision):** Python `100.00%`, Rust `100.00%`, TS (`Zod`) `82.34%`, JS (`Mocha`) `64.15%`, TSX (`Radix`) `62.23%`, Go `58.21%`, Java `58.14%`, C++ `24.12%`.
- **Lossless Storage & Scale:** 100% byte-for-byte source preservation; 5,000-file benchmark in 10.46 s (~94 MiB peak RAM).

### 6.2 Stage 02 — Candidate Coverage (`<= 300`-Node 2-Hop Ego-Graphs)

| Split | Eligible | Pre-Expansion Any-Gold | Post-Expansion & Post-Cap Any-Gold | All-Gold Present | Mean / Max Nodes |
|---|---:|---:|---:|---:|---:|
| Validation (Repo-Disjoint) | 17 / 17 | 94.12% | **100.00%** | 100.00% | 300.0 / 300 |
| Training (Non-Lite) | 56 / 56 | 69.64% | **98.21%** | 96.43% | 300.0 / 300 |
| Frozen Eval (`SWE-bench_Lite`) | 29 / 30 | 72.41% | **100.00%** | 100.00% | 300.0 / 300 |

**Green Gate 02-B (`>= 70%`):** **PASSED** (100.00% on validation and frozen evaluation). Two-hop ontology expansion recovered **+27.59 percentage points** of gold files on the frozen evaluation split that were missed by initial seed retrieval.

### 6.3 Stage 03 — 6-Way Localization Ablation (Frozen 29-Issue `SWE-bench_Lite` Split)

| Ranker Variant | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR |
|---|---:|---:|---:|---:|---:|
| 1. BM25 Only | 0.1379 | 0.3448 | 0.4138 | 0.4828 | 0.2795 |
| 2. MiniLM Semantic Only | 0.1034 | 0.2414 | 0.3103 | 0.3793 | 0.1926 |
| 3. BM25 + MiniLM | 0.2069 | 0.3793 | 0.4828 | 0.4828 | 0.3195 |
| 4. Hybrid Baseline (+PageRank +Traceback) | 0.2759 | 0.4828 | 0.5517 | 0.5862 | 0.4041 |
| 5. Hybrid + 1-Hop Graph Propagation | 0.2759 | 0.5172 | 0.5517 | 0.6207 | 0.4157 |
| 6. **Hybrid + OntoGraph HeteroGNN v1 (778K params)** | **0.4138** | **0.7586** | **0.7931** | **0.8621** | **0.5931** |

- **Primary Gate 03-A (`Recall@5` gain over strongest baseline):** **+0.2414** (`0.5517 → 0.7931`) — **PASSED**.
- **Strictly Repo-Disjoint Validation (17 issues on 4 unseen repos):** `hybrid_graph` `R@1=0.4118, MRR=0.6313` → **HeteroGNN v1** **`R@1=0.6471 (+0.2353), MRR=0.7548 (+0.1235)`**.
- **Training Variant Selection (on Validation):** `gnn_v1_listwise` (`val_MRR=0.7548`, best epoch 15, 47.2 s on 2 CPUs) outperformed `gnn_v2_trace_dropout50` (`val_MRR=0.7475`, best epoch 2) and was selected cleanly before inspecting `frozen_eval`.
- **Zero-Shot Cross-Language Evaluation (Python-trained GNN on unseen JS/TS/TSX/Go/Java fixtures):** Achieved **MRR = 1.0000**, **Hit@1 = 1.0000**, **Recall@5 = 1.0000** across 5 multi-file fixtures (`full_stack_web`, `javascript`, `precision_go`, `precision_java`).

### 6.4 Stage 03 — CPU Deployment Benchmark (Gate 03-B)
- **Hardware:** 2-core x86_64 CPU (`torch.get_num_threads() = 2`)
- **Warm Median Model Inference:** **8.22 ms** (p95: **9.19 ms**, max: **10.04 ms**) — **PASSED** (`< 150 ms` target).
- **Checkpoint Footprint:** **3.02 MB** (`models/ontograph_gnn.pt`), **21.47 ms** cold load.
- **ONNX Export Limitation:** Standard ONNX export does not natively support PyTorch Geometric `HeteroConv`/`GATv2Conv` dynamic scatter over variable-length heterogeneous `edge_index` tensors; native CPU PyTorch inference is verified and retained as the production runtime.

### 6.5 Stage 04 — AST Context Pruning & Token Reduction (29 Frozen `SWE-bench_Lite` Issues)
- **Tokenizer:** `tiktoken:cl100k_base` (`token_budget = 6000`).
- **Median Full Repository Size:** **739,362 tokens**.
- **Median Naive Top-9 Full-File Slice:** **51,910 tokens**.
- **Median OntoGraph Pruned Context:** **5,393 tokens**.
- **Median Retrieved-Context Reduction vs. Naive Slice:** **85.98%** (target: 70–95% — **PASSED**).
- **Median Reduction vs. Full Repository:** **98.31%**.
- **Median Pruning Latency:** **71.93 ms**.
- **Budget-Overflow Safety:** On 11/29 issues where the single Top-1 file exceeded 6,000 tokens, OntoGraph returned explicit `status="budget_overflow"` with `required_budget_tokens` rather than silently truncating editable code.

### 6.6 Stage 05 — Live MERN Silent-UI Bug Demo & Pending Paid-API Benchmark
- **MERN Silent-UI Bug Demo (`scripts/demo_mern_silent_ui.py`):** On a 48-file full-stack React + TypeScript + Express repository (40 distractor modules) with **zero stack trace**, `localize_and_prune` ranked all 5 files of the broken checkout chain in Top 5 (`checkoutClient.ts`, `paymentService.js`, `checkoutController.js`, `CheckoutButton.tsx`, `useCheckout.ts`) and surfaced `FETCHES_API_ROUTE` ↔ `HANDLES_ROUTE` (`conf=0.9`) edges. `get_repo_context` independently ranked the same 5 core checkout files for a promo-coupon feature request.
- **End-to-End Live LLM Agent Token & Patch-Resolution Benchmark:** Harness prepared at `eval/run_mini_swe_agent_eval.py` for the 30 frozen `SWE-bench_Lite` issues (`Standard Agent` vs. `OntoGraph MCP Agent`). **Status: PENDING** (no paid LLM API credentials consumed; zero results fabricated).

---

## 7. Threats to Validity & Known Limitations

1. **Repository Overlap in Train vs. Frozen Eval:** While zero instance IDs, zero `(repo, base_commit)` pairs, and zero problem hashes overlap between `train` (56) and `frozen_eval` (29), both draw from the same 5 repository families. We mitigate this by explicitly reporting the **100% repo-disjoint 17-issue validation split** (`MRR: 0.6313 → 0.7548`, `R@1: 0.4118 → 0.6471`) and zero-shot cross-language evaluation.
2. **Sample Size & Pending Live LLM Evaluation:** Offline localization and retrieved-context compression are measured across 29 frozen `SWE-bench_Lite` issues; live end-to-end agent patch-resolution (`Pass@1`) and total session token savings require executing `eval/run_mini_swe_agent_eval.py` with an LLM API key.
3. **Static Analysis Boundaries:** C++ call recall without `compile_commands.json` remains `24.12%`; dynamic runtime dispatch and reflection cannot be statically resolved, so OntoGraph falls back to lexical + semantic retrieval.
4. **ONNX Export:** PyG heterogeneous scatter ops remain incompatible with standard ONNX; CPU PyTorch runs at 8.22 ms median.

---

## 8. Viva Defense Quick-Reference (11 Core Questions)

1. **Why use a GNN alongside an LLM?** LLMs excel at editing code once it is in context, but are blind to 500-file repositories until files are retrieved. OntoGraph acts as a `<10 ms` structural MRI scanner that eliminates 8–15 blind `grep`/read turns before the LLM edits.
2. **Why a heterogeneous graph?** Codebases contain fundamentally different entity and dependency types (`File`, `Function`, `UIElement`; `CALLS`, `IMPORTS`, `GIT_CO_CHANGE`, `UI_BINDS_HANDLER`, `FETCHES_API_ROUTE`). Separate relation weights in `HeteroConv` let the model distinguish an HTTP route link from a co-change edge.
3. **Why not BM25 alone?** On our frozen 29-issue `SWE-bench_Lite` split, BM25 alone achieved `R@5 = 0.4138` and `MRR = 0.2795`; OntoGraph HeteroGNN reached `R@5 = 0.7931` and `MRR = 0.5931` (+38 percentage points Recall@5).
4. **Why not feed the entire repository to the LLM?** Median full-repo size in our benchmark is **739,362 tokens**—prohibitively expensive, slow, and prone to context-rot degradation.
5. **What is genuinely novel?** Combining a lossless Tree-sitter code ontology (with React/Express/FastAPI/Next.js UI-to-API edges), a 778K-parameter CPU HeteroGNN, and a verbatim-preserving AST context pruner exposed natively over MCP (`stdio`).
6. **How are training labels obtained?** Historically modified files from pre-fix `SWE-bench` patches are used as localization proxies, strictly kept out of input features and never injected into evaluation graphs.
7. **How is data leakage prevented?** `leakage_audit.json` verifies zero ID/commit/hash overlap with `SWE-bench_Lite`, every repo is checked out at exact `base_commit`, and git co-change uses `include_base=False` (`git log` strictly prior to `base_commit`).
8. **How is token reduction measured?** Using `tiktoken:cl100k_base`, distinguishing retrieved-context reduction (**85.98%** vs. naive Top-9 full-file slice; **98.31%** vs. full repo) from total LLM-session reduction (pending live API run).
9. **Does the GNN actually improve ranking?** Yes—both on frozen `SWE-bench_Lite` (`R@5: 0.5517 → 0.7931`, `MRR: 0.4157 → 0.5931`) and on 100% repo-disjoint validation (`R@1: 0.4118 → 0.6471`, `MRR: 0.6313 → 0.7548`).
10. **What happens when graph relationships are missing?** Unsupported languages and unparsed files gracefully degrade to lossless source preservation + BM25 + MiniLM semantic retrieval + verbatim recovery.
11. **Does OntoGraph maintain bug-fixing accuracy?** By preserving the Top-1 editable target file **verbatim** (following *Skip the Compressor*, 2026) and emitting explicit `budget_overflow` alerts instead of silent truncation, OntoGraph protects editing fidelity; full live `Pass@1` verification is prepared in `eval/run_mini_swe_agent_eval.py`.

---

## 9. Conclusion

OntoGraph demonstrates that a specialized, local, sub-million-parameter code graph intelligence engine can deliver substantial localization gains (`Recall@5: 0.5517 → 0.7931`, `MRR: 0.4157 → 0.5931`), sub-10 ms CPU inference (`8.22 ms`), and **85.98% retrieved-context token reduction** while preserving verbatim editable code over MCP. All five roadmap stages, automated tests, datasets, checkpoints, and release artifacts are complete and reproducible.
