# OntoGraph

Local-first, read-only codebase intelligence MCP server for AI coding agents.

Indexes repositories offline into SQLite/FTS5, a content-addressed source cache, and an immutable dependency graph (`OGCSR v1`). Serves compact, evidence-backed Markdown over STDIO or loopback Streamable HTTP — zero external LLM calls, zero PyTorch on the read path, zero repository writes.

[Website](https://ontograph-beta.vercel.app) · [Technical Overview](docs/TECHNICAL_OVERVIEW.md) · [Client Setup](docs/mcp/clients.md) · [Agent Guide](AGENTS.md) · `v1.0.0` · `Python 3.11+` · `MIT`

## Why OntoGraph

- **Pure-NumPy GNN ranking:** `compact_gnn` (`Rel-GATv2`) runs on CPU in `10.54 ms` cold init / `63.36 MiB` RSS with `torch_imported = false`, plus `lgb_tuned` and zero-ML `light_c1` fallbacks.
- **Compact MCP surface:** Default `compact` profile exposes 3 tools (`locate_bug`, batched `inspect_symbol`, `expand_context`) at `2,101 B` (`-58.1%` vs `full` 7-tool `5,017 B`).
- **Zero-spill Markdown:** Capped at `<= 9,800 B` inline with AST branch folding, 1-hop caller/callee bundling, and session anti-churn memory.
- **Polyglot & fast sync:** Tree-sitter ASTs (`Python`, `JS/JSX`, `TS/TSX`), optional Universal Tags (`[grammars]`), passive SCIP discovery, Merkle + git dirty-path sync, and Linux `inotify`.

## Quickstart

Requires **Linux** (or **WSL2** on Windows), Git, Python `3.11+`, and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph
./scripts/install.sh
cd /path/to/your/project
ontograph setup --tool-profile compact --wire-format markdown --install-rules
```

The bare PyPI name `ontograph` is occupied by an unrelated package, so install from source or an offline wheel (`./scripts/install.sh --from dist/ontograph-1.0.0-py3-none-any.whl`). Verify anytime with:

```bash
ontograph doctor --mcp --workspace /path/to/repo
ontograph ui --workspace /path/to/repo
```

Pass `--dynamic` (with `--allowed-root /path/to/projects`) to switch repositories automatically. For best token savings, give your agent a **guided prompt** (e.g., `"Use OntoGraph MCP: call locate_bug once first, trust [COMPLETE] blocks, and stop once verified"`). Contributing with an AI agent? Have it read [`AGENTS.md`](AGENTS.md) first. Supports 13 MCP clients including Antigravity, OpenCode, VS Code, Cursor, Claude Code, Codex, Gemini CLI, and Windsurf.

## Results

| Evaluation | Outcome |
| --- | --- |
| **Held-out bug localization** (`n = 1,892`, seed `42`) | `compact_gnn` `0.6116` `nDCG@10` / `0.8916` `Hit@10` vs `lgb_tuned` `0.6051` and `light_c1` `0.5490` |
| **Pure-NumPy runtime** | `2.44e-6` max diff vs PyTorch · `10.54 ms` cold init · `8.58 ms` warm `locate_bug` p50 |
| **50K sync & polyglot calls** | `13.70 s` cold · `61.6–107.3 ms` 1-file dirty sync · `poly10k`: `5,000` call edges |
| **Live A/B (`nestjs/nest`, `2,761` TS files)** | `-37.0%` cumulative input · `-18.5%` fresh input · `-27.4%` wall time (`100%` accuracy) |
| **Live A/B (`sqlalchemy`, `697` Py files)** | `-14.3%` fresh input · `-14.8%` total tokens · `-10.5%` wall time (`100%` accuracy) |
| **Live A/B (`PostHog`, `73,771` files)** | T1 inline: `-45.7%` cumulative · `-32.0%` fresh · `-31.7%` wall time (`18`-run suite: `-24.0%` fresh, `100%` accuracy) |

*Scope limits:* Final unseen `bed55b4` checks use `n=1` repeat per task (2 tasks per repo), and frozen Phase 3 uses single seed `42`. Full methodology and CIs are in [`reports/phase03/test_final_evaluation.md`](reports/phase03/test_final_evaluation.md), [`reports/phase06_research/frontier_upgrade_final_report.md`](reports/phase06_research/frontier_upgrade_final_report.md), and [`reports/phase07_universal/phase07_final_report.md`](reports/phase07_universal/phase07_final_report.md).

## Limitations

- Core wheel omits trained weights and optional ML packages (`ontograph runtime provision-model` provisions locally; no auto-downloads).
- Verified on Linux (`stdio` default, loopback HTTP); macOS and native Windows NTFS parity remain unverified (use WSL2).
- Deep AST extraction covers `Python`, `JS/JSX`, and `TS/TSX`; other languages use Universal Tags (`[grammars]`) or lexical indexing.

## License

[MIT License](LICENSE) for OntoGraph source code.
