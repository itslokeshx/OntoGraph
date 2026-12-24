# OntoGraph

Local-first, read-only codebase intelligence MCP server and context compiler for AI coding agents.

Maps repositories offline into SQLite/FTS5, a SHA-256 content-addressed source cache, and an immutable binary dependency graph (`OGCSR v1`), returning budgeted, evidence-backed context over **STDIO** or loopback **Streamable HTTP** — zero external LLM calls, zero API keys, zero PyTorch required on the read path, and zero repository writes.

`0.1.0rc1` · `Python 3.11+` · `MIT License` · `MCP 2026-07-28`

## Capabilities

- **Zero-PyTorch neural ranking:** Runs `compact_gnn` (126,151-param sparse `Rel-GATv2`) natively in float32 NumPy/SciPy (`10.54 ms` cold init, `63.36 MiB` RSS, `torch_imported = false`), with deterministic `light_c1` and optional `lgb_tuned` fallbacks.
- **Lean MCP tool surface:** `compact` profile exposes 3 tools (`locate_bug`, batched `inspect_symbol`, `expand_context`) at **`2,101 B`** total (`-58.1%` vs `full` 7-tool **`5,017 B`**).
- **Token-native Markdown & zero-spill delivery:** Renders compact Markdown capped at **`<= 9,800 B`** inline (avoiding `10 KiB` client disk-spill extra turns) with AST branch folding, lossless docstring compaction, 1-hop caller/callee bundling, and cross-tool anti-churn session memory.
- **Polyglot indexing & fast sync:** Tree-sitter ASTs (`Python`, `JS/JSX`, `TS/TSX`), optional Universal Tags (`[grammars]`) with call resolution (`poly10k`: `5,000` call edges), passive SCIP auto-discovery, parallel parsing, directory-Merkle + git dirty-path fast sync, and Linux `inotify` watching.
- **Universal client setup:** Safe non-destructive config merge and opt-in `--install-rules` agent guidance for 13 MCP clients (`antigravity`, `opencode`, `vscode`, `cursor`, `claude-code`, `codex`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`).

## Quickstart

Requires **Linux** (or **WSL2** on Windows), Git, Python `3.11+`, and [`uv`](https://docs.astral.sh/uv/).

> **Not on PyPI yet:** The bare name `ontograph` is occupied on PyPI by an unrelated `0.4.0` package. Install from a local clone below.

```bash
git clone https://github.com/itslokeshx/OntoGraph.git
cd OntoGraph
./scripts/install.sh
ontograph setup --tool-profile compact --wire-format markdown --install-rules
```

Pass `--dynamic` (plus repeatable `--allowed-root /path/to/projects` for global `auto` configs) to switch repositories without editing paths. For offline wheel installs, use `./scripts/install.sh --from dist/ontograph-0.1.0rc1-py3-none-any.whl`. Verify anytime with `ontograph doctor --mcp --workspace /path/to/repo`.

### Minimal MCP Client Config

```json
{
  "mcpServers": {
    "ontograph": {
      "command": "/path/to/ontograph",
      "args": [
        "serve",
        "--workspace", "/path/to/repo",
        "--transport", "stdio",
        "--bug-mode", "auto",
        "--budget", "balanced",
        "--wire-format", "markdown",
        "--tool-profile", "compact",
        "--output-mode", "text"
      ]
    }
  }
}
```

Generate editor-specific config with `ontograph mcp-config --client <id> --workspace /path/to/repo --wire-format markdown --tool-profile compact`.

## Verified Results

| Benchmark | Key Measured Outcome |
| --- | --- |
| **Frozen held-out bug localization** (`n = 1,892`, seed `42`, [`test_final_evaluation.md`](reports/phase03/test_final_evaluation.md)) | `compact_gnn` **`0.6116`** `nDCG@10` / `0.8916` `Hit@10` · `lgb_tuned` `0.6051` · `light_c1` `0.5490` *(native CI `compact_gnn − lgb_tuned = +0.0065 [-0.0001, +0.0129]`)* |
| **Pure-NumPy runtime** ([`frontier_upgrade_final_report.md`](reports/phase06_research/frontier_upgrade_final_report.md)) | Max diff vs PyTorch `2.44e-6` (`2.38e-7` in ML venv) · cold init **`10.54 ms`** (was `1,113.52 ms`) · `8.58 ms` warm `locate_bug` median · `115.04 MiB` MCP RSS · `torch_imported = false` |
| **50K sync & polyglot calls** ([`frontier_upgrade_final_report.md`](reports/phase06_research/frontier_upgrade_final_report.md)) | 50K cold **`13.70 s`** (was `25.31 s`) · 1-file body dirty-path sync **`61.6–107.3 ms`** (was `5,561 ms`) · `poly10k`: **`5,000`** trusted call edges (was `0`) |
| **MCP conformance & schema** ([`offline_schema_and_profile.json`](reports/phase07_universal/offline_schema_and_profile.json)) | **`32/32`** `@modelcontextprotocol/conformance@0.2.0` checks · `compact` 3-tool **`2,101 B`** vs `full` 7-tool `5,017 B` (`-58.1%`) |
| **Live headless `agy` A/B** (`.git`-stripped, [`phase07_final_report.md`](reports/phase07_universal/phase07_final_report.md)) | **Unseen `nestjs/nest` (2,761 TS files, `bed55b4`):** `guided` **`-37.0%`** cumul / **`-18.5%`** fresh / **`-27.4%`** faster; `unguided` **`-15.7%`** cumul / **`-32.7%`** faster (`100%` Call-1) · **Unseen `sqlalchemy` (697 Py files, `bed55b4`):** `guided` **`-14.3%`** fresh / **`-14.8%`** total / **`-10.5%`** faster (`+4.0%` cumul) · **`PostHog` (73,771 files, `28e51a8`):** `guided` **`-24.0%`** fresh / **`-4.4%`** cumul / **`-56.1%`** native (T1 inline `53cf37e`: **`-45.7%`** cumul) |

*Note:* Final `bed55b4` unseen checks use `n=1` repeat per task (2 tasks per repo), and frozen Phase 3 uses single seed `42` (multi-seed GPU retraining command lives in [`docs/TECHNICAL_OVERVIEW.md`](docs/TECHNICAL_OVERVIEW.md)).

## Limitations

- **Token accounting:** Budgets (`minimal` `800`, `balanced` `1,600`, `deep` `3,200`) use conservative offline `est_utf8_div3` plus UTF-8 byte caps; exact counts vary by tokenizer.
- **Model distribution:** Core wheel omits trained weights and optional ML packages; `compact_gnn` runs natively via NumPy/SciPy once a local bundle is provisioned (`ontograph runtime provision-model`). No auto-downloads.
- **Platform & transport:** Tested on local Linux (`stdio` default, loopback HTTP). Remote non-loopback HTTP/OAuth, macOS, and native Windows NTFS security parity remain restricted/unverified (use WSL2 on Windows).
- **Static analysis:** `"no static callers found"` never proves zero runtime callers. Deep ASTs cover `Python`, `JS/JSX`, `TS/TSX`; other languages use Universal Tags (`[grammars]`) or lexical indexing.

## Documentation

- **[Technical Overview (`A–Z`)](docs/TECHNICAL_OVERVIEW.md)** — Full architecture, Phase 1–7.6 context compiler, ontology, `features-v1`, datasets, complete benchmark tables, ablations, operations, and repo layout.
- **[Client Setup Guides](docs/mcp/clients.md)** · **[Compatibility Matrix](docs/mcp/README.md)** · **[Optional `AGENTS.md` Snippet](docs/mcp/AGENT_INSTRUCTIONS.md)**
- **[Phase 7 Final Report](reports/phase07_universal/phase07_final_report.md)** · **[Phase 6 Frontier Report](reports/phase06_research/frontier_upgrade_final_report.md)** · **[Threat Model](docs/security/threat_model.md)** · **[Licensing Review](docs/release/licensing_review.md)**

## License

[MIT License](LICENSE) for OntoGraph source code. Research datasets (`Corpus/`, `data/phase03*`) remain private.
