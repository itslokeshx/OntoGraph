# OntoGraph

**Local-first, read-only codebase intelligence and MCP server for AI coding agents.**

OntoGraph indexes your repository locally into SQLite/FTS5 plus a binary dependency graph (`OGCSR v1`), then delivers compact, evidence-backed architecture overviews, task context, symbol lookups, dependency/impact traces, and bug localization over **STDIO** or loopback **Streamable HTTP** — with **zero API keys, zero GPU, zero external LLM calls, and zero repository writes**.

`v0.1.0rc1` · `Python 3.11+` · `MIT License` · `MCP 2026-07-28` (`mcp==2.4.0`)

---

## Why OntoGraph

- **Local & read-only:** Runs strictly offline inside a `WorkspaceJail` (`O_NOFOLLOW`, `O_NONBLOCK`, secret-file exclusions). Never executes repository code or modifies source files.
- **Full-stack structural understanding:** Combines Tree-sitter ASTs (`Python`, `JS/JSX`, `TS/TSX`), lexical search across all languages, and typed dependency edges (`imports`, `calls`, `inherits`, `UI_LINK`, `HTTP_LINK`, `ACCESSES_DATA`, `tests`).
- **Token-budgeted progressive delivery:** Every MCP response is packed under `ontograph-pack-v1` (`minimal=800`, `balanced=1,600`, `deep=3,200` conservative reference tokens + hard UTF-8 byte ceiling) with opaque expansion handles instead of dumping whole files or logs.
- **Zero-ML default, optional learned bug ranking:** General code intelligence and deterministic bug localization (`light`) need no PyTorch or LightGBM. Optional CPU-only `fast` (LightGBM LambdaMART, `976.5 KB`) and `graph` (compact `Rel-GATv2`, `511.6 KB`) rerankers plug in seamlessly with explicit fallback reporting.

---

## Installation

**Requirements:** Linux (or **WSL on Windows**), Git, Python `3.11+` (`3.12` tested), and [`uv`](https://docs.astral.sh/uv/) (or `pip` / `pipx`).

> **Note:** OntoGraph `0.1.0rc1` is not published to PyPI yet. Install from a Git checkout or a locally built wheel below.

### Option 1 — Install from Source (Recommended Today)

```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph

# Core + MCP server (zero GPU, PyTorch, or LightGBM required)
uv sync --locked --python 3.12 --extra mcp
```

### Option 2 — Build & Install a Local Wheel (`pip` / `pipx` / `uv tool`)

```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph
uv build

# Choose one:
uv tool install "dist/ontograph-0.1.0rc1-py3-none-any.whl[mcp]"
# pipx install "dist/ontograph-0.1.0rc1-py3-none-any.whl[mcp]"
# pip install "dist/ontograph-0.1.0rc1-py3-none-any.whl[mcp]"
```

### Optional Extras

- **`[grammars]`** — installs `tree-sitter-language-pack` for broader syntax support.
- **`[dev]`** — installs `pytest`, `hypothesis`, `ruff`, and `mypy`.
- **Optional learned bug-localization rankers (`fast` / `graph`):** install `lightgbm` (for `fast`), or CPU `torch` + `safetensors` (for `graph`), and pass `--model-dir /path/to/models`. Bundles live outside the lean wheel — see [`docs/release/model_provenance.md`](docs/release/model_provenance.md).

---

## Quick Start (Connect to Your AI Coding Agent)

```bash
# 1. Index your repository (stored outside the repo under ~/.cache/ontograph/)
ontograph index /path/to/your/repo

# 2. Check runtime, MCP SDK, index readiness, and optional model bundles
ontograph doctor --mcp --workspace /path/to/your/repo

# 3. Print ready-to-paste MCP config for your client (13 supported IDs)
ontograph mcp-config --client vscode --workspace /path/to/your/repo
```

Run the server directly over `stdio` (default, opens no network port) or loopback `streamable-http`:

```bash
ontograph serve --workspace /path/to/your/repo --transport stdio
ontograph serve --workspace /path/to/your/repo --transport streamable-http --host 127.0.0.1 --port 8765
```

**Supported client config generators:** `vscode`, `cursor`, `antigravity`, `gemini-cli`, `opencode`, `claude-code`, `codex`, `windsurf`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`.
- Setup guides: [`docs/mcp/clients.md`](docs/mcp/clients.md)
- Honest verification status matrix: [`docs/mcp/README.md`](docs/mcp/README.md)
- Optional repository agent instructions (`AGENTS.md` / `CLAUDE.md`): [`docs/mcp/AGENT_INSTRUCTIONS.md`](docs/mcp/AGENT_INSTRUCTIONS.md)

---

## MCP Tools (7 Read-Only Tools)

| Tool | Purpose |
| --- | --- |
| `get_codebase_context` | Architecture overview (languages, frameworks, entry points, modules, routes, boundaries) |
| `get_task_context` | Relevant files, symbols, integration points, dependencies, and tests for a feature or refactor |
| `locate_bug` | Error distillation + `fast` / `graph` / `light` bug localization with explicit fallback flags |
| `find_symbol` | Exact and partial definitions with explicit ambiguity reporting |
| `trace_dependencies` | Bounded, cycle-safe dependency traversal (`trace`) or incoming blast radius (`impact`) |
| `expand_context` | Progressive expansion from opaque, workspace/snapshot/TTL-bound handles |
| `get_index_status` | Index readiness, freshness, revision, language coverage, and available ranking modes |

---

## CLI Cheat Sheet

```bash
ontograph doctor --mcp --model-dir artifacts/models --json      # Health check & troubleshooting
ontograph index <repo>                                          # Build or incrementally update index
ontograph stats <repo> --budget minimal                         # Bounded index status
ontograph context <repo> --budget balanced --json               # Architecture overview
ontograph task-context <repo> --query "<task>" --budget 1600    # Task-aware implementation context
ontograph find-symbol <repo> --symbol <name> --json             # Symbol lookup
ontograph trace <repo> --symbol <name> --depth 2 --json         # Dependency trace
ontograph impact <repo> --target <path> --json                  # Incoming blast radius
ontograph locate <repo> --query "<bug>" --log-stdin --mode fast # Bug localization (fast|graph|light)
ontograph mcp-config --client opencode --workspace <repo>       # Generate client MCP config snippet
ontograph serve --workspace <repo> --transport stdio            # Start local MCP server
```

**Troubleshooting:** Run `ontograph doctor --mcp --workspace <repo>`. If `serve` reports a missing index, run `ontograph index <repo>` first. If `locate_bug` returns `deg: true`, check optional `lightgbm`/`torch` installs and model bundle SHA-256 checksums.

---

## Security & Scope

- **STDIO default:** Opens no network ports. Loopback HTTP enforces Origin/Host DNS-rebinding checks and `proxy_headers=False`.
- **Untrusted input handling:** Strict `"additionalProperties": false` validation, UTF-8 byte limits, `ProductionRedactor` secret scrubbing, and prompt-injection-safe framing of repository text and logs.
- **Explicit restrictions:** Non-loopback remote HTTP / external OAuth IdP is disabled by default and unverified against a live public IdP. Tested on Linux; macOS and native Windows NTFS security parity remain unverified (use WSL on Windows).

---

## Technical Implementation & Benchmarks

At a glance (`0.1.0rc1` on `phase4`, verified on Linux):
- **`17,068`** generated pre-fix dependency graphs across `OntoGraph-20K v1.1` (`0` cross-split overlap)
- **Held-out bug localization (`E2E n = 1,892`):** `light` (`C1`) `nDCG@10 = 0.5490` · `fast` (`lgb_tuned`, default) `0.6051` (`1.31 ms` p95) · `graph` (`compact_gnn`, optional) `0.6116` (`8.20 ms` p95)
- **MCP hardening & scale:** **`32/32`** applicable `@modelcontextprotocol/conformance@0.2.0` checks passing; tested up to **`50,000`** synthetic files

> **See all technical implementation details, architecture diagrams, technology stack, frozen 40-slot feature schema, dataset statistics, full benchmarks, phase-by-phase progress (Phases 1–4G & upcoming Phase 5), validation gates (`G1`–`G5`), limitations, and repository layout in [`docs/TECHNICAL_OVERVIEW.md`](docs/TECHNICAL_OVERVIEW.md).**

---

## Contributing & License

- **Contributing:** Branch from `main` (or the active release branch), keep frozen Phase 1–3 digests untouched, and run `ruff check`, `mypy src/ontograph`, and `pytest -q`.
- **Release status:** `0.1.0rc1` is a release candidate on `phase4` (not yet merged into `main` or published to PyPI). See [`docs/release/release_notes_v0.1.0.md`](docs/release/release_notes_v0.1.0.md).
- **License:** **MIT License** ([`LICENSE`](LICENSE)) for OntoGraph source code. Core/MCP dependencies are permissive; private datasets (`Corpus/`, `data/phase03*`) remain excluded and trained weights stay outside the wheel pending upstream dataset-license review — see [`docs/release/licensing_review.md`](docs/release/licensing_review.md).
