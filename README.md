# OntoGraph

**Local-first, read-only codebase intelligence MCP server for AI coding agents.**

Maps a repository locally into SQLite/FTS5 and a binary dependency graph (`OGCSR v1`), returning compact, evidence-backed context over **STDIO** or loopback **Streamable HTTP** — offline, zero API keys, zero GPU, zero repo writes.

`0.1.0rc1` · `Python 3.11+` · `MIT License` · `MCP 2026-07-28`

---

## Install

Requires **Linux** (or **WSL2** on Windows), Git, Python `3.11+`, and [`uv`](https://docs.astral.sh/uv/).

> **Not on PyPI yet:** The bare name `ontograph` is occupied on PyPI by an unrelated `0.4.0` package. Install from a local clone below.

```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph
./scripts/install.sh
ontograph setup
```

`ontograph setup` selects an editor, indexes an approved workspace, merges config safely (preserving JSONC comments and unrelated entries, storing backups outside the repo), and runs a local STDIO handshake. Pass `--dynamic` to use client workspace variables (`${workspaceFolder}`, `${CLAUDE_PROJECT_DIR:-.}`) or `--workspace auto --allowed-root /path/to/projects` so switching projects requires no path edits. Diagnostics: `ontograph doctor --mcp --workspace /path/to/repo` and `ontograph runtime status`.

Optional wheel install (explicit version `dist/ontograph-0.1.0rc1-py3-none-any.whl`): `./scripts/install.sh --from dist/ontograph-0.1.0rc1-py3-none-any.whl` (zero-ML default) or add `--with-lightgbm` / `--with-ml-cpu`. Model weights are never auto-downloaded until upstream dataset redistribution rights are cleared (`docs/release/licensing_review.md`).

### Minimal MCP Client Config Example

```json
{
  "mcpServers": {
    "ontograph": {
      "command": "/path/to/ontograph",
      "args": [
        "serve",
        "--workspace",
        "/path/to/repo",
        "--transport",
        "stdio"
      ]
    }
  }
}
```

Use `ontograph mcp-config --client <id> --workspace /path/to/repo` for editor-specific formats (`antigravity`, `vscode`, `cursor`, `opencode`, `claude-code`, `codex`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`).

---

## First Example

```text
Call OntoGraph's locate_bug tool for this error, and stop once the returned code explains it.
```

For general exploration: `get_codebase_context`, `get_task_context`, `find_symbol`, `trace_dependencies`, `expand_context`, `get_index_status`.

---

## Measured Results

- **Held-out bug localization (`n = 1,892`, single seed `42`, [`test_final_evaluation.md`](reports/phase03/test_final_evaluation.md)):**
  Default mode `auto` selects `compact_gnn -> lgb_tuned -> light_c1` (returns `deg: false` for normal selection, including `light_c1` on zero-ML installs; explicit `graph`/`fast` overrides return `deg: true` when unavailable).
  - `light_c1` (`graph_assisted_c1`): E2E `nDCG@10 = 0.5490`, `Hit@10 = 0.8462` *(pool `Any-Gold = 0.9836`, `All-Gold = 0.9228`; no `Recall@10` column in the frozen report)*.
  - `lgb_tuned`: E2E `nDCG@10 = 0.6051`, `Hit@10 = 0.8774`, single-query CPU model inference `p95 = 1.31 ms`.
  - `compact_gnn` (`126,151` params): E2E `nDCG@10 = 0.6116`, `Hit@10 = 0.8916`, single-query CPU model inference `p95 = 8.20 ms` *(not statistically significant over `lgb_tuned` under the frozen primary CI `[-0.0001, +0.0129]`; exported `.npz` weights still require PyTorch in the current implementation)*.
  Model inference latency above excludes indexing, retrieval, packing, MCP transport, and LLM turn time. No claim is made that `auto` routing improves end-to-end agent performance until controlled live benchmarks establish this.
- **MCP conformance (local Linux loopback HTTP):** `32/32` applicable checks passed with `@modelcontextprotocol/conformance@0.2.0` (`2026-07-28`: `tools-list` `4/4`, `caching` `7/7`, `http-header-validation` `14/14`, `dns-rebinding-protection` `2/2`; `2025-11-25`: `tools-list` `3/3`, `dns-rebinding-protection` `2/2`).
- **Tool prompt overhead (measured `SERVER_INSTRUCTIONS` + 7 `TOOL_DESCRIPTIONS`):** reduced from `2,736` chars (`912` est. tokens) to `959` chars (`322` est. tokens sum / `320` whole div3) under `est_utf8_div3`.
- **165K-file synthetic repo deterministic replay (`light` mode, debugging fixture only — not held-out):**
  Earlier Phase 5A baseline ([`phase05a_acceptance.md`](reports/phase05/phase05a_acceptance.md)): `23/23` OK (was `18/23`, `4 INVALID_HANDLE`, `1 NOT_FOUND`), `0` containment edges (was `102`), `0` false cycles (was `9`), `36,655 B → 25,313 B`.
  Pre-hardening live OpenCode session (`withmcp.json` vs `withoutmcp.json`, `deepseek-v4.1-flash-free`) found the same root cause in **more** tokens (`201,879` total input / `56.88s` vs `155,713` / `33.17s`); post-hardening live 3-run OpenCode measurement is **pending** (no live token-savings claim is made).
- **CI:** `.github/workflows/ci.yml` runs Ruff, mypy, and pytest on Python `3.11`/`3.12` plus website typecheck/build on Node `22`.

---

## Limitations

- **Token accounting:** Budgets (`minimal` `800`, `balanced` `1,600`, `deep` `3,200`) use the conservative offline `est_utf8_div3` estimator plus a hard UTF-8 byte ceiling; actual counts vary across LLM tokenizers.
- **Optional ML packaging:** `pyproject.toml` stays lean (zero ML deps). Optional pinned CPU ML packages (`requirements-ml-cpu.txt`) install into an isolated `~/.local/share/ontograph/ml-venv` via `./scripts/install.sh --with-ml-cpu` or `ontograph runtime install-ml --tier ml-cpu`. Model weights live outside the wheel under `~/.local/share/ontograph/models` (local verified provisioning only; no auto-downloads). Without them, default `auto` mode selects deterministic `light_c1` with `deg: false` (`deg: true` is returned only when explicitly requesting `fast`/`graph` or when a present bundle is invalid or errors).
- **Tracked artifacts in Git:** `artifacts/` currently tracks `93` files (`156M`), including checkpoints/weights, even though `.gitignore` excludes `/artifacts/` and wheels omit weights.
- **Platform & transport scope:** Tested on local Linux (`stdio` default, loopback HTTP). Remote non-loopback HTTP/OAuth, macOS, and native Windows NTFS security parity remain restricted/unverified (use WSL2 on Windows).
- **Static analysis:** `"no static callers found"` is not proof that no runtime callers exist. Tree-sitter ASTs cover `Python`, `JS/JSX`, `TS/TSX`; other languages use static/lexical indexing.

---

## Documentation

- **[Technical Overview](docs/TECHNICAL_OVERVIEW.md)** — Architecture, ontology, 40-slot feature schema, datasets, held-out benchmarks, and phase history.
- **[Client Setup Guides](docs/mcp/clients.md)** · **[Compatibility Matrix](docs/mcp/README.md)** · **[Optional `AGENTS.md` Snippet](docs/mcp/AGENT_INSTRUCTIONS.md)**
- **[Threat Model](docs/security/threat_model.md)** · **[Phase 5A Acceptance](reports/phase05/phase05a_acceptance.md)** · **[Release Notes](docs/release/release_notes_v0.1.0.md)** · **[Licensing Review](docs/release/licensing_review.md)**

## License

[MIT License](LICENSE) for OntoGraph source code. Research datasets (`Corpus/`, `data/phase03*`) remain private.
