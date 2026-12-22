# OntoGraph

**Local-first, read-only codebase intelligence and MCP server for AI coding agents.**

OntoGraph indexes your repository locally into SQLite/FTS5 and a binary dependency graph (`OGCSR v1`), returning compact, evidence-backed context over **STDIO** or loopback **Streamable HTTP** — with no API keys, no GPU, no external LLM calls, and no writes to your repo.

`0.1.0rc1` · `Python 3.11+` · `MIT License` · `MCP 2026-07-28`

---

## Highlights

- **Local & read-only:** Runs offline inside a confined workspace jail. Never executes repository code or modifies source files.
- **Full-stack graph:** Combines Tree-sitter ASTs (`Python`, `JS/JSX`, `TS/TSX`), lexical search across all languages, and typed dependency edges (`imports`, `calls`, `inherits`, routes, data access, tests).
- **Token-budgeted context:** Packs every MCP response to `minimal` (`800`), `balanced` (`1,600`), or `deep` (`3,200`) estimated tokens with progressive expansion handles.
- **Zero-ML core:** Architecture, task context, symbol, and trace tools require no ML stack. Optional CPU bug-localization rankers (`fast` LightGBM, `graph` compact `Rel-GATv2`) plug in with explicit fallback to deterministic `light`.

---

## Install

Requires **Linux** (or **WSL** on Windows), Git, Python `3.11+`, and [`uv`](https://docs.astral.sh/uv/) (or `pip` / `pipx`).

> Not yet published to PyPI — install from source or a local wheel.

```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph
uv sync --locked --python 3.12 --extra mcp
```

Or build and install a wheel globally:

```bash
uv build
uv tool install "dist/ontograph-0.1.0rc1-py3-none-any.whl[mcp]"
# Also works with: pipx install ... | pip install ...
```

Optional: `[grammars]` (broader Tree-sitter parsing), `[dev]` (tests/lint/types), or `lightgbm` / CPU `torch` + `safetensors` with external bundles for learned bug localization ([provenance](docs/release/model_provenance.md)).

---

## Quick Start

```bash
# 1. Index a repository (stored in ~/.cache/ontograph/)
ontograph index /path/to/repo

# 2. Verify runtime, SDK, index & optional models
ontograph doctor --mcp --workspace /path/to/repo

# 3. Print MCP config for your agent
ontograph mcp-config --client vscode --workspace /path/to/repo
```

Start the server directly:

```bash
ontograph serve --workspace /path/to/repo --transport stdio
ontograph serve --workspace /path/to/repo --transport streamable-http --host 127.0.0.1 --port 8765
```

Client config IDs: `vscode`, `cursor`, `antigravity`, `gemini-cli`, `opencode`, `claude-code`, `codex`, `windsurf`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`. See [client setup guides](docs/mcp/clients.md), [compatibility matrix](docs/mcp/README.md), and [optional `AGENTS.md` snippet](docs/mcp/AGENT_INSTRUCTIONS.md).

---

## MCP Tools

| Tool | Description |
| --- | --- |
| `get_codebase_context` | Architecture overview (languages, frameworks, entry points, modules, routes) |
| `get_task_context` | Relevant files, symbols, dependencies, and tests for a feature or refactor |
| `locate_bug` | Error distillation and `fast` / `graph` / `light` bug localization |
| `find_symbol` | Exact and partial symbol definitions with ambiguity metadata |
| `trace_dependencies` | Bounded, cycle-safe dependency trace or incoming impact analysis |
| `expand_context` | Progressive expansion from a previously returned context handle |
| `get_index_status` | Index readiness, freshness, coverage, and available ranking modes |

---

## CLI

```bash
ontograph context <repo> --budget balanced --json
ontograph task-context <repo> --query "<task>" --budget 1600
ontograph locate <repo> --query "<bug>" --log-stdin --mode fast
ontograph find-symbol <repo> --symbol <name> --json
ontograph trace <repo> --symbol <name> --depth 2 --json
ontograph impact <repo> --target <path> --json
ontograph stats <repo> --budget minimal
```

---

## Documentation

- **[Technical Overview](docs/TECHNICAL_OVERVIEW.md)** — Full architecture, tech stack, frozen 40-slot feature schema, dataset statistics, held-out benchmarks, validation gates (`G1`–`G5`), phase-by-phase progress, limitations, and repository layout.
- **[Docs Index](docs/README.md)** · **[Threat Model](docs/security/threat_model.md)** · **[Release Notes](docs/release/release_notes_v0.1.0.md)** · **[Licensing Review](docs/release/licensing_review.md)**

---

## Scope & License

- **Tested scope:** Local Linux (`stdio` default, loopback HTTP). Remote non-loopback HTTP/OAuth and macOS/native Windows NTFS parity remain restricted/unverified (use WSL on Windows).
- **License:** [MIT License](LICENSE) for OntoGraph source code. Research datasets (`Corpus/`, `data/phase03*`) remain private and trained weights stay outside the wheel pending upstream dataset-license review.
