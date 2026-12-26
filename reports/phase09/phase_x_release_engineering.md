# Phase X — Release Engineering Summary (`ontograph-mcp==2.1.0`)

- **Version & lockfile:** `pyproject.toml`, `src/ontograph/__init__.py`, `uv.lock`, `src/ontograph/data/install_manifest.json`, `website/src/data/install_manifest.json`, `README.md`, `CHANGELOG.md`, `docs/`, and `website/src/` bumped to `2.1.0` (manifests verified byte-identical via `cmp -s`; `scripts/install.ps1` strict CRLF verified).
- **CI release gates updated:**
  - `.github/workflows/ci.yml`: added `scripts/sync_bundled_gnn.py --check` and `tests/phase09/test_v210_gnn_release.py` to cross-platform smoke.
  - `.github/workflows/publish.yml`: added `scripts/sync_bundled_gnn.py --check` and `ontograph doctor --gnn --json` gate; preserved SHA-pinned actions, least-privilege permissions, protected `pypi` environment, and OIDC Trusted Publishing.
- **Negative release gates verified (`tests/phase09/test_v210_gnn_release.py`):**
  - Missing weights wheel rejected (`SystemExit`).
  - Tampered model SHA-256 wheel rejected (`SystemExit`).
  - Duplicate `.safetensors` wheel rejected (`SystemExit`).
  - Unpinned `.npz` outside model directory rejected (`SystemExit`).
  - `ontograph doctor --gnn` returns exit code `1` on missing or tampered model directory.
- **Built release candidate artifacts (local only — NOT published):**
  - `dist-v210/ontograph_mcp-2.1.0-py3-none-any.whl`: `1,234,885 B`, `sha256: 801dddc4c7228fb2235bd29efb508e5d074588bcaeb16b091bad669dd35542de`
  - `dist-v210/ontograph_mcp-2.1.0.tar.gz`: `1,194,804 B`, `sha256: 0fe9e84187f3395e55bffb69728fb0e7b809009309340f663d51ea4087ebbbcd`
  - `dist-v210-from-sdist/ontograph_mcp-2.1.0-py3-none-any.whl`: `1,234,885 B`, **identical `sha256: 801dddc4...`**
- **Zero dependency bloat:** `torch`, `torchvision`, `cuda`, `transformers`, and `lightgbm` remain absent from required dependencies.
- **Preserved invariants:** PyPI `2.0.0`, tag `v2.0.0` (`a4d787e`), `v2` (`de55d3d`), `v1` (`f029286`), and frozen Phase 1–3 files remain untouched.
