# OntoGraph

Local-first, CPU-only, read-only code intelligence and fault-localization MCP server for AI coding agents — zero external LLM calls, zero PyTorch on the read path, zero repository writes.

Indexes repositories offline into SQLite/FTS5, a packed content-addressed source cache, and an `mmap` binary dependency graph (`OGCSR v1`), then ranks bug-localization candidates with a **Pure-NumPy Rel-GATv2 GNN** (`511.6 KB`, `10.5 ms` cold init) and returns compact, evidence-backed Markdown (`<= 9,800 B` inline).

[Docs & Live Site](https://ontograph-beta.vercel.app/) · [Quickstart](https://ontograph-beta.vercel.app/docs/quickstart) · [Models & Dataset](https://ontograph-beta.vercel.app/docs/models) · [OntoGraph-20K (Hugging Face)](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K) · `v2.0.0` (`ontograph-mcp`) · `Python 3.11+` · `MIT`

## Quickstart (2-Step MCP Setup)

Requires Python `3.11+`, Git, and [`uv`](https://docs.astral.sh/uv/).

**Step 1 — Install (via `uv`):**

```bash
uv tool install "git+https://github.com/itslokeshx/OntoGraph.git"
```

> Bare PyPI `ontograph` is an unrelated package (`0.4.0`). `ontograph-mcp` (`2.0.0`) includes MCP and Tree-sitter grammars in core dependencies and installs from GitHub via `uv` or from a local wheel via `uv tool install dist/ontograph_mcp-2.0.0-py3-none-any.whl` (public PyPI publication pending final owner approval).

**Step 2 — Connect your MCP client & verify:**

```bash
ontograph setup --client <client> --workspace /path/to/repo --install-rules
ontograph doctor --mcp --workspace /path/to/repo
```

`ontograph serve` and `ontograph setup` default to `--tool-profile compact --wire-format markdown --bug-mode auto` (pass `--tool-profile full --wire-format json` for explicit legacy 7-tool JSON mode, or `--no-rules` to skip IDE rules).

Supports 13 MCP clients (`claude-code`, `cursor`, `antigravity`, `vscode`, `windsurf`, `codex`, `opencode`, `gemini-cli`, `cline`, `roo-code`, `jetbrains`, `devin`, `generic`). See [`docs/mcp/README.md`](docs/mcp/README.md) and the [Setup guide](https://ontograph-beta.vercel.app/setup) for client configs and `--dynamic` multi-repo mode.

## Compact MCP Toolset

Default `--tool-profile compact` exposes 3 read-only tools (`1,605 B` `tools/list` result / `1,639 B` JSON-RPC envelope `<= 1,900 B`; `<= 9,800 B` inline Markdown):

| Tool | Role |
| --- | --- |
| `locate_bug` | Fault localization, query/log/stack-trace triage, and task/architecture/diff context |
| `inspect_symbol` | Batched symbol lookup (`<= 8` symbols), call-graph impact, AST skeletons, and diff impact |
| `expand_context` | Targeted line-range expansion for folded regions (`handle="status"` or `"compress"`) |

## Calibrated Benchmarks

> Local wire payload bytes (`<= 9,800 B`) are distinct from provider-reported billing tokens (`input + cached + output`). All measurements below specify sample size, model, and caveats.

| Benchmark | Measured Outcome |
| --- | --- |
| **V2 Hybrid live paired trials** (`n = 48` matched trials across 12 clean cells, `OpenCode v2.6.6` + `opencode/mimo-v2.6-flash-free`) | In 48 matched live trials, OntoGraph V2 Hybrid used **`27.65%` fewer total tokens per solved task** (`51,783.2` vs `71,574.9` Native TPST), **`48.29%` fewer fresh input tokens per solved task**, and **`89.1%` fewer terminal output bytes**, solving `12/12` vs `10/12` Native (`V1`: `52,675.4` TPST `11/12`; `V2 MCP`: `66,603.7` TPST `9/12`). Across **all `96` scheduled trials** (including `37` free-tier provider rate-limit exits), aggregate TPST delta vs Native was **`-3.80%`** (`68,472.0` vs `71,180.4`). |
| **Held-out GNN fault localization** (`n = 1,892`, `912` repo families, single seed `42`) | `compact_gnn` `0.6116` `nDCG@10` · `0.6345` `MRR` · `0.8916` `Hit@10` (`+0.0630` over BM25; `+0.0103` over MLP; `511.6 KB` Pure-NumPy CPU, `10.5 ms` cold) |
| **Historical v1 headless `agy` A/B** (`gemini-helium-medium`, `.git`-stripped) | `sqlalchemy` (`697` Py, unseen, `6/6` runs): `-14.8%` total tokens, `-10.5%` wall time · `nestjs/nest` (`2,761` TS, *train-split overlap noted in Phase J.5*, `6/6` runs): `-37.0%` cumulative input · `PostHog` (`73,771` files, Task 1 inline `2/2` runs): `-45.7%` cumulative input (`18`-run suite `-24.0%` fresh) |
| **Scale & sync — `langgenius/dify`** (`17,705` Py+TS/TSX files) | `115.6 s` cold index (`1,155 MiB` peak RSS) · `261–268 ms` 1-file sync · `-52.6%` local BPE payload tokens across 6 tasks (`7/7` responses `<= 9,800 B`) |

## Uninstall & Disconnect

Disconnect removes only OntoGraph-owned MCP entries, adapters, and marked rules blocks while preserving unrelated editor settings and source repositories:

```bash
ontograph disconnect --client <client> --workspace /path/to/repo
uv tool uninstall ontograph-mcp
# Optional: remove local indexes/state manually after verifying backups
# rm -rf ~/.cache/ontograph ~/.local/state/ontograph
```

## Documentation & Dataset

- **Architecture & reference:** [`docs/TECHNICAL_OVERVIEW.md`](docs/TECHNICAL_OVERVIEW.md) · [`docs/mcp/README.md`](docs/mcp/README.md) · [`docs/mcp/clients.md`](docs/mcp/clients.md)
- **GNN dataset & model training:** [`docs/DATASET_AND_TRAINING.md`](docs/DATASET_AND_TRAINING.md) · [`OntoGraph-20K` on Hugging Face](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K) · [`reports/phase03/`](reports/phase03/)
- **Release & evaluation receipts:** [`reports/phase08/phase_j_acceptance.md`](reports/phase08/phase_j_acceptance.md) · [`reports/phase08/phase_k_acceptance.md`](reports/phase08/phase_k_acceptance.md) · [`reports/phase08/phase_k_platform_matrix.md`](reports/phase08/phase_k_platform_matrix.md)
- **Live documentation site:** [Quickstart](https://ontograph-beta.vercel.app/docs/quickstart) · [Tools](https://ontograph-beta.vercel.app/docs/tools) · [Models & Dataset](https://ontograph-beta.vercel.app/docs/models) · [Benchmarks](https://ontograph-beta.vercel.app/benchmarks) · [Security](https://ontograph-beta.vercel.app/docs/security) · [Troubleshooting](https://ontograph-beta.vercel.app/docs/troubleshooting)

## Honest Limitations

- **Limited live sample & provider throttling:** Live Phase J comparisons reflect 48 matched trials (96 scheduled, 37 free-tier provider rate-limit exits) on one model (`opencode/mimo-v2.6-flash-free`); external competitor tools were not benchmarked head-to-head.
- **Single training seed (`seed=42`) & GNN margin:** Multi-seed (`>= 3` seeds) verification remains open. `compact_gnn` (`0.6116`) significantly beats `mlp_control` (`0.6013`), `graph_assisted_c1` (`0.5490`), and `weighted_bm25` (`0.5487`), while its `+0.0065` margin over `lgb_tuned` (`0.6051`, 95% CI `[-0.0001, +0.0129]`) is not statistically significant.
- **Weight distribution & licensing:** Trained model weights stay outside the MIT-licensed wheel and sdist pending upstream dataset licensing review ([`docs/release/licensing_review.md`](docs/release/licensing_review.md)); deterministic `light_c1` ranking works without external weights, or provision a local bundle via `ontograph setup-gnn --from <local_dir>`.
- **Platform & host hook coverage:** Live end-to-end verification is Linux-only (`Ubuntu/Linux Mint x86_64`); native Windows 11 and macOS runners remain **UNVERIFIED**. Native post-tool terminal output replacement is live-verified on `OpenCode v2.6.6` (config-generated for `Claude Code` and `Devin`); other clients use MCP + `ontograph run` CLI.
- **Language depth:** Deep Tree-sitter AST extraction covers `Python` and `JS/JSX/TS/TSX`; `Go`, `Rust`, `Java/Kotlin`, and `C/C++` add structural import/call resolution via bundled grammars.

## License

[MIT License](LICENSE) for OntoGraph source code. Upstream repository data and derived corpora are governed separately (see [`docs/DATASET_AND_TRAINING.md`](docs/DATASET_AND_TRAINING.md) and [`docs/release/licensing_review.md`](docs/release/licensing_review.md)).
