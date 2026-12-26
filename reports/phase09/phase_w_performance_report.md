# Phase W — Installation Footprint, Performance & Offline Report

Source receipt: [phase_w_installation_size.json](file:///home/loki/Code/OntoGraph/reports/phase09/phase_w_installation_size.json).

## Exact Size Breakdown (Linux `x86_64`, Python `3.12.3`)
| Item | Bytes | Decimal MB | Binary MiB / KiB |
| --- | ---: | ---: | ---: |
| Wheel (`ontograph_mcp-2.1.0-py3-none-any.whl`) | `1,234,885` | `1.235 MB` | `1.178 MiB` (`1,205.94 KiB`) |
| Sdist (`ontograph_mcp-2.1.0.tar.gz`) | `1,194,804` | `1.195 MB` | `1.139 MiB` (`1,166.80 KiB`) |
| Installed `ontograph` package | `3,686,731` | `3.687 MB` | `3.52 MiB` |
| Bundled GNN dir (`compact_typed_s42_full_v1`) | `555,627` | `0.556 MB` | `542.60 KiB` |
| Complete isolated `uv tool` env (deduped inodes) | `215,884,667` | `215.885 MB` | `205.88 MiB` |

*(Incremental download vs `2.0.0` wheel `747,456 B`: `+487,429 B` / `+476.00 KiB`, well inside the `1.5 MiB` target.)*

## Memory, Latency & Offline Operation
- **Uncached install duration:** `12.87 s`
- **CLI startup (`ontograph --version`):** `382.95 ms`
- **RSS:** Idle `41.40 MiB` → GNN-loaded `64.82 MiB` (**`+23.42 MiB` incremental** incl. SciPy `erf`), Peak `65.29 MiB`
- **Cold GNN self-test:** Load `15.26 ms`, first inference `205.91 ms` (lazy `scipy.special.erf` import), total `223.63 ms`
- **Warm GNN inference (selftest 5-node graph, 30 calls):** `p50 = 0.8408 ms`, `p95 = 0.9589 ms`, `max = 15.8451 ms` (vs `light_c1`: `p50 = 0.0515 ms`, `p95 = 0.0612 ms`)
- **Warm GNN inference (1,890 real held-out repo graphs):** `p50 = 8.3449 ms`, `p95 = 61.6281 ms`, `max = 163.6701 ms`
- **Offline verification (`UV_OFFLINE=1`, dead proxies `127.0.0.1:9`):** `ontograph doctor --gnn --json` returned `state="APPLIED"`, `model_source="bundled_package"`, `torch_loaded=false`.
- **Cross-platform note:** Native Windows x64 and macOS arm64 footprint/latency runs remain pending remote GitHub Actions CI execution on `release/v2.1.0-gnn`.
