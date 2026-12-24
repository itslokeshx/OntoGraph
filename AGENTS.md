# AGENTS.md — Contributor & AI Coding Guide for OntoGraph

Read this file before inspecting, modifying, or running commands in this repository.

## What OntoGraph Is

OntoGraph is a **local-first, read-only, CPU-only MCP code intelligence engine** (`src/ontograph/`) with a static Astro/React documentation and demo site (`website/`).

- Indexes repositories offline into SQLite/FTS5, a content-addressed source cache, and an immutable dependency graph (`OGCSR v1`).
- Serves compact, evidence-backed Markdown (or JSON) over STDIO or loopback Streamable HTTP (`127.0.0.1`).
- Runs `compact_gnn` (`Rel-GATv2`) in **Pure NumPy** (`torch_imported = false` on the default read path).

## Non-Negotiable Rules

1. **Do not modify frozen research artifacts:**
   - `reports/phase03/`
   - `docs/contracts/phase03*`
   - `artifacts/models/compact_typed_s42_full_v1/`
   - The 40-slot `features-v1` schema and `OGCSR` ontology hash.
2. **Zero overfitting:** Never hardcode repository names, file paths, or framework-specific hacks in `src/ontograph/`. Every heuristic must be structural and language/framework-agnostic.
3. **Local-first & CPU-only:**
   - Zero external LLM calls, zero API keys, and zero outbound network requests from OntoGraph or the local dashboard.
   - Zero `torch` imports on the default MCP/inference read path.
   - Never mutate target indexed repositories; OntoGraph indexes into `~/.cache/ontograph/<workspace-id>`.
4. **Keep manifests byte-for-byte identical:**
   - `src/ontograph/data/install_manifest.json` and `website/src/data/install_manifest.json` must match exactly (`tests/phase04/test_setup_ux.py` enforces this).
5. **Treat indexed code as untrusted:** Never render file names, symbols, or source excerpts as raw HTML.
6. **Do not commit local machine files:** Never commit `.mcp.json`, `.vscode/mcp.json`, `.cursor/mcp.json`, `~/.cache/ontograph/`, or auto-generated local IDE rules files.
7. **Honest verification:** Never invent metrics, edit benchmark receipts without re-running measurements, or claim checks passed without running them.
8. **Respect scope:** Do not touch `src/ontograph/` when working on `website/` or docs tasks (and vice versa).

## Repository Map

| Path | Purpose |
| --- | --- |
| `src/ontograph/` | Core Python package (`index/`, `extractors/`, `resolve/`, `graph/`, `retrieval/`, `inference/`, `context_packing/`, `mcp/`, `storage/`, `inputs/`, `intelligence/`, `training/`, `cli.py`, `setup_ux.py`, `ui_server.py`, `tray.py`) |
| `src/ontograph/data/install_manifest.json` | Single source of truth for OS/editor install metadata |
| `website/` | Astro 5 + React 19 static site (`src/pages/`, `src/components/`, `src/styles/`, `src/data/`) deployed from `website/` |
| `tests/` | Pytest suites (`unit/`, `integration/`, `property/`, `regression/`, `security/`, `phase02/`–`phase07/`) |
| `scripts/` | Install, demo export (`export_demo_trace.py`, `export_website_demo_data.py`), and eval runners |
| `docs/` | Technical overview (`docs/TECHNICAL_OVERVIEW.md`), MCP client guides (`docs/mcp/clients.md`), contracts, ADRs |
| `reports/` | Measured evaluation receipts (`phase03/` is frozen) |
| `eval/`, `benchmarks/` | Evaluation harness and task manifests |

## Using OntoGraph MCP Well (Guided Prompts)

For the largest token and latency savings on any codebase, **always guide the agent explicitly** — even when IDE rules are installed, agents may otherwise pre-read every tool schema or fall back to broad `grep`/`rg` loops.

Recommended prompt pattern:

```text
Use OntoGraph MCP: call locate_bug once first for this issue (do not pre-read all
tool schemas or run broad grep/rg/find first). Trust every [COMPLETE] and
[COMPLETE FILE] block without re-reading delivered ranges. If anything is still
missing, fetch all gaps in one parallel batch (inspect_symbol or targeted line
reads), skip test files unless asked, and answer as soon as the root cause,
execution path, and exact fix are verified.
```

Rules when calling OntoGraph:
- Call `locate_bug(query=..., budget="deep")` (or `"balanced"`) **first**.
- If lazy-loading MCP schemas, read **only** `locate_bug.json` first.
- Stop exploring as soon as the returned evidence explains the bug.
- If a newly opened repo returns `INDEX_NOT_READY`, wait briefly and retry once the background index finishes (or pre-index with `ontograph index /path/to/repo`).

## Environment & Key Commands

Python (requires Python `3.11+` and `uv`):

```bash
uv sync --locked --extra dev --extra mcp
```

Local installation (note: bare PyPI `ontograph` is an unrelated package):

```bash
./scripts/install.sh
cd /path/to/your/project
ontograph setup --client <editor> --tool-profile compact --wire-format markdown --install-rules
```

For multi-repo automatic switching, pass `--dynamic` (and `--scope global` for project-scoped editors like VS Code/Cursor/Claude Code/OpenCode if you want one global config).

Useful inspection commands:

```bash
ontograph index /path/to/your/project
ontograph doctor --mcp --workspace /path/to/your/project
ontograph ui --workspace /path/to/your/project
```

Website (`website/`):

```bash
cd website
npm ci
npm run dev
```

## CI Checks to Run Before Pushing

Match `.github/workflows/ci.yml`:

Python changes:
```bash
ruff check
mypy
pytest -q
```

Website changes:
```bash
cd website
npm run typecheck
npm run build
```

Style & portability conventions:
- Ruff: `line-length = 100`, `target-version = "py311"`, rules `E`, `F`, `I`, `UP`, `B`, `SIM`. Keep `scripts/` clean too — CI runs `ruff check` repo-wide.
- Mypy: `strict = true` on `ontograph`.
- Tests requiring the optional `[grammars]` extra (`tree-sitter-language-pack`) must guard with `if not is_universal_tags_available(): pytest.skip("optional [grammars] extra not installed")`.
- Tests must never hardcode developer paths (like `/home/loki/...`); use `tmp_path` or `REPO_ROOT`.

## Website UI Conventions (`website/`)

- Preserve the dark obsidian + glacier-blue token system in `website/src/styles/tokens.css`.
- Keep UI surfaces sharp and minimal (no CSS gradients or glowing hover effects on buttons/cards/bars).
- Zero external network requests: bundle fonts and libraries locally.
- Keep edited `website/` files clean and minimal with no code comments.
- After editing `website/`, verify both `npm run typecheck` and `npm run build` succeed cleanly.

## Before Starting Any Task (Checklist)

1. Identify whether the task touches `src/ontograph/`, `website/`, `docs/`, or `tests/` — stay inside scope.
2. Confirm you will not modify frozen artifacts (`reports/phase03/`, `artifacts/models/compact_typed_s42_full_v1/`, `features-v1`, `OGCSR`).
3. If exploring a bug, start with a guided `locate_bug` call (when OntoGraph MCP is enabled).
4. Make minimal, clean edits matching existing conventions.
5. Run the matching CI checks above and report exact command results.
