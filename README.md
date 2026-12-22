# OntoGraph

**Local-first, read-only codebase intelligence and MCP server for AI coding agents.**

OntoGraph maps your repository locally into SQLite/FTS5 and a binary dependency graph (`OGCSR v1`), delivering compact, evidence-backed context over **STDIO** or loopback **Streamable HTTP** — with no API keys, no GPU, no external LLM calls, and no writes to your repo.

`0.1.0rc1` · `Python 3.11+` · `MIT License` · `MCP 2026-07-28`

---

## Why OntoGraph

- **Local & read-only:** Runs offline inside a confined workspace jail. Never executes repo code or modifies source files.
- **Full-stack dependency graph:** Tree-sitter ASTs (`Python`, `JS/JSX`, `TS/TSX`), lexical search across all languages, and typed links (`imports`, `calls`, `inherits`, routes, data access, tests).
- **Token-budgeted context:** Packs every MCP response to `minimal` (`800`), `balanced` (`1,600`), or `deep` (`3,200`) estimated tokens with progressive expansion handles.
- **Zero-ML core:** Architecture, task context, symbol, and trace tools need no ML stack. Optional CPU bug-localization rankers (`fast` LightGBM, `graph` compact `Rel-GATv2`) plug in with explicit fallback to deterministic `light`.

---

## Install & Connect

Requires **Linux** (or **WSL2** on Windows), Git, Python `3.11+`, and [`uv`](https://docs.astral.sh/uv/) (or `pipx` / `pip`).

> **Pre-publication preview:** `0.1.0rc1` is not published to PyPI yet (the bare name `ontograph` is occupied on PyPI by an unrelated `0.4.0` project). Install from a local clone below.

```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph
uv build
uv tool install "dist/ontograph-0.1.0rc1-py3-none-any.whl[mcp]"
ontograph setup
```

`ontograph setup` walks you through choosing your editor, indexing the approved project locally, previewing & safely merging config (keeping backups outside your repo), and verifying a live local STDIO handshake.

- Supported editors: `antigravity`, `vscode`, `cursor`, `opencode`, `claude-code`, `codex`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`.
- Non-interactive flags: `--client <id> --workspace <path> --dry-run | --repair | --disconnect`.
- Diagnostics: `ontograph doctor --mcp --workspace /path/to/repo`.

---

## First Example Prompt

After reloading your editor and approving OntoGraph when prompted, try:

```text
Call OntoGraph's get_index_status and get_codebase_context for this repository.
```

---

## Documentation

- **[Technical Overview](docs/TECHNICAL_OVERVIEW.md)** — Architecture, tech stack, frozen 40-slot feature schema, dataset statistics, held-out benchmarks, validation gates (`G1`–`G5`), phase progress, limitations, and repository layout.
- **[Client Setup Guides](docs/mcp/clients.md)** · **[Compatibility Matrix](docs/mcp/README.md)** · **[Optional `AGENTS.md` Snippet](docs/mcp/AGENT_INSTRUCTIONS.md)**
- **[Design System & DX Docs](docs/design/DESIGN_SYSTEM.md)** · **[Website & Vercel Hosting](website/README.md)** · **[Threat Model](docs/security/threat_model.md)** · **[Release Notes](docs/release/release_notes_v0.1.0.md)** · **[Licensing Review](docs/release/licensing_review.md)**

---

## Scope & License

- **Tested scope:** Local Linux (`stdio` default, loopback HTTP). Remote non-loopback HTTP/OAuth and macOS/native Windows NTFS parity remain restricted/unverified (use WSL2 on Windows).
- **License:** [MIT License](LICENSE) for OntoGraph source code. Research datasets (`Corpus/`, `data/phase03*`) remain private and trained weights stay outside the wheel pending upstream dataset-license review.
