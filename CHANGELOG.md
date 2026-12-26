# Changelog

All notable changes to OntoGraph are documented in this file.

## [2.0.0] - Pre-Release Candidate (`ontograph-mcp`)

### Highlights
- **Unified Package & Zero-Friction Onboarding (`ontograph-mcp`):**
  - Renamed PyPI distribution to `ontograph-mcp` (bare PyPI `ontograph` is an unrelated `0.4.0` package); `ontograph --version` now reports distribution identity (`ontograph 2.0.0 (ontograph-mcp==2.0.0)`).
  - Guided `ontograph setup` works when launched from protected directories such as `~` (home directory) without attempting to index `~`, prompting explicitly for a project folder or parent projects folder and keeping parent-folder authorization strictly on-demand without eagerly indexing child repositories.
  - Safe non-destructive configuration merging for 13 MCP clients (`opencode`, `claude-code`, `antigravity`, `vscode`, `cursor`, `codex`, `gemini-cli`, `windsurf`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`), outside-repo backups, idempotent re-runs, `--repair`, `--rollback`, and `--disconnect`.
  - Real subprocess STDIO MCP handshake verification during setup with honest `RESTART_REQUIRED` / `CONFIGURED` / `READY` / `LIMITED` connection states in `ontograph status`.
- **Adaptive Code Intelligence & Minimal Sufficient Evidence Compiler:**
  - Adaptive CPU-first routing controller (`Phase C`) selecting the cheapest sufficient retrieval path per query.
  - Enhanced AST/Tree-sitter structural extraction, BM25 lexical retrieval, Personalized PageRank, dependency traversal, and bounded selective semantic retrieval (`Phase D`–`E`).
  - Minimal Sufficient Evidence Compiler (`Phase F`) delivering compact, edit-ready inline Markdown (`<= 9,800 B`) over a 3-tool compact MCP surface (`locate_bug`, `inspect_symbol`, `expand_context`; `1,827 B` serialized `tools/list` result, `<= 1,900 B`).
  - Frozen Pure-NumPy `compact_gnn` (`Rel-GATv2`, `511.6 KB`, zero PyTorch on read path) remains supported via optional local provisioning (`ontograph setup-gnn`); clean PyPI installs run full deterministic `light_c1` lexical + graph ranking with zero mandatory weights or external APIs.
- **Terminal Output Intelligence & Shared Session Ledger:**
  - Streaming terminal output compressor (`ontograph run -- <cmd>`) and verified native OpenCode plugin (`execute.after`) preserving exact exit codes, diagnostics, and bounded redacted recovery (`ontograph recover`) (`Phase G`–`I`).
  - Shared workspace/session-isolated evidence ledger preventing redundant repeats across MCP and native tool surfaces while preserving strict freshness invalidation (`Phase I`).
- **Release Engineering & Security Hardening (`Phase M`):**
  - Consolidated `is_forbidden_workspace_root()` enforcement across setup, dynamic MCP workspace resolution, and native hook cache resolution (blocking `/`, `~`, system dirs, `~/.ssh`, `~/.aws`, `~/.config`, and Windows drive/system roots).
  - Cross-platform GitHub Actions CI matrix (`ubuntu-latest`, `macos-latest`, `windows-latest` × Python 3.11/3.12) and SHA-pinned PyPI Trusted Publishing workflow (`.github/workflows/publish.yml`).
  - Clean `uv build --no-sources` distributions (`729.68 KiB` wheel, `691.39 KiB` sdist) with zero model weights, checkpoints, datasets, or website assets.

### Known Limitations
- End-to-end runtime verification has been executed on Linux (`x86_64`); native Windows 11 and macOS CI runner execution is configured in `.github/workflows/ci.yml` and pending remote GitHub Actions execution.
- Trained GNN/LightGBM weights remain outside the MIT-licensed wheel/sdist pending upstream dataset licensing resolution (`docs/release/licensing_review.md`).
- Native post-tool terminal output replacement is live-verified on `OpenCode v2.6.6` (config-generated for Claude Code and Devin); other hosts use MCP + `ontograph run` CLI fallback.
