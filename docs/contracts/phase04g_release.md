# Phase 4G Release Contract & Readiness Boundaries

Status: Release candidate on branch `phase4` (pre-merge, pre-publication).

## Supported Release Scope (Verified on Linux)

- **Transports:** `stdio` (default, zero open ports) and loopback `streamable-http` (`127.0.0.1` / `localhost` / `[::1]`).
- **Protocol:** `mcp==2.4.0` (`2026-07-28` + `2025-11-25` legacy handshake; official `@modelcontextprotocol/conformance@0.2.0` `32/32` applicable checks passing).
- **Seven Primary Read-Only Tools:** `get_codebase_context`, `get_task_context`, `locate_bug`, `find_symbol`, `trace_dependencies`, `expand_context`, `get_index_status`.
- **Lean Core Guarantee:** General intelligence and deterministic bug localization (`light`) operate strictly offline with zero GPU, zero external LLM, zero PyTorch, and zero LightGBM requirement.
- **Model Artifacts:** Distributed outside the lean wheel; verified via SHA-256 manifests (`docs/release/model_provenance.md`) and `ontograph doctor --mcp`. Missing/corrupted bundles degrade explicitly to `light` (`deg: true`, `ranker: "light_c1"`).

## Restricted / Unverified Scope (Do Not Overclaim)

- **Remote non-loopback HTTP & external OAuth IdP:** Disabled by default unless operator supplies `--allow-non-loopback --tls-terminated` and OAuth/JWT RS/ES config; live public IdP testing has not been performed.
- **macOS & native Windows NTFS parity:** CI matrix workflow committed in `.github/workflows/mcp-compat.yml` but unexecuted on macOS/Windows runners; use WSL on Windows until native Windows security tests pass.
- **IDE client coverage:** Only clients actually installed and tested in `reports/phase04/phase04g_client_compatibility.json` are marked tested; unavailable/paid clients remain explicitly `untested` / `documentation-verified`.
- **PyPI publication:** Not published yet; install locally from source or built wheel (`uv build`).
- **Token-efficiency claims:** Preliminary small-task measurements do not establish statistical superiority (formal controlled paired evaluation belongs to Phase 5).
- **Single-seed Phase 3 models:** Gate G3 (`≥ 3` seeds) and homogenized GNN ablation remain open scientific caveats.
