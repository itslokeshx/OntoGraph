# OntoGraph V2 — Phase J Capability & Verification Matrix (J.1 & J.15)

**Branch:** `v2` (baseline `fd5f5a3` + J.2.B/J.3 hardening)  
**Verified OS:** Linux (`Linux-7.0.0-56-generic-x86_64`, Python `3.12.3`, `uv 0.14.0`)  
**Unverified OSes:** Native Windows and native macOS (not executed on this host).

---

## 1. Subsystem Verification Matrix (J.1 — Strict Separation of Verification Levels)

Verification levels are strictly separated and never conflated:
`Implemented` ≠ `Unit-Tested` ≠ `Subprocess-Tested` ≠ `Real-Host-Tested` ≠ `Mock-Provider-Tested` ≠ `Real-LLM-Tested`.

| Subsystem | Implemented | Unit-Tested | Real Subprocess-Tested | Real Host-Tested | Mock-Provider-Tested | Real LLM-Tested (`mimo-v2.6-flash-free`) | Unverified / Limitations |
|---|---|---|---|---|---|---|---|
| **Adaptive Optimization Controller** (`router.py`) | Yes | Yes | Yes (STDIO) | Yes (OpenCode) | Yes | Yes (Part D `J2`/`J3`) | Windows/macOS runners |
| **AST Structural & Polyglot Extraction** (`extractors/`) | Yes | Yes | Yes (6 unseen langs) | Yes | Yes | Yes (Go/TS/Py/Java/C++) | Live Rust LLM task not in 8-task suite (offline verified on `petgraph`) |
| **BM25 + Identifier Lexical Retrieval** (`lexical.py`) | Yes | Yes | Yes | Yes | Yes | Yes | — |
| **Sparse Personalized PageRank & Lifted Graph** (`lifted.py`) | Yes | Yes | Yes | Yes | Yes | Indirect (MCP/RepoMap) | — |
| **Selective Bounded Semantic Retrieval** (`semantic.py`, `semantic_onnx.py`) | Yes | Yes (local/mock ONNX) | Yes (local) | Yes | Yes | Indirect | `onnxruntime` optional binary not installed on host |
| **Pure-NumPy Frozen Rel-GATv2 GNN** (`compact_gnn`) | Yes | Yes | Yes (`torch_loaded=False`) | Yes | Yes | Yes (vague NL & diagnostics) | Frozen single-seed (`seed=42`, `n=1,892`) |
| **Minimal Sufficient Evidence Compiler** (`planner.py`, `markdown_renderer.py`, `contracts.py`) | Yes | Yes | Yes (`<= 9,800 B`, `EDIT-READY`) | Yes | Yes | Yes | — |
| **Compact 3-Tool MCP Interface** (`server.py`, `handlers.py`) | Yes | Yes | Yes (`1,605 B` / `1,639 B`) | Yes (`opencode`, `agy`, `vscode`, `codex`) | Yes | Yes (`opencode v2.6.6`) | OpenCode codemode hides tools behind `tools.search` |
| **Streaming Terminal Compression & Recovery** (`terminal.py`) | Yes | Yes | Yes (`ontograph run`/`recover`) | Yes (`opencode` plugin) | Yes | Yes (**`-89.1%` wire bytes**, **`-48.3%` fresh input/solved**) | Native Windows PTY/signal handling |
| **Shared Session Intelligence Ledger** (`session_ledger.py`) | Yes | Yes | Yes (`ontograph hook`) | Yes (`opencode v2.6.6`) | Yes (Scenarios A–F) | Yes (`J3` hybrid; `0` repeated reads) | Live cross-client non-OpenCode session hooks |
| **Historical Observation Masking (`I4`)** | Yes (opt-in) | Yes | Yes | Yes (`opencode`) | Yes (`3` prefix mutations) | **Not enabled (OFF by default)** | Real provider cache-invalidation impact under masking |
| **Honest 3-Category Telemetry / ROI** (`roi.py`, J.3) | Yes | Yes (`test_phase_j_validation.py`) | Yes (`ontograph roi --json`) | Yes | N/A (mock rejected) | Yes (`normalize_provider_usage`) | Live server cannot observe billing without host callback |
| **Two-Command CLI Setup & Dynamic Auth** (`setup_ux.py`) | Yes | Yes | Yes (isolated `uv tool install`) | Partial (Linux CLI) | N/A | N/A | Public PyPI install (unpublished); Windows/macOS TTY picker |
| **Very-Large Scale Cold Indexing (73K+ files)** | Yes | Yes (<=10K synth) | **Timeout `> 300 s`** on 73K `posthog` (~3.6 GiB RSS) | Warm index only | N/A | Not run live on 73K | Cold index latency/RAM at 70K+ files needs optimization |

---

## 2. Truthful 13-Client Integration Capability Matrix (J.15)

A client with a configuration generator is **never** described as live-verified unless tested against an actual installed runtime.

| Client ID | Config Generation | Real MCP Initialization | Native Hook Availability | Auto Terminal Compression | Shared Session Identity | Verified Cross-Surface Dedup | Dynamic Workspace Routing | Live LLM Evaluation Status | Notes / Limitations |
|---|---|---|---|---|---|---|---|---|---|
| **`opencode`** | Yes (`opencode.json`) | **Verified** (`opencode v2.6.6`, `✓ ontograph connected`) | **Yes** (`execute.after`, `session.context`, `session.compaction`) | **Verified live** (`ontograph.js`) | **Verified** (`event.sessionID`, trusted host) | **Verified** (mock + live `J3`) | **Verified** (`auto` + `--allowed-root`) | **Live-verified** (`96` trials, `48` clean paired) | Codemode hides MCP tools behind `tools.search`, reducing voluntary MCP calls |
| **`claude-code`** | Yes (`.mcp.json` / `~/.claude.json`) | Contract-tested only (uninstalled) | **Yes** (`PostToolUse:updatedToolOutput`) | Contract-tested (`ontograph hook --client claude-code`) | Supported (`session_id`, trusted host) | Unit/contract only | Config-verified (`${CLAUDE_PROJECT_DIR:-.}`) | **Unverified** (not installed locally) | Requires live verification on installed Claude Code binary |
| **`devin`** | Yes (`.devin/mcp_config.local.json`) | Contract-tested only (uninstalled) | **Yes** (`.devin/hooks.v1.json` `PostToolUse:updatedToolOutput`) | Contract-tested (`ontograph hook --client devin`) | Supported (`session_id`, trusted host) | Unit/contract only | Local container only | **Unverified** (not installed locally) | Cloud Devin cannot reach loopback STDIO/HTTP |
| **`antigravity`** | Yes (`~/.gemini/config/mcp_config.json`) | **Verified** (`agy 1.6.4` subprocess/historical v1 A/B) | **Unsupported** (`PostToolUse` lacks original tool output) | Fallback: CLI (`ontograph run`) | MCP session scope only (untrusted hook) | MCP-only (no native read hook) | **Verified** (`auto` + `--allowed-root`) | Historical v1 live A/B only (not V2 Phase J live) | Safe fallback to MCP + CLI preserved |
| **`vscode`** | Yes (`.vscode/mcp.json` / `~/.copilot/mcp-config.json`) | **Subprocess-verified** (`code 1.151.1`) | **Unsupported** (`postToolUse` cannot replace native tool output) | Fallback: CLI (`ontograph run`) | MCP session scope only | MCP-only | Config-verified (`${workspaceFolder}` / `auto`) | **Unverified** (GUI Copilot turn untested) | Safe fallback preserved |
| **`codex`** | Yes (`.codex/config.toml` / `~/.codex/config.toml`) | **Subprocess-verified** (`codex mcp list`, `0.180.0-alpha.5.1`) | **Unsupported** (no `updatedToolOutput` wire field) | Fallback: CLI (`ontograph run`) | MCP session scope only | MCP-only | Config-verified (`auto` + `--allowed-root`) | **Unverified** | Binary hook schema verified directly in Phase H |
| **`cursor`** | Yes (`.cursor/mcp.json` / `~/.cursor/mcp.json`) | Unverified (uninstalled) | **Unsupported** (`afterShellExecution` observational only) | Fallback: CLI (`ontograph run`) | MCP session scope only | MCP-only | Config-verified (`${workspaceFolder}` / `auto`) | **Unverified** (not installed locally) | Official schema + deeplink tested |
| **`gemini-cli`** | Yes (`.gemini/settings.json`) | Unverified (uninstalled) | **Unsupported** (`AfterTool` audit/deny/append only) | Fallback: CLI (`ontograph run`) | MCP session scope only | MCP-only | Config-verified (`auto`) | **Unverified** (not installed locally) | Official schema tested |
| **`windsurf`** | Yes (`~/.codeium/windsurf/mcp_config.json`) | Unverified (uninstalled) | **Unsupported** (`post_run_command` observational only) | Fallback: CLI (`ontograph run`) | MCP session scope only | MCP-only | No (`workspace` explicit) | **Unverified** (not installed locally) | Safe fallback preserved |
| **`cline`** | Yes (`cline_mcp_settings.json`) | Unverified (uninstalled) | **Unsupported** (`contextModification` append only) | Fallback: CLI (`ontograph run`) | MCP session scope only | MCP-only | No | **Unverified** (not installed locally) | Safe fallback preserved |
| **`roo-code`** | Yes (`.roo/mcp.json`) | Unverified (uninstalled) | **Unsupported** (no hook API) | Fallback: CLI (`ontograph run`) | MCP session scope only | MCP-only | No | **Unverified** (not installed locally) | Safe fallback preserved |
| **`jetbrains`** | Manual JSON snippet | Unverified (uninstalled) | **Unsupported** (no hook API) | Fallback: CLI (`ontograph run`) | MCP session scope only | MCP-only | No | **Unverified** (not installed locally) | Manual IDE paste required |
| **`generic`** | Yes (`mcp.json`) | **Subprocess-verified** (`mcp==2.4.1`) | **Unsupported** | Fallback: CLI (`ontograph run`) | MCP session scope only (hook rejected as untrusted) | MCP-only | **Verified** (`auto`) | **Unverified** | Tested against official Python `mcp` client |
