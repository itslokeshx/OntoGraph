# OntoGraph `v0.1.0rc1` Release Notes (Phase 4 Complete on `phase4`)

> **Pre-publication release candidate:** Package version aligned to PEP 440 **`0.1.0rc1`** (`pyproject.toml`, `ontograph.__version__`, MCP server version, and built wheel `ontograph-0.1.0rc1-py3-none-any.whl`). OntoGraph is **not** published to PyPI yet and `phase4` has **not** been merged into `main`. Repository source code is licensed under the **MIT License** ([`LICENSE`](../../LICENSE)); see [`licensing_review.md`](licensing_review.md) for dataset/model boundaries.

## Highlights

- **Local-First Indexing & Graph Store (Phase 1):** Tree-sitter AST extraction (`Python`, `JS/JSX`, `TS/TSX`), SQLite WAL + FTS5 weighted lexical search, immutable `OGCSR v1` binary dependency graph (`6` node kinds, `18` directional edge IDs), crash-safe atomic snapshots, and SHA-256 CAS byte-exact recovery.
- **Diagnostic Distillation & Production Inference (Phases 2–4B):** Streaming log distillation (50K lines in `< 0.5s`), pattern-based secret redaction (`ProductionRedactor`), frozen 40-slot feature schema (`features-v1`), pickle-free model loaders with SHA-256 verification and in-memory TOCTOU protection (`fast` tuned LightGBM `976.5 KB`, `graph` compact typed GNN `511.6 KB`, `light` deterministic C1 fallback).
- **General Codebase Intelligence & Token Packing (Phases 4C–4D):** 9-intent task router, evidence-backed architecture overview, hub-dampened ontology task retrieval, symbol lookup, cycle-safe dependency/impact tracing, and `ontograph-pack-v1` progressive context packing (`minimal=800`, `balanced=1600`, `deep=3200` conservative reference tokens with explicit byte ceilings & zero silent drops).
- **Universal Read-Only MCP Server (Phases 4E–4G):** Official `mcp==2.4.0` SDK targeting spec `2026-07-28` (+ `2025-11-25` legacy handshake), `stdio` (default) and loopback `streamable-http`, 7 focused read-only tools, strict `"additionalProperties": false` + unknown-arg rejection, `proxy_headers=False`, DNS-rebinding & Origin checks, UTF-8 byte-validated transport limits, OAuth/JWT RS/ES support (non-loopback refused unless TLS + OAuth configured), `ontograph mcp-config` for 13 clients, `ontograph doctor --mcp`, and `50,000`-file stress testing.

## Phase 4G Additions

- **5K–50K Metadata-Scan Optimization:** Eliminated `PurePosixPath` churn and `6 × N` test-file rescans in `intelligence/context.py` and `intelligence/architecture.py` (`get_task_context` at `5,000` files: `390.33 ms` → `~33 ms` p50, **`>11×`** faster; `get_codebase_context` at `5,000` files: `85.96 ms` → `~40 ms` p50).
- **Upgraded `ontograph doctor --mcp`:** Verifies production model bundles (without importing `torch`/`lightgbm`), reports optional ML availability, transports, workspace status, and actionable troubleshooting hints.
- **Clean wheel / `uvx` / `pipx` + `light`/`fast`/`graph` verification:** Verified installed `ontograph-0.1.0rc1-py3-none-any.whl[mcp]` with `lightgbm==4.7.0`, `torch==2.16.0+cpu`, `safetensors==0.8.0`, and `artifacts/models/` in all 3 modes (`degraded=False`).
- **OpenCode `v2.6.6` live connect & reconnect:** Root-caused `No MCP servers configured` (`opencode mcp list` runs before async MCP init completes and omits `location[directory]`); confirmed live `status: "connected"` over **both** `stdio` and `streamable-http`, disconnect/reconnect (`204`), and `✓ ontograph  connected`.
- **Codex `0.179.0` schema verification:** Verified `codex mcp add` / `list` in isolated `CODEX_HOME` matches our generated TOML byte-for-byte (`enabled`).
- **Licensing & redistribution audit:** Added [`licensing_review.md`](licensing_review.md) with dependency/dataset/model notes and owner license options (no license selected unilaterally).

## Core & Optional Dependency License Inventory

| Package | Version (Locked) | License (from dist metadata) | Role |
| --- | --- | --- | --- |
| `numpy` | `2.5.5` | BSD-3-Clause / MIT / 0BSD / Zlib / CC0-1.0 | Core |
| `scipy` | `1.18.1` | BSD-3-Clause | Core |
| `tree-sitter` | `0.27.0` | MIT *(metadata unspecified in wheel)* | Core |
| `tree-sitter-python` | `0.25.0` | MIT | Core |
| `tree-sitter-javascript` | `0.25.0` | MIT | Core |
| `tree-sitter-typescript` | `0.23.2` | MIT | Core |
| `mcp` / `mcp-types` | `2.4.0` | MIT | Optional `[mcp]` |
| `pydantic` | `2.14.4` | MIT | Transitive `[mcp]` |
| `starlette` / `uvicorn` / `sse-starlette` | `1.11.2` / `0.58.0` / `4.0.1` | BSD-3-Clause | Transitive `[mcp]` |
| `anyio` / `jsonschema` / `PyJWT` | `4.16.0` / `4.26.0` / `2.15.1` | MIT | Transitive `[mcp]` |
| `httpx2` | `2.18.1` | BSD-3-Clause | Transitive `[mcp]` |
| `cryptography` | `51.0.1` | Apache-2.0 OR BSD-3-Clause | Transitive `[mcp]` |
| `opentelemetry-api` / `python-multipart` | `1.46.2` / `0.0.37` | Apache-2.0 | Transitive `[mcp]` |

*(Repository code license: **MIT License** — see [`LICENSE`](../../LICENSE). Private datasets `Corpus/` and `data/phase03*` remain excluded; trained weights stay outside the wheel pending upstream dataset-license review.)*
