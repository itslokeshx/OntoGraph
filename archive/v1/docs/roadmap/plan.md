Here is your clean, end-to-end **14-week execution plan** to build, train, benchmark, and open-source **OntoGraph**—with a strict deterministic **"Done = Green"** check at the end of every phase so nothing drifts.

1. **Phase 1 — Universal Code Ontology Indexer:** Weeks 1–2 • Pure Python + SQLite.
   Build `indexer/` using **[tree-sitter-language-pack](https://pypi.org/project/tree-sitter-language-pack/)** (371 languages) + `merkle_sync.py` (SHA-256 incremental diffing) + `graph_store.py` (SQLite `.cache.db`) + thin web UI/API route enricher + `GitPython` co-change mining. Precompute `BM25`, `NetworkX` PageRank centrality, and frozen 384-d **[all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)** vectors on every node.
   **Green Check:** Indexing a 500-file Python or MERN repo finishes in under 5 seconds; editing 1 file re-indexes in under 100 ms; SQLite shows connected `CALLS` and `FETCHES_API_ROUTE` edges.

2. **Phase 2 — Multi-Language Ego-Graph Dataset Builder:** Weeks 3–4 • SWE-bench + Multi-SWE-bench.
   Write `eval/build_dataset.py` to pull **[princeton-nlp/SWE-bench](https://huggingface.co/datasets/princeton-nlp/SWE-bench)** (strictly excluding `SWE-bench_Lite` IDs) and **[ByteDance-Seed/Multi-SWE-bench](https://huggingface.co/datasets/ByteDance-Seed/Multi-SWE-bench)** (Java, TS, JS, Go, Rust, C, C++), plus 25–30 MERN silent-UI bug cases. For each issue, parse the gold `patch` diff to label true buggy functions/files (`y = 1`), slice a 2-hop ego-graph (~150–300 nodes), and save `.pt` graph tensors.
   **Green Check:** At least 800–1,500 clean multi-language ego-graphs saved with zero `SWE-bench_Lite` leakage and 90%+ gold-file presence inside the 2-hop ego-graph.

3. **Phase 3 — Train & Export the Universal Heterogeneous GNN:** Weeks 5–6 • Free Google Colab T4.
   Implement `engine/hetero_gnn.py` (~1.5M params, 2-layer `HeteroConv` with `GATv2Conv` + reverse edges + residual LayerNorm) and train on Colab T4 using **Listwise Ranking Loss + Focal Loss**, hard negative mining, and **50% Trace Dropout** (so it excels on silent/UI bugs). Export the best validation-MRR model to `ontograph_gnn.pt` and INT8 `ontograph_gnn.onnx`.
   **Green Check:** Validation `Recall@5` clearly beats BM25 and frozen-MiniLM baselines; local laptop CPU inference runs in under 150 ms per ego-graph with under 350 MB RAM.

4. **Phase 4 — Dual-Mode AST Pruner & FastMCP Daemon:** Weeks 7–9 • FastMCP + Tree-sitter.
   Build `mcp_server/ast_pruner.py` (Verbatim Top-K + 1-line active-edge neighbor masking + Zoom 0/1/2 + prefix-cache-safe ordering + blast-radius `FENCE` + unified-diff directive) and `engine/repomap_ranker.py` (Personalized PageRank for general non-bug coding). Expose `localize_and_prune` and `get_repo_context` via `FastMCP` (`localhost:4040`) plus the SQLite `bug_memory` learning edge.
   **Green Check:** Connect Cursor / VS Code to `ontograph mcp`; verify 1-call bug localization cuts context tokens by 70–95%, keeps Top-1 target verbatim, and passes a live MERN broken-button demo.

5. **Phase 5 — Observability Studio Dashboard:** Weeks 10–11 • React + Tailwind + D3.js.
   Build `studio/` on `localhost:4040` displaying the live 2-hop heterogeneous ontology graph with glowing GNN attention weights, token savings meter (raw vs. pruned vs. cached), Zoom level indicator, and unified diff viewer.
   **Green Check:** Triggering a live MCP call from Cursor/VS Code updates the D3.js graph and token telemetry in real time with zero manual refresh.

6. **Phase 6 — Full Benchmarks, Ablations & Open-Source Release:** Weeks 12–14 • Hugging Face + GitHub + IEEE Report.
   Run final evaluations on **[princeton-nlp/SWE-bench_Lite](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Lite)** (30–50 Python issues against Raw IDE Agent, BM25/RAG, LongCodeZip-style compression, and **[BugCerberus](https://www.computer.org/csdl/journal/ts/2026/04/11413828/2eoNmkjiaQw)**) and **[ByteDance-Seed/Multi-SWE-bench_mini](https://huggingface.co/datasets/ByteDance-Seed/Multi-SWE-bench_mini)** (cross-language `Recall@K` & `MRR` across 8 languages), plus 4 ablation rows. Publish `ontograph-gnn-v1` on Hugging Face, release `OntoGraph` (MIT) on GitHub/PyPI, and finalize your IEEE report & viva deck.
   **Green Check:** Reproducible benchmark tables, public GitHub + Hugging Face links live, and end-to-end viva demo runs cleanly offline on CPU.
