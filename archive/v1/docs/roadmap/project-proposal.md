# OntoGraph

**Ontology-Guided Heterogeneous Code Graph & AST Context Pruning MCP Engine for Token-Efficient AI Coding Agents**

> **Core Thesis:** Deep Learning-Based Software Fault Localization Using Heterogeneous Code Graphs and AST Context Pruning — advancing **[BugCerberus (IEEE TSE, April 2026)](https://www.computer.org/csdl/journal/ts/2026/04/11413828/2eoNmkjiaQw)** by replacing 24B-parameter sequential LLM localizers with a ~1.5M-parameter Heterogeneous GNN, a Palantir-inspired **Object–Link–Action** code ontology, and prefix-cache-safe AST context pruning served over the Model Context Protocol (MCP).

---

## 1. Problem Statement

Modern AI coding agents in IDE editors (Cursor, VS Code, Cline, Claude Code, Antigravity) solve repository-level issues through blind trial-and-error exploration:

1. **Trial-and-Error Token Explosion:** Agents repeatedly invoke `list_dir`, `grep`, and `read_file` across dozens of files, burning **50,000–100,000+ input tokens** and **10–20+ tool-call turns** per bug.
2. **Context Dilution ("Lost in the Middle"):** Stuffing large, unfiltered files into the context window degrades transformer attention, causing wrong edits and multi-turn retries.
3. **Heavy Compute in Existing Research (*BugCerberus*, IEEE TSE 2026):** State-of-the-art repository localization frameworks like *BugCerberus* fine-tune and serve **three separate `Llama-3-8B-Instruct` checkpoints (24B parameters total)** requiring ~30 hours on an A100-40GB GPU, and suffer from **hierarchical error propagation**—strictly gating each stage to the Top-5 candidates from the previous level so any rank-#6 file drops downstream recall to 0%.
4. **Silent & Cross-Stack Blindness:** Plain lexical search (BM25), fixed-chunk Vector RAG, and single-file compressors fail when a bug report shares no keywords with the root cause (e.g., a silent UI failure where *"clicking Save does nothing"* spans React JSX → `onClick` handler → HTTP request → Express/FastAPI controller).

**Goal:** Eliminate trial-and-error file scanning in code editors by localizing exact target files and dependencies locally on CPU in **<150 ms** (with **zero generative LLM tokens spent on search**) and delivering a **70–95% smaller, prefix-cache-safe context slice** in a single MCP call—while also accelerating general non-bug feature development.

---

## 2. Literature Positioning & Advancement Over Base Paper

| Dimension | Primary Base Paper: *BugCerberus* (IEEE TSE, Apr 2026) | **OntoGraph (Proposed System)** |
| :--- | :--- | :--- |
| **Problem** | Repository-level bug localization from issue reports for automated fixing | Repository-level bug localization + general coding context for live IDE agents |
| **Dataset & Scope** | `SWE-bench` / `SWE-bench Lite` (Python) | `SWE-bench Lite` (Python) + Tier-1 MERN (`JS`/`TS`/`JSX`/`TSX`) |
| **Static Analysis** | Directory tree, call chains, extended PDG slicing | **Tree-sitter Code Ontology** (Objects + Typed Links) + Merkle incremental sync |
| **Model Footprint** | **3 × `Llama-3-8B-Instruct` (24B params total)**, A100-40GB (~30h) | **~1.5M Heterogeneous GNN** + **22M–33M Embedder** (~700× smaller, Colab T4 trainable) |
| **Cascade Behavior** | Hard Top-5 sequential gate (Rank #6 → 0% downstream recall) | **Joint 2-hop ego-graph message passing** across all node/edge types concurrently |
| **Context Delivery** | Offline linearized slices to *Agentless* | **Verbatim-Target + 1-Line AST Neighbor Masking** over **FastMCP** (`<150 ms` CPU) |
| **Evaluation** | `Recall@K`, `MAP`, `MRR`, `Agentless Pass@1` | Same localization & repair metrics + **Input/Cached/Output Tokens**, **Tool Calls**, **Latency** |

### Supporting Literature Roles
* **HetFL ([IEEE TSE, Nov 2024](https://ieeexplore.ieee.org/document/10666908), `10.1109/TSE.2024.3454605`):** Methodological inspiration for multi-relational heterogeneous code graph attention (without HetFL's 35-day dynamic test-coverage preprocessing).
* **LongCodeZip ([IEEE/ACM ASE, Nov 2025](https://conf.researchr.org/details/ase-2025/ase-2025-papers/121/LongCodeZip-Compress-Long-Context-for-Code-Language-Models), `10.1109/ASE63991.2025.00020`):** Code context compression baseline; OntoGraph addresses its single-file limitation via GNN repository routing.
* **Skip the Compressor ([arXiv, Oct 2026](https://arxiv.org/html/2610.21073v1)):** Empirical proof on 300 SWE-rebench issues that deleting tokens *inside* editable target files breaks diff quoting—motivating OntoGraph's strict **Verbatim Target + Pruned Neighbors** rule.
* **Aider RepoMap & Cursor Merkle Indexing ([Aider](https://aider.chat/2023/10/22/repomap.html), [Cursor](https://cursor.com/blog/secure-codebase-indexing)):** Adapted for OntoGraph's incremental SHA-256 index sync and Personalized PageRank general-coding mode.

---

## 3. Core Approach: The Code Ontology (Objects, Links, Actions)

Inspired by Palantir's Ontology paradigm, OntoGraph maps a raw repository into structured, queryable **Objects**, **Links**, and **Actions** stored in a local SQLite database (`.cache.db`) rather than flat text chunks.

### 3.1 Objects (5 Typed Graph Nodes)
1. **`File`:** Module path, language, SHA-256 Merkle hash, token count, and blast-radius centrality.
2. **`Function` / `Component`:** Python `def` / `async def` / methods, React components, Express handlers, nested closures, exact line spans, and 1-line AST signatures.
3. **`UI_Literal`:** Rendered UI labels and interactive elements (e.g., `<button onClick={handleSave}>Save</button>`) extracted from JSX/TSX.
4. **`API_Route`:** Normalized endpoint paths (e.g., `POST /api/checkout`, `@app.put("/settings")`) bridging frontend callers and backend controllers.
5. **`Test`:** Unit/integration test functions linked to target modules.

### 3.2 Links (6 Typed Semantic Edges)
1. **`DEFINES` / `IMPORTS`:** File-to-symbol ownership and cross-file module imports.
2. **`CALLS`:** Interprocedural caller-to-callee edges resolved across files.
3. **`UI_BINDS_HANDLER`:** Links a `UI_Literal` (button/form) to its event handler (`onClick`, `onSubmit`).
4. **`FETCHES_API_ROUTE`:** Cross-stack edge linking frontend `fetch`/`axios` calls to matching backend `API_Route` handlers.
5. **`GIT_CO_CHANGE`:** Historical co-modification weights mined from `git log`.
6. **`BUG_MEMORY`:** Persistent learning edge recording verified `(issue_fingerprint → root_cause_file)` pairs from past resolved runs.

### 3.3 Actions (2 Dual-Mode MCP Tools)
* **`localize_and_prune(issue_text, error_trace?, zoom_level?)`** — **Bug & Issue Mode:** Uses the Heterogeneous GNN + AST Pruner to pinpoint buggy files and deliver minimal, verbatim-target context.
* **`get_repo_context(task_query, active_files?, token_budget?)`** — **General Coding Mode (No Bug Required):** Runs **Personalized PageRank** over the exact same SQLite symbol/import/route graph to return a compact architectural RepoMap for new feature development or refactoring.

---

## 4. Deep-Dive Architecture & Token-Efficiency Mechanics

```text
[Codebase: Python / MERN / Polyglot]
       │
       ▼  (1) Incremental Merkle-Tree + Tree-sitter Indexer (Pure Code, CPU)
[.cache.db: Typed Objects + Typed Links + BM25 + 22M Embeddings + bug_memory]
       │
       ├──────────────────────────────────────────────────────┐
       ▼ (Mode A: Bug / Silent UI Issue)                      ▼ (Mode B: General Coding)
(2) Traceback + BM25 + MiniLM Seeds                    Personalized PageRank
       │                                                      │
       ▼                                                      │
(3) 2-Hop Failure-Seeded Ego-Subgraph (~150-300 nodes)        │
       │                                                      │
       ▼                                                      │
(4) ~1.5M Heterogeneous GNN (<150 ms CPU, Zero LLM Tokens)    │
       │                                                      │
       ▼                                                      ▼
(5) Prefix-Cache-Safe AST Pruner (Zoom 0/1/2 + Verbatim Top-K + 1-Line Neighbor Sigs + FENCE)
       │
       ▼  (1-Call FastMCP Response over localhost:4040)
[IDE Coding Agent: Cursor / VS Code / Cline / Antigravity] ──► Minimal Unified Diff
       │
       └──► On Green Tests: Write (issue_fingerprint -> root_cause_file) to bug_memory
```

### Key Algorithmic & Token-Engineering Innovations
1. **Zero Generative LLM for Search ("Code Nodes, Not Models"):**
   * All AST parsing, Merkle hashing, stack-trace regex extraction, BM25 scoring, and signature masking execute as deterministic Python code—zero LLM latency or variance during retrieval.
   * Dense semantic bridging (essential when bug reports use natural language like *"Save button does nothing"*) is handled by a tiny **22M–33M local embedder** (`all-MiniLM-L6-v2` or `bge-small-en-v1.5`, ~90 MB RAM, ~15 ms) initializing node features $X_v$.
2. **Joint Heterogeneous GNN Ranking (~1.5M Params):**
   * Slices a **2-hop ego-network** (~150–300 nodes) around initial seeds and runs relation-specific graph attention across `CALLS`, `IMPORTS`, `UI_BINDS_HANDLER`, `FETCHES_API_ROUTE`, `GIT_CO_CHANGE`, and `BUG_MEMORY` edges concurrently.
   * Trained with **Listwise Ranking Loss** on Colab T4 (~45 mins) and exported for `<150 ms` CPU inference.
3. **Verbatim-Target + Active-Edge Neighbor Stripping:**
   * Top-ranked target file(s) are returned **100% verbatim** so the IDE agent can quote exact lines for clean unified diffs.
   * Surrounding 1-hop caller/callee files are stripped via Tree-sitter down to **1-line AST signatures** along active GNN edges (removing dead branches, comments, and unrelated sibling functions).
4. **3-Level Progressive Graph Zoom (`Zoom 0 / 1 / 2`):**
   * **Zoom 0 (High GNN Confidence):** Top-1 file verbatim + 1-line callee signatures (~800–1,200 tokens).
   * **Zoom 1 (Ambiguous Margin):** Top-3 files verbatim + 1-line neighbor signatures (~1,800–2,800 tokens).
   * **Zoom 2 (Stall Escalation):** Triggered automatically only if the IDE agent hits the **exact same error fingerprint twice**, expanding context to 2-hop neighbors.
5. **Prefix-Cache-Safe Canonical Ordering:**
   * Exposes a **fixed MCP tool schema** (preserving the IDE's system-prompt cache) and orders output **stable-first**: alphabetical repo skeleton → 1-hop signatures → volatile verbatim target file + current error at the end.
6. **Blast-Radius `FENCE` & Unified-Diff Output Constraint:**
   * Computes caller in-degree from the SQLite call graph (`Isolated` vs. `Shared Utility`) and emits an explicit `FENCE: edit [target_file] only` + `output unified diff only` directive, cutting expensive output tokens and preventing scope creep.

---

## 5. Step-by-Step Working Walkthroughs

### Scenario A: Crash / Stack-Trace Bug (Python / `SWE-bench Lite`)
1. The IDE agent receives a failing test traceback and invokes `localize_and_prune(issue_text, trace)`.
2. OntoGraph parses `File "...", line N`, extracts the 2-hop call subgraph, and runs the Heterogeneous GNN.
3. Even if the crash occurs in `handler.py` due to bad data from `validator.py` (2 hops upstream), relation-specific message passing elevates `validator.py` into Top-2.
4. OntoGraph returns `validator.py` verbatim + 1-line signatures of `handler.py` in ~1,500 tokens. The agent generates a valid unified diff in **1 turn**.

### Scenario B: Silent UI / Full-Stack Issue (MERN Stack — Zero Stack Trace)
1. User reports: *"Clicking the Checkout button on the cart page does nothing."*
2. `MiniLM` + BM25 match `UI_Literal("Checkout")` in `CartSummary.tsx`.
3. GNN message passing traverses `UI_BINDS_HANDLER` → `handleCheckout()` → `FETCHES_API_ROUTE("/api/checkout")` → `orderController.js` → `stockService.js`.
4. OntoGraph returns the exact connected frontend handler and backend route verbatim while masking 200+ unrelated MERN files to 1-line signatures.

### Scenario C: General Feature Work (No Bug)
1. Developer asks the agent: *"Add rate limiting to the auth routes."*
2. Agent calls `get_repo_context("rate limiting auth routes")`—Personalized PageRank returns a ~1,200-token structural RepoMap of `middleware/`, `routes/auth.*`, and `app.py`/`server.js` signatures so the agent writes idiomatic code immediately.

---

## 6. Complete Tech Stack

| Layer | Technology / Library | Purpose |
| :--- | :--- | :--- |
| **AST & Multi-Language Parsing** | `tree-sitter`, `tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`, `tree-sitter-tsx` | Language-agnostic AST extraction, UI/route linking, and signature masking |
| **Incremental Sync & Storage** | `SQLite` (`.cache.db`), `hashlib` (SHA-256 Merkle tree), `GitPython` | Persistent Object–Link–Action ontology, git co-change mining, and `bug_memory` |
| **Feature Initialization** | `rank_bm25`, `sentence-transformers` (`all-MiniLM-L6-v2` / `bge-small-en-v1.5`) | Lexical + semantic node feature vectors (~90 MB RAM, CPU-fast) |
| **Deep Learning Core** | `PyTorch`, `PyTorch Geometric` (`HeteroConv` / `GATv2Conv`), `ONNX Runtime` | ~1.5M-parameter Heterogeneous GNN trained on Colab T4, `<150 ms` CPU inference |
| **General Coding Ranker** | `NetworkX` / `SciPy` (Personalized PageRank) | Token-budgeted architectural RepoMap for non-bug coding tasks |
| **MCP Daemon & API** | `FastMCP`, `FastAPI`, `Uvicorn` (`localhost:4040`) | Editor-agnostic MCP server for Cursor, VS Code, Cline, and Antigravity |
| **Observability Studio** | `React`, `Tailwind CSS`, `D3.js` | Live call-graph attention weights, token savings telemetry, and diff preview |
| **Benchmarking** | `SWE-bench Lite`, `Agentless` harness | Reproducible localization, token-efficiency, and `Pass@1` evaluation |

---

## 7. Repository Structure

```text
ontograph/
├── indexer/
│   ├── merkle_sync.py          # Incremental SHA-256 Merkle tree diffing
│   ├── graph_store.py          # SQLite Object-Link-Action schema & bug_memory
│   └── plugins/
│       ├── base.py             # Abstract language extractor interface
│       ├── python_plugin.py    # Python AST, calls, imports, FastAPI/Django routes
│       ├── mern_tsx_plugin.py  # React JSX/TSX UI literals, handlers, Express/Axios routes
│       └── fallback_plugin.py  # File-level embedding + co-change fallback
├── engine/
│   ├── ego_slicer.py           # Traceback parser + BM25/MiniLM seeds + 2-hop subgraph
│   ├── hetero_gnn.py           # ~1.5M PyTorch Geometric Heterogeneous GNN + Listwise Loss
│   ├── repomap_ranker.py       # Personalized PageRank for get_repo_context
│   └── train_colab.ipynb       # Google Colab T4 training pipeline -> CPU checkpoint
├── mcp_server/
│   ├── ast_pruner.py           # Verbatim-target, 1-line masking, Zoom 0/1/2, cache-safe packer
│   └── server.py               # FastMCP + FastAPI daemon (localhost:4040)
├── studio/                     # React + Tailwind + D3.js Observability Dashboard
├── eval/
│   ├── bench_swebench.py       # 30-50 issue SWE-bench Lite evaluation & ablation runner
│   └── mern_ui_cases/          # Silent UI & cross-stack bug test suite
├── pyproject.toml
└── README.md
```

---

## 8. Setup, Usage & IDE Integration

### 8.1 Installation & Indexing
```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph
pip install -e .

# Index any Python or MERN repository into .cache.db
ontograph index /path/to/your/repo
```

### 8.2 Start the MCP Coprocessor Daemon
```bash
# Starts FastMCP + Observability Studio on localhost:4040
ontograph serve --repo /path/to/your/repo --port 4040
```

### 8.3 Connect to Cursor / VS Code / Cline (`mcp.json`)
```json
{
  "mcpServers": {
    "ontograph": {
      "command": "ontograph",
      "args": ["mcp", "--repo", "${workspaceFolder}"]
    }
  }
}
```

---

## 9. Evaluation & Benchmark Plan

Evaluated on **30–50 real Python issues from `SWE-bench Lite`** plus a **MERN silent-UI bug suite**:

### Baselines Compared
1. **Raw IDE Agent (Uncompressed):** Standard trial-and-error `grep` / `read_file` exploration.
2. **BM25 / Plain Vector RAG:** Lexical or fixed-chunk retrieval under the same token budget.
3. **Single-File Compressor Only (*LongCodeZip*-style):** Perplexity/entropy compression without GNN routing or verbatim-target protection.
4. **BugCerberus Reference (IEEE TSE 2026):** 3 × `Llama-3-8B-Instruct` hierarchical LLM baseline.
5. **OntoGraph (Proposed):** Heterogeneous GNN + Prefix-Cache-Safe Verbatim/AST Pruning over MCP.

### Target Metrics & Ablations
* **Localization Accuracy:** File & Function `Recall@1`, `Recall@3`, `Recall@5`, `MAP`, `MRR`.
* **Token & Cost Efficiency:** Total Input Tokens/issue, Prompt-Cache Hit Rate (%), Output Tokens/issue, Agent Tool-Call Count, and CPU Inference Latency (ms).
* **Repair Effectiveness:** Patch-Apply Rate (%) and `Pass@1` Resolved Rate (%).
* **Ablation Studies:** (a) Without Heterogeneous Call/Route Edges, (b) Without Relation Attention, (c) Compressing Top-1 target vs. Verbatim-Target, (d) Without Zoom 0/1/2 & `bug_memory`.

---

## 10. References

1. J. Chang, X. Zhou, L. Wang, D. Lo, and B. Li, *"Bridging Bug Localization and Issue Fixing: A Hierarchical Localization Framework Leveraging Large Language Models" (BugCerberus)*, **IEEE Transactions on Software Engineering (TSE)**, Vol. 52, No. 4, pp. 1531–1548, April 2026. DOI: `10.1109/TSE.2026.3668601` ([IEEE CSDL](https://www.computer.org/csdl/journal/ts/2026/04/11413828/2eoNmkjiaQw)).
2. X. Chen et al., *"HetFL: Heterogeneous Graph-Based Software Fault Localization,"* **IEEE Transactions on Software Engineering (TSE)**, Vol. 50, No. 11, pp. 2884–2905, Nov. 2024. DOI: `10.1109/TSE.2024.3454605`.
3. Y. Shi et al., *"LongCodeZip: Compress Long Context for Code Language Models,"* **Proc. 40th IEEE/ACM ASE**, Nov. 2025. DOI: `10.1109/ASE63991.2025.00020` ([ASE 2025](https://conf.researchr.org/details/ase-2025/ase-2025-papers/121/LongCodeZip-Compress-Long-Context-for-Code-Language-Models)).
4. X. Yang et al., *"Skip the Compressor: Coding Agents Fix More Issues When They Pick Whole Files,"* Oct. 2026 ([arXiv](https://arxiv.org/html/2610.21073v1)).
