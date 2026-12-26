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

Default `--tool-profile compact` exposes 3 read-only tools (`1,754 B` `tools/list` wire payload; `<= 9,800 B` zero-spill Markdown):

| Tool | Role |
| --- | --- |
| `locate_bug` | Fault localization, query/log/stack-trace triage, and task/architecture context |
| `inspect_symbol` | Batched symbol lookup (`<= 8` symbols) and 1-hop call-graph inspection |
| `expand_context` | Targeted line-range expansion for folded regions (or `handle="status"`) |

## Calibrated v1 Results

| Benchmark | Measured Outcome |
| --- | --- |
| **Held-out GNN fault localization** (`n = 1,892`, `912` repo families, seed `42`) | `compact_gnn` `0.6116` `nDCG@10` · `0.6345` `MRR` · `0.8916` `Hit@10` (`+0.0630` over BM25; `+0.0103` over MLP; `511.6 KB` Pure-NumPy CPU, `10.5 ms` cold) |
| **Live headless `agy` A/B — `sqlalchemy`** (`697` Py files, `.git`-stripped) | `-14.8%` total tokens · `-14.3%` fresh input · `-10.5%` wall time (matched baseline on tested tasks, `6/6` runs) |
| **Live headless `agy` A/B — `nestjs/nest`** (`2,761` TS files, `.git`-stripped) | `-37.0%` cumulative input · `-18.5%` fresh input · `-27.4%` wall time (matched baseline on tested tasks, `6/6` runs) |
| **Live headless `agy` A/B — `PostHog`** (`73,771` files, `.git`-stripped) | Task 1 inline `-45.7%` cumulative input / `-32.0%` fresh / `-31.7%` wall time (`18`-run suite `-24.0%` fresh; matched baseline on tested runs) |
| **Scale & sync — `langgenius/dify`** (`17,705` Py+TS/TSX files) | `115.6 s` cold index (`1,155 MiB` peak RSS) · `261–268 ms` 1-file sync · `-52.6%` BPE payload tokens across 6 tasks (`7/7` responses `<= 9,800 B`) |

## Documentation & Dataset

- **Architecture & reference:** [`docs/TECHNICAL_OVERVIEW.md`](docs/TECHNICAL_OVERVIEW.md) · [`docs/mcp/README.md`](docs/mcp/README.md) · [`docs/mcp/clients.md`](docs/mcp/clients.md)
- **GNN dataset & model training:** [`docs/DATASET_AND_TRAINING.md`](docs/DATASET_AND_TRAINING.md) · [`OntoGraph-20K` on Hugging Face](https://huggingface.co/datasets/itslokeshx/OntoGraph-20K) · [`reports/phase03/`](reports/phase03/)
- **Live documentation site:** [Quickstart](https://ontograph-beta.vercel.app/docs/quickstart) · [Tools](https://ontograph-beta.vercel.app/docs/tools) · [Models & Dataset](https://ontograph-beta.vercel.app/docs/models) · [Benchmarks](https://ontograph-beta.vercel.app/benchmarks) · [Security](https://ontograph-beta.vercel.app/docs/security) · [Troubleshooting](https://ontograph-beta.vercel.app/docs/troubleshooting)

## Honest Limitations

- **Single training seed (`seed=42`):** Multi-seed (`>= 3` seeds) stability verification and retrained graph-ablation controls remain open.
- **GNN vs LightGBM margin:** `compact_gnn` (`0.6116`) significantly outperforms `mlp_control` (`0.6013`), `graph_assisted_c1` (`0.5490`), and `weighted_bm25` (`0.5487`), while its `+0.0065` margin over `lgb_tuned` (`0.6051`, 95% CI `[-0.0001, +0.0129]`) is not statistically significant; homogenized untyped-GNN control was skipped in Phase 3E.
- **Weight distribution & licensing:** Trained model weights stay outside the MIT-licensed wheel pending upstream dataset licensing review ([`docs/release/licensing_review.md`](docs/release/licensing_review.md)); provision locally via `ontograph setup-gnn --from <local_dir>` (or `ontograph runtime provision-model`).
- **Platform & language depth:** Primary verification is on Linux (`stdio` and loopback HTTP; macOS CI and native Windows NTFS symlink/TOCTOU parity remain pending). Deep AST analysis covers `Python` and `JS/JSX/TS/TSX`; `Go`, `Rust`, `Java/Kotlin`, and `C/C++` add structural import/call resolution via `[grammars]`.

## License

[MIT License](LICENSE) for OntoGraph source code. Upstream repository data and derived corpora are governed separately (see [`docs/DATASET_AND_TRAINING.md`](docs/DATASET_AND_TRAINING.md) and [`docs/release/licensing_review.md`](docs/release/licensing_review.md)).
