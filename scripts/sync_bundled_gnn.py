"""Deterministically sync or verify the minimal Pure-NumPy GNN bundle for wheel packaging."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
FROZEN_SRC = REPO_ROOT / "artifacts" / "models" / "compact_typed_s42_full_v1"
BUNDLED_DST = (
    REPO_ROOT / "src" / "ontograph" / "data" / "models" / "compact_typed_s42_full_v1"
)

RUNTIME_VERBATIM_FILES: tuple[str, ...] = (
    "gnn_config.json",
    "gnn_feature_schema.json",
    "gnn_preprocessing.json",
    "ontograph_compact.npz",
    "ontograph_compact_tensors.json",
)
MANIFEST_HASHED_RUNTIME_FILES: tuple[str, ...] = (
    "gnn_config.json",
    "gnn_feature_schema.json",
    "gnn_preprocessing.json",
    "ontograph_compact.npz",
)
FROZEN_MANIFEST_SHA256 = "7b776c5718b3dc34fe898843c8716c7550a67e7d6b8806c8be429d3487842d0a"

MODEL_CARD_TEXT = """# OntoGraph Model Card — `compact_typed_s42_full_v1`

- **Model ID:** `compact_typed_s42_full_v1`
- **Architecture:** `RelGATv2Reranker` (`compact`, 2 layers, hidden 64, 4 heads)
- **Parameters:** `126,151` (`float32`, Pure-NumPy/SciPy CPU, zero PyTorch)
- **Input schema:** Frozen `features-v1` (40 dims)
  `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2`
- **Ontology:** `OGCSR v1` (6 node kinds, 18 directional relations)
  `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc`
- **Training provenance:** Commit `ddcfaf36e4d2451731d166d799b989f1b950115d`,
  dataset `c48d1f6c8771c38b3717c037f9575b109b7522cbae59ad2210b5516e29a8ecb1`,
  seed `42`, best epoch `20`.
- **Held-out eval (`n = 1,892`, 912 repo families, seed 42):**
  `nDCG@10 = 0.6116`, `MRR = 0.6345`, `Hit@10 = 0.8916`
  (vs `graph_assisted_c1` `0.5490` / `0.5717` / `0.8462` and
  `mlp_control` `0.6013` / `0.6262` / `0.8795`).
- **Intended use:** Candidate-file reranking on vague bug-localization and
  diagnostic queries inside local OntoGraph MCP sessions (not exact lookups).
- **Limitations:** Single seed (`42`); weights contain derived float32 numerical
  parameters only (no raw source code, issue text, URLs, or credentials).
"""

LICENSE_MODEL_TEXT = """OntoGraph Bundled Model Weights Notice (`OntoGraph-Model-Notice-v1`)

This directory contains derived numerical ranking parameters (`compact_typed_s42_full_v1`,
126,151 float32 values) produced by training `RelGATv2Reranker` on `OntoGraph-20K v1.1`.
The OntoGraph software source code is licensed separately under the MIT License (`LICENSE`).

These weight files contain no raw repository source code, patches, issue text, or training
records. Upstream training corpus attribution is documented in `NOTICE`. Historical dataset
metadata recorded `license_commit_verified=False` on a subset of upstream rows; raw datasets
remain excluded from this distribution.
"""

NOTICE_TEXT = """THIRD-PARTY DATASET ATTRIBUTION NOTICE (`compact_typed_s42_full_v1`)

The bundled `compact_typed_s42_full_v1` ranking weights were trained on `OntoGraph-20K v1.1`,
which aggregates and filters public software-engineering issue/PR corpora:

- Nebius `SWE-rebench-V2` & `SWE-rebench-V2-PRs` (CC-BY-4.0)
  https://huggingface.co/datasets/nebius/SWE-rebench-V2
  https://huggingface.co/datasets/nebius/SWE-rebench-V2-PRs
- `ibragim-bad/SWE-rebench-V2.1` (CC-BY-4.0)
  https://huggingface.co/datasets/ibragim-bad/SWE-rebench-V2.1
- PrimeIntellect `SWE-rebench-V2-Filtered-Verified` (CC-BY-4.0, exclusion lists only)
  https://huggingface.co/datasets/PrimeIntellect/SWE-rebench-V2-Filtered-Verified
- ByteDance-Seed `Multi-SWE-RL` (CC0-1.0, subject to any IP rights owned by ByteDance)
  https://huggingface.co/datasets/ByteDance-Seed/Multi-SWE-RL
- PrimeIntellect `Multi-SWE-RL-Verified` (cc0-with-bytedance-notice)
  https://huggingface.co/datasets/PrimeIntellect/Multi-SWE-RL-Verified
- Logics-MLLM `Logics-SWE-Env-2.5K` (ODC-BY v1.0)
  https://huggingface.co/datasets/Logics-MLLM/Logics-SWE-Env-2.5K
- BugsJS `bug-dataset` (MIT License)
  https://github.com/BugsJS/bug-dataset

All 17,278 corpus rows recorded permissive SPDX repository metadata (MIT, Apache-2.0,
BSD-3-Clause, BSD-2-Clause, ISC, CC0-1.0, Unlicense, MIT-0, PSF-2.0). Individual upstream
repositories retain their respective licenses; no raw source code is included here.
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_prod_manifest(src_manifest: dict[str, Any]) -> dict[str, Any]:
    files_map = {
        name: str(src_manifest["files"][name]) for name in MANIFEST_HASHED_RUNTIME_FILES
    }
    return {
        "model_id": "compact_typed_s42_full_v1",
        "model_architecture": src_manifest["model_architecture"],
        "model_variant": src_manifest["model_variant"],
        "packaging_profile": "production_numpy_npz",
        "source_frozen_manifest_sha256": FROZEN_MANIFEST_SHA256,
        "license_id": "OntoGraph-Model-Notice-v1",
        "parameter_count": src_manifest["parameter_count"],
        "num_layers": src_manifest["num_layers"],
        "hidden_dim": src_manifest["hidden_dim"],
        "num_heads": src_manifest["num_heads"],
        "num_node_kinds": src_manifest["num_node_kinds"],
        "num_relations": src_manifest["num_relations"],
        "input_feature_dim": src_manifest["input_feature_dim"],
        "seed": src_manifest["seed"],
        "best_epoch": src_manifest["best_epoch"],
        "preprocessing_mode": src_manifest["preprocessing_mode"],
        "preprocessing_digest": src_manifest["preprocessing_digest"],
        "schema_digest": src_manifest["schema_digest"],
        "ontology_schema_hash": src_manifest["ontology_schema_hash"],
        "dataset_digest": src_manifest["dataset_digest"],
        "training_code_commit": src_manifest["training_code_commit"],
        "torch_version": src_manifest["torch_version"],
        "baseline_and_residual_policy": src_manifest["baseline_and_residual_policy"],
        "safetensors_exported": False,
        "files": files_map,
    }


def sync_bundle() -> dict[str, str]:
    if not FROZEN_SRC.is_dir():
        raise SystemExit(f"Frozen model source directory missing: {FROZEN_SRC}")
    frozen_mf_path = FROZEN_SRC / "gnn_model_manifest.json"
    if _sha256(frozen_mf_path) != FROZEN_MANIFEST_SHA256:
        raise SystemExit("Frozen gnn_model_manifest.json SHA-256 mismatch")

    src_manifest = json.loads(frozen_mf_path.read_text(encoding="utf-8"))
    BUNDLED_DST.mkdir(parents=True, exist_ok=True)
    for stale in BUNDLED_DST.iterdir():
        if stale.is_file():
            stale.unlink()

    (BUNDLED_DST.parent.parent / "__init__.py").write_text("", encoding="utf-8")
    (BUNDLED_DST.parent / "__init__.py").write_text("", encoding="utf-8")

    for name in RUNTIME_VERBATIM_FILES:
        shutil.copy2(FROZEN_SRC / name, BUNDLED_DST / name)

    prod_mf = _build_prod_manifest(src_manifest)
    (BUNDLED_DST / "gnn_model_manifest.json").write_text(
        json.dumps(prod_mf, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (BUNDLED_DST / "MODEL_CARD.md").write_text(MODEL_CARD_TEXT, encoding="utf-8")
    (BUNDLED_DST / "LICENSE_MODEL").write_text(LICENSE_MODEL_TEXT, encoding="utf-8")
    (BUNDLED_DST / "NOTICE").write_text(NOTICE_TEXT, encoding="utf-8")

    return {p.name: _sha256(p) for p in sorted(BUNDLED_DST.iterdir()) if p.is_file()}


def verify_bundle() -> dict[str, str]:
    if not BUNDLED_DST.is_dir():
        raise SystemExit(f"Bundled model directory missing: {BUNDLED_DST}")
    digests = {p.name: _sha256(p) for p in sorted(BUNDLED_DST.iterdir()) if p.is_file()}
    expected_names = set(RUNTIME_VERBATIM_FILES) | {
        "gnn_model_manifest.json",
        "MODEL_CARD.md",
        "LICENSE_MODEL",
        "NOTICE",
    }
    if set(digests) != expected_names:
        raise SystemExit(
            f"Bundled file set mismatch: got={sorted(digests)} expected={sorted(expected_names)}"
        )
    if FROZEN_SRC.is_dir():
        for name in RUNTIME_VERBATIM_FILES:
            if digests[name] != _sha256(FROZEN_SRC / name):
                raise SystemExit(f"Bundled file drifted from frozen source: {name}")
        frozen_mf = json.loads((FROZEN_SRC / "gnn_model_manifest.json").read_text(encoding="utf-8"))
        expected_mf = json.dumps(_build_prod_manifest(frozen_mf), indent=2, sort_keys=True) + "\n"
        actual_mf = (BUNDLED_DST / "gnn_model_manifest.json").read_text(encoding="utf-8")
        if actual_mf != expected_mf:
            raise SystemExit("Bundled gnn_model_manifest.json drifted from generator")
    return digests


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync or check bundled Compact GNN runtime files.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    digests = sync_bundle() if args.write else verify_bundle()
    print(json.dumps(digests, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
