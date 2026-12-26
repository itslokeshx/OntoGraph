# Changelog

All notable changes to OntoGraph are documented in this file.

## [2.1.0] - 2026-12-27 (`ontograph-mcp`, Release Candidate)

### Highlights
- **Bundled Pure-NumPy `compact_gnn` Out of the Box (Two-Command GNN Experience):**
  - Included the minimal NPZ-only `compact_typed_s42_full_v1` Rel-GATv2 bundle (`126,151` float32 params, `ontograph_compact.npz` + runtime config/schema/preprocessing/tensor-sidecar/manifest + `MODEL_CARD.md`, `LICENSE_MODEL`, `NOTICE`) under `src/ontograph/data/models/compact_typed_s42_full_v1/` via `scripts/sync_bundled_gnn.py`, with zero PyTorch dependency and zero extra setup command.
  - Duplicate `.safetensors`, training logs, validation dumps, LightGBM, PyTorch, and raw datasets remain excluded from the wheel and sdist.
- **Trusted Model Loading Precedence & Security Fix:**
  - Replaced untrusted `Path.cwd()/artifacts/models` auto-discovery in `src/ontograph/inference/config.py` with deterministic `importlib.resources` resolution (`explicit override -> env override -> trusted user models -> pinned bundled package -> dev-only opt-in`), preventing any untrusted repository from silently hijacking model weights.
  - Added independent pinned SHA-256 verification (`BUNDLED_COMPACT_GNN_FILE_SHA256`) for the bundled package model.
- **GNN Diagnostics & Deterministic Self-Test:**
  - Added `ontograph doctor --gnn [--json]` running a real zero-mock Pure-NumPy Rel-GATv2 self-test verifying `AVAILABLE/VERIFIED/LOADED/EXECUTED/APPLIED` states, pinned reference score parity, causal deviation from `light_c1`, and `torch_loaded=False`.
  - Added thread-safe `InferenceEngine.gnn_telemetry()` counters with zero extra bytes added to compact MCP responses.
- **Release Engineering & Parity Gates:**
  - Updated `scripts/verify_release_install.py` (`<= 1.5 MiB` target / `<= 2 MiB` hard ceiling, pinned 9-file GNN archive check, rejects `.safetensors`/unpinned `.npz`, runs live vague bug localization asserting `compact_gnn` activation without `ONTOGRAPH_MODELS_DIR`).
  - Added `scripts/verify_gnn_parity_and_eval.py`, `tests/phase09/test_v210_gnn_release.py`, and CI parity checks (`sync_bundled_gnn.py --check`, `ontograph doctor --gnn --json`).

## [2.0.0] - 2026-12-26 (`ontograph-mcp`)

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
