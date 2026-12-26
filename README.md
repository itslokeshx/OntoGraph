# OntoGraph

Local-first, read-only, CPU-only code intelligence and terminal output optimization for AI coding agents — zero external LLM calls, zero PyTorch on the read path, zero repository writes.

[Docs & Live Site](https://ontograph-beta.vercel.app/) · [PyPI (`ontograph-mcp`)](https://pypi.org/project/ontograph-mcp/2.1.0/) · [Install & Setup](https://ontograph-beta.vercel.app/setup) · [Benchmarks](https://ontograph-beta.vercel.app/benchmarks) · [Models & Dataset](https://ontograph-beta.vercel.app/docs/models) · `v2.1.0` · `Python 3.11+` · `MIT`

## Quickstart (Two Commands)

**1. Install · 2. Connect coding agents · 3. Select your projects · 4. Start coding normally.**

Requires [`uv`](https://docs.astral.sh/uv/getting-started/installation/) (Linux/macOS: `curl -LsSf https://astral.sh/uv/install.sh | sh`; Windows PowerShell: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`).

```bash
uv tool install ontograph-mcp
ontograph setup
```

> **Package name note:** Always install **`ontograph-mcp`** (bare PyPI `ontograph` is an unrelated `0.4.0` package). Upgrade anytime with `uv tool upgrade ontograph-mcp`, and verify distribution identity with `ontograph --version` (`ontograph 2.1.0 (ontograph-mcp==2.1.0)`). Offline wheel fallback: `uv tool install dist/ontograph_mcp-2.1.0-py3-none-any.whl`.

`ontograph setup` detects installed coding agents, asks where your coding projects live, configures code intelligence (and verified native output optimization where supported), verifies the local runtime, and prepares your project. Check live status anytime with `ontograph status`.

## Daily Use & Primary Commands

After setup, reopen your coding agent and code normally (e.g., *"Fix the checkout bug and run the relevant tests"*). Your coding agent decides when to call OntoGraph automatically.

| Command | Purpose |
| --- | --- |
| `ontograph setup` | Interactive setup for one or multiple coding agents and authorized project folders (`--repair`, `--disconnect`, `--rollback`, `--plain-text`, `--yes`) |
| `ontograph status` | Shows install health, configured vs live-connected agents, truthful indexing stages, terminal optimization state, and next action |
| `ontograph doctor --gnn` | Verifies bundled Pure-NumPy Rel-GATv2 (`compact_typed_s42_full_v1`) integrity and runs a deterministic self-test (`--json` supported) |
| `ontograph doctor` | Detailed runtime diagnostics and local MCP handshake verification |

Default `--tool-profile compact` exposes 3 read-only MCP tools (`1,605 B` `tools/list` result / `1,639 B` JSON-RPC envelope `<= 1,900 B`; `<= 9,800 B` inline Markdown): `locate_bug`, `inspect_symbol`, and `expand_context`. See [`docs/mcp/README.md`](docs/mcp/README.md) and [`docs/mcp/clients.md`](docs/mcp/clients.md) for all 13 supported clients and advanced flags.

## Calibrated Benchmarks

> Savings are **not guaranteed** and vary by task and repository size. Terminal output byte reductions are separate from provider-reported billing tokens (`input + cached + output`).

| Benchmark | Measured Outcome |
| --- | --- |
| **Phase J live paired trials** (`n = 48` matched runs across 12 clean cells, `OpenCode v2.6.6` + `opencode/mimo-v2.6-flash-free`) | In 48 matched live trials, OntoGraph V2 Hybrid used **`27.65%` fewer total tokens per solved task** (`51,783.2` vs `71,574.9` Native TPST), **`48.29%` fewer fresh input tokens per solved task**, and **`89.1%` fewer terminal output bytes** (`12/12` vs `10/12` solved). Across **all `96` scheduled trials** (including `37` free-tier provider rate-limit exits), aggregate TPST reduction vs Native was **`3.80%`** (`68,472.0` vs `71,180.4`). |
| **Phase K live Code Mode check** (`n = 6` serial trials, `OpenCode v2.6.6` + `opencode/mimo-v2.6-flash-free`, `6/6` solved, `0` rate limits) | Multi-file trace (`K-LIVE-2`): **`-57.4%` total tokens** (`32,622` vs `76,644`) and `-44.5%` wall time. Small 38-file bug fix (`K-LIVE-1`): **`+14.3%` regression** (`78,825` vs `68,989`). Trivial 1-file read (`K-LIVE-3`): agent correctly skipped OntoGraph (`0` MCP calls). |
| **Held-out GNN fault localization** (`n = 1,892`, `912` repo families, single seed `42`) | Bundled `compact_gnn` `0.6116` `nDCG@10` · `0.6345` `MRR` · `0.8916` `Hit@10` (`+0.0630` over BM25; `+0.0626` over `light_c1`; `+0.0103` over MLP; `511.6 KB` `.npz` Pure-NumPy CPU, `8.34 ms` `p50` across 1,890 real graphs) |
| **Scale & cold indexing** (`PostHog/posthog`, `73,771` files, Linux CPU) | `320.94 s` cold index (`72,710` indexed, `835,698` symbols, `1,942,287` canonical edges, `3,994 MiB` peak RSS, `3.95 GiB` DB, `quick_check=ok`); `1,050`-file repo indexes in `1.66 s` (`84.4 ms` body sync). |

## Upgrade, Migration & Uninstall

- **Upgrade:** `uv tool upgrade ontograph-mcp` (or reinstall from a new wheel). Existing editor configs and compatible workspace indexes are preserved.
- **Migrating from a legacy V1 install (`error: Executable already exists: ontograph`):** If a previous non-`uv` install (such as V1 `scripts/install.sh`, `pip`, or `pipx`) left `~/.local/bin/ontograph` outside `uv` ownership, `uv tool uninstall ontograph` will report that `ontograph` is not installed. Inspect the existing file first (`ls -la "$(command -v ontograph)"` and `head -n 5 "$(command -v ontograph)"`); if it points to an old OntoGraph virtualenv (e.g. `~/.local/share/ontograph/venv`), remove that legacy wrapper before running `uv tool install` — never blindly overwrite an unrelated executable.

Disconnect removes only OntoGraph-owned configs, adapters, and marked rules blocks while preserving unrelated editor settings and source repositories:

```bash
ontograph setup --disconnect --client <client> --workspace /path/to/repo
uv tool uninstall ontograph-mcp
# Optional: remove local caches/state manually after checking backups
# rm -rf ~/.cache/ontograph ~/.local/state/ontograph
```

## Documentation & Release Receipts

- **Architecture & clients:** [`docs/TECHNICAL_OVERVIEW.md`](docs/TECHNICAL_OVERVIEW.md) · [`docs/mcp/README.md`](docs/mcp/README.md) · [`docs/mcp/clients.md`](docs/mcp/clients.md)
- **GNN dataset & training:** [`docs/DATASET_AND_TRAINING.md`](docs/DATASET_AND_TRAINING.md) · [`OntoGraph-20K` on Hugging Face](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K) · [`reports/phase03/`](reports/phase03/)
- **Evaluation & readiness reports:** [`phase_j_acceptance.md`](reports/phase08/phase_j_acceptance.md) · [`phase_k_acceptance.md`](reports/phase08/phase_k_acceptance.md) · [`phase_l_acceptance.md`](reports/phase08/phase_l_acceptance.md) · [`phase_m_acceptance.md`](reports/phase08/phase_m_acceptance.md) · [`final_release_checklist.md`](reports/phase08/final_release_checklist.md) · [`CHANGELOG.md`](CHANGELOG.md)

## Honest Limitations

- **Bundled Pure-NumPy `compact_gnn` (zero PyTorch):** `ontograph-mcp>=2.1.0` bundles the verified minimal NPZ `compact_typed_s42_full_v1` Rel-GATv2 model (`126,151` params, `511.6 KB` `.npz`) directly inside the package and activates it automatically for vague bug-localization queries, keeping exact lookups on fast deterministic paths with `light_c1` fallback if unavailable. Optional `lgb_tuned`, PyTorch, and raw datasets remain excluded ([`docs/release/licensing_review.md`](docs/release/licensing_review.md)).
- **Platform & host hook verification:** Live end-to-end verification is primary on **Linux** (`x86_64` + live PyPI E2E). Native **Windows** (`windows-latest`), **macOS** (`macos-latest` arm64), and **Linux** (`ubuntu-latest`) isolated wheel and sdist E2E with live bundled `compact_gnn` passed in [`publish.yml` run `52012766191`](https://github.com/itslokeshx/OntoGraph/actions/runs/52012766191); WSL2 is still recommended on Windows for full POSIX symlink/TOCTOU parity, and interactive Windows/macOS desktop IDE sessions are untested. Native post-tool terminal output replacement is live-verified on `OpenCode v2.6.6` (config-generated for `Claude Code` and `Devin`); other clients use MCP + `ontograph run` CLI fallback.
- **Sample size & competitors:** Live LLM trials cover one free-tier model (`opencode/mimo-v2.6-flash-free`, `48` matched / `96` scheduled Phase J + `6` Phase K); external competitors were not benchmarked head-to-head.
- **Very large monorepos (73K+ files):** Initial cold indexing on 73K files takes ~5.3 min and ~4 GiB RAM/disk on CPU (background indexing allows coding to continue while preparing).

## License

[MIT License](LICENSE) for OntoGraph source code. Upstream repository datasets and derived model weights are governed separately (see [`docs/release/licensing_review.md`](docs/release/licensing_review.md)).
