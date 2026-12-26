# Phase Y — External Tester Release Candidate Plan (`2.1.0rc1` / `2.1.0` Candidate)

## Current Status
**`UNVERIFIED` — Local release candidate verified; external multi-user tester round pending owner review and PR CI.**

## Tester Instructions (Once Approved)
1. **Install from candidate wheel (or `git+` branch):**
   ```bash
   uv tool install dist-v210/ontograph_mcp-2.1.0-py3-none-any.whl
   ontograph setup
   ```
2. **Verify installation & GNN execution:**
   ```bash
   ontograph --version
   ontograph status
   ontograph doctor --mcp
   ontograph doctor --gnn
   ```
3. **Reproducible bug check:** Open a multi-file repository in your coding agent and ask a vague symptom question without naming the file or function (e.g., *"Investigate why negative subtotals miscalculate tax and propose the minimal fix"*). Confirm `ontograph doctor --gnn` prints `state: APPLIED`, `model_source: bundled_package`, and `torch_loaded: False`.
4. **Feedback fields to record:** OS, Python version, coding agent, install time, indexing time, `doctor --gnn` output, actual ranker, target file hit, token usage (if exposed by client), and errors.

## Client Verification Distinction (Current Branch)
- **OpenCode:** Config generated + STDIO handshake + live `compact_gnn` invocation verified in isolated E2E (`verify_release_install.py`); live native post-tool hook verified historically on `v2.6.6` (Phase H–J).
- **Antigravity, VS Code, Cursor, Codex, Claude Code, Gemini CLI, Windsurf, Cline, Roo Code, JetBrains, Devin, Generic:** Config generation and unit tests verified; live interactive desktop IDE invocation with `2.1.0` bundled GNN pending tester round.
