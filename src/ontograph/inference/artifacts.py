"""Secure, pickle-free model artifact verification & loading (Phase 4A).

Enforces:
  - Strict regular-file / non-symlink reads confined to the bundle root (`O_NOFOLLOW`).
  - Manifest SHA-256 verification of every listed file.
  - Rejection of pickle/checkpoint extensions (`.pkl`, `.pickle`, `.pt`, `.pth`, `.ckpt`).
  - Schema & ontology verification derived from live runtime code constants.
  - Optional provenance digest verification against frozen Phase 3 training digest.
  - Safe NPZ loading (`allow_pickle=False`) or Safetensors loading with shape/dtype/NaN checks.
"""

from __future__ import annotations

import io
import json
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.inference.config import (
    EXPECTED_COMPACT_GNN_ARCH,
    EXPECTED_COMPACT_GNN_PARAM_COUNT,
    EXPECTED_COMPACT_GNN_VARIANT,
    EXPECTED_LIGHTGBM_MODEL_FAMILY,
    EXPECTED_TRAINING_DATASET_DIGEST,
    InferenceConfig,
)
from ontograph.inference.contracts import ArtifactVerificationError
from ontograph.training.features import FeaturePreprocessor
from ontograph.training.schema import (
    FEATURE_DIM,
    NUM_DIRECTIONAL_RELATIONS,
    NUM_NODE_KINDS,
    assert_schema_compatibility,
    sha256_bytes,
)

_FORBIDDEN_SUFFIXES: frozenset[str] = frozenset(
    {".pkl", ".pickle", ".joblib", ".pt", ".pth", ".ckpt", ".bin"}
)
_ALLOWED_WEIGHT_DTYPES: frozenset[str] = frozenset({"float32"})
_LGBM_REQUIRED_FILES: frozenset[str] = frozenset(
    {
        "lightgbm_config.json",
        "lightgbm_feature_schema.json",
        "lightgbm_model.txt",
    }
)
_GNN_REQUIRED_FILES: frozenset[str] = frozenset(
    {
        "gnn_config.json",
        "gnn_feature_schema.json",
        "gnn_preprocessing.json",
    }
)


@dataclass(frozen=True)
class VerifiedLightGBMBundle:
    """Verified LightGBM native text bundle ready for lazy booster loading."""

    bundle_dir: Path
    model_path: Path
    model_id: str
    model_version: str
    best_iteration: int
    protect_direct_anchors: bool
    schema_digest: str
    ontology_schema_hash: str
    dataset_digest: str
    model_size_bytes: int
    model_sha256: str
    lightgbm_version_trained: str
    model_text: str = field(repr=False)


@dataclass(frozen=True)
class VerifiedGNNBundle:
    """Verified pickle-free Compact Rel-GATv2 bundle ready for lazy Pure-NumPy/PyTorch loading."""

    bundle_dir: Path
    weights_path: Path
    weights_format: str  # "npz" | "safetensors"
    model_id: str
    model_version: str
    model_config: dict[str, Any]
    preprocessor: FeaturePreprocessor
    parameter_count: int
    schema_digest: str
    ontology_schema_hash: str
    dataset_digest: str
    weights_size_bytes: int
    weights_sha256: str
    torch_version_trained: str
    expected_tensors: tuple[dict[str, Any], ...] | None


def _validate_bundle_root(bundle_dir: Path) -> Path:
    raw = str(bundle_dir)
    if not raw or "\x00" in raw:
        raise ArtifactVerificationError("Empty or NUL-containing model bundle path")
    if not bundle_dir.exists():
        raise ArtifactVerificationError(f"Model bundle directory does not exist: {bundle_dir}")
    lst = os.lstat(bundle_dir)
    if stat.S_ISLNK(lst.st_mode):
        raise ArtifactVerificationError(f"Refusing symlinked model bundle directory: {bundle_dir}")
    if not stat.S_ISDIR(lst.st_mode):
        raise ArtifactVerificationError(f"Model bundle path is not a directory: {bundle_dir}")
    return bundle_dir.resolve()


def _validate_member_name(name: str) -> str:
    if (
        not name
        or "\x00" in name
        or "/" in name
        or "\\" in name
        or name in (".", "..")
        or Path(name).is_absolute()
    ):
        raise ArtifactVerificationError(f"Unsafe manifest filename: {name!r}")
    if Path(name).suffix.lower() in _FORBIDDEN_SUFFIXES:
        raise ArtifactVerificationError(f"Forbidden pickle/checkpoint artifact file: {name!r}")
    return name


def _safe_read_regular_bytes(root: Path, filename: str, *, max_bytes: int) -> bytes:
    clean = _validate_member_name(filename)
    candidate = root / clean
    if not candidate.resolve().is_relative_to(root):
        raise ArtifactVerificationError(f"Artifact path escapes bundle directory: {filename!r}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(candidate, flags)
    except OSError as exc:
        raise ArtifactVerificationError(f"Cannot safely open artifact {clean!r}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ArtifactVerificationError(f"Non-regular artifact file rejected: {clean!r}")
        if st.st_size > max_bytes:
            raise ArtifactVerificationError(
                f"Artifact {clean!r} exceeds size cap ({st.st_size} > {max_bytes} bytes)"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ArtifactVerificationError(
                    f"Artifact {clean!r} grew past size cap ({total} > {max_bytes} bytes)"
                )
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _verify_manifest_files(
    root: Path,
    file_hashes: Mapping[str, Any],
    *,
    required: frozenset[str],
    max_file_bytes: int,
) -> dict[str, bytes]:
    if not isinstance(file_hashes, Mapping) or not file_hashes:
        raise ArtifactVerificationError("Manifest 'files' mapping is missing or empty")
    missing_req = sorted(required - set(file_hashes.keys()))
    if missing_req:
        raise ArtifactVerificationError(f"Manifest missing required files: {missing_req}")
    loaded: dict[str, bytes] = {}
    for raw_name, expected_sha in sorted(file_hashes.items()):
        name = _validate_member_name(str(raw_name))
        if not isinstance(expected_sha, str) or len(expected_sha) != 64:
            raise ArtifactVerificationError(f"Invalid SHA-256 hash entry for {name!r}")
        raw = _safe_read_regular_bytes(root, name, max_bytes=max_file_bytes)
        actual_sha = sha256_bytes(raw)
        if actual_sha != expected_sha.lower():
            raise ArtifactVerificationError(
                f"SHA-256 mismatch for {name!r}: expected {expected_sha[:12]}..., "
                f"got {actual_sha[:12]}..."
            )
        loaded[name] = raw
    return loaded


def _parse_json_bytes(name: str, raw: bytes) -> dict[str, Any]:
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactVerificationError(f"Invalid JSON in {name!r}: {exc}") from exc
    if not isinstance(obj, dict):
        raise ArtifactVerificationError(f"Expected JSON object in {name!r}")
    return obj


def _reject_extra_pickle_files(root: Path) -> None:
    for entry in root.iterdir():
        if entry.suffix.lower() in _FORBIDDEN_SUFFIXES:
            raise ArtifactVerificationError(
                f"Forbidden pickle/checkpoint file present in bundle directory: {entry.name!r}"
            )


def verify_lightgbm_bundle(
    bundle_dir: Path,
    config: InferenceConfig,
) -> VerifiedLightGBMBundle:
    """Verify integrity, hashes, schema, size, and provenance of a LightGBM text bundle."""
    root = _validate_bundle_root(bundle_dir)
    _reject_extra_pickle_files(root)
    mf_raw = _safe_read_regular_bytes(root, "lightgbm_model_manifest.json", max_bytes=512 * 1024)
    mf = _parse_json_bytes("lightgbm_model_manifest.json", mf_raw)

    if str(mf.get("model_family")) != EXPECTED_LIGHTGBM_MODEL_FAMILY:
        raise ArtifactVerificationError(
            f"Unexpected LightGBM model_family: {mf.get('model_family')!r}"
        )

    files = _verify_manifest_files(
        root,
        mf.get("files", {}),
        required=_LGBM_REQUIRED_FILES,
        max_file_bytes=max(config.max_artifact_bytes, 512 * 1024),
    )

    fschema = _parse_json_bytes(
        "lightgbm_feature_schema.json", files["lightgbm_feature_schema.json"]
    )
    cfg = _parse_json_bytes("lightgbm_config.json", files["lightgbm_config.json"])
    try:
        assert_schema_compatibility(
            schema_version=fschema.get("schema_version"),
            schema_digest=mf.get("schema_digest"),
            ontology_hash=mf.get("ontology_schema_hash"),
        )
    except ValueError as exc:
        raise ArtifactVerificationError(str(exc)) from exc

    if int(fschema.get("feature_dim", -1)) != FEATURE_DIM:
        raise ArtifactVerificationError(
            f"LightGBM feature_dim mismatch: {fschema.get('feature_dim')} != {FEATURE_DIM}"
        )
    ds_digest = str(mf.get("dataset_digest", ""))
    if config.require_expected_training_digest and ds_digest != EXPECTED_TRAINING_DATASET_DIGEST:
        raise ArtifactVerificationError(
            f"Unexpected training dataset_digest: {ds_digest[:16]}... "
            f"(expected {EXPECTED_TRAINING_DATASET_DIGEST[:16]}...)"
        )

    model_bytes = files["lightgbm_model.txt"]
    if len(model_bytes) > config.max_artifact_bytes:
        raise ArtifactVerificationError(
            f"LightGBM model exceeds max_artifact_bytes ({len(model_bytes)} > "
            f"{config.max_artifact_bytes})"
        )
    try:
        model_text = model_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ArtifactVerificationError("lightgbm_model.txt is not valid UTF-8 text") from exc
    if "tree" not in model_text.splitlines()[:5]:
        raise ArtifactVerificationError("lightgbm_model.txt missing expected LightGBM tree header")

    best_iter = int(mf.get("best_iteration", 0))
    if best_iter < 1:
        raise ArtifactVerificationError(f"Invalid LightGBM best_iteration: {best_iter}")

    if "protect_direct_anchors" not in cfg:
        raise ArtifactVerificationError("lightgbm_config.json missing protect_direct_anchors")
    protect_anchors = bool(cfg["protect_direct_anchors"])
    lgb_ver = str(mf.get("lightgbm_version", "unknown"))

    return VerifiedLightGBMBundle(
        bundle_dir=root,
        model_path=root / "lightgbm_model.txt",
        model_id=root.name,
        model_version=f"{EXPECTED_LIGHTGBM_MODEL_FAMILY}:iter{best_iter}:s{mf.get('seed', 'x')}",
        best_iteration=best_iter,
        protect_direct_anchors=protect_anchors,
        schema_digest=str(mf["schema_digest"]),
        ontology_schema_hash=str(mf["ontology_schema_hash"]),
        dataset_digest=ds_digest,
        model_size_bytes=len(model_bytes),
        model_sha256=sha256_bytes(model_bytes),
        lightgbm_version_trained=lgb_ver,
        model_text=model_text,
    )


def verify_compact_gnn_bundle(
    bundle_dir: Path,
    config: InferenceConfig,
) -> VerifiedGNNBundle:
    """Verify integrity, hashes, schema, preprocessing, and size of a Compact GNN bundle."""
    root = _validate_bundle_root(bundle_dir)
    _reject_extra_pickle_files(root)
    mf_raw = _safe_read_regular_bytes(root, "gnn_model_manifest.json", max_bytes=512 * 1024)
    mf = _parse_json_bytes("gnn_model_manifest.json", mf_raw)

    arch = str(mf.get("model_architecture", ""))
    variant = str(mf.get("model_variant", ""))
    if arch != EXPECTED_COMPACT_GNN_ARCH or variant != EXPECTED_COMPACT_GNN_VARIANT:
        raise ArtifactVerificationError(
            f"Unsupported production GNN bundle: arch={arch!r}, variant={variant!r} "
            f"(expected {EXPECTED_COMPACT_GNN_ARCH!r}, {EXPECTED_COMPACT_GNN_VARIANT!r})"
        )

    files = _verify_manifest_files(
        root,
        mf.get("files", {}),
        required=_GNN_REQUIRED_FILES,
        max_file_bytes=max(config.max_artifact_bytes, 512 * 1024),
    )

    fschema = _parse_json_bytes("gnn_feature_schema.json", files["gnn_feature_schema.json"])
    cfg_doc = _parse_json_bytes("gnn_config.json", files["gnn_config.json"])
    prep_doc = _parse_json_bytes("gnn_preprocessing.json", files["gnn_preprocessing.json"])
    try:
        assert_schema_compatibility(
            schema_version=fschema.get("schema_version"),
            schema_digest=mf.get("schema_digest"),
            ontology_hash=mf.get("ontology_schema_hash"),
        )
    except ValueError as exc:
        raise ArtifactVerificationError(str(exc)) from exc

    if int(mf.get("input_feature_dim", -1)) != FEATURE_DIM:
        raise ArtifactVerificationError("GNN input_feature_dim mismatch")
    if int(mf.get("num_relations", -1)) != NUM_DIRECTIONAL_RELATIONS:
        raise ArtifactVerificationError("GNN num_relations mismatch")
    if int(mf.get("num_node_kinds", -1)) != NUM_NODE_KINDS:
        raise ArtifactVerificationError("GNN num_node_kinds mismatch")

    ds_digest = str(mf.get("dataset_digest", ""))
    if config.require_expected_training_digest and ds_digest != EXPECTED_TRAINING_DATASET_DIGEST:
        raise ArtifactVerificationError(
            f"Unexpected training dataset_digest: {ds_digest[:16]}... "
            f"(expected {EXPECTED_TRAINING_DATASET_DIGEST[:16]}...)"
        )

    model_cfg = cfg_doc.get("model_config")
    if not isinstance(model_cfg, dict):
        raise ArtifactVerificationError("gnn_config.json missing model_config mapping")
    if str(model_cfg.get("variant")) != EXPECTED_COMPACT_GNN_VARIANT:
        raise ArtifactVerificationError("gnn_config.json variant does not match manifest")
    if int(model_cfg.get("input_dim", -1)) != FEATURE_DIM:
        raise ArtifactVerificationError("gnn_config.json input_dim mismatch")
    if int(model_cfg.get("num_relations", -1)) != NUM_DIRECTIONAL_RELATIONS:
        raise ArtifactVerificationError("gnn_config.json num_relations mismatch")
    if int(model_cfg.get("num_node_kinds", -1)) != NUM_NODE_KINDS:
        raise ArtifactVerificationError("gnn_config.json num_node_kinds mismatch")
    train_cfg = cfg_doc.get("train_config")
    if isinstance(train_cfg, dict) and str(train_cfg.get("relation_mode", "typed")) != "typed":
        raise ArtifactVerificationError(
            f"Unsupported GNN relation_mode: {train_cfg.get('relation_mode')!r} (expected 'typed')"
        )

    param_count = int(mf.get("parameter_count", -1))
    if config.require_compact_param_count and param_count != EXPECTED_COMPACT_GNN_PARAM_COUNT:
        raise ArtifactVerificationError(
            f"Unexpected Compact GNN parameter count: {param_count} != "
            f"{EXPECTED_COMPACT_GNN_PARAM_COUNT}"
        )

    try:
        preprocessor = FeaturePreprocessor.from_dict(prep_doc)
    except (KeyError, ValueError, TypeError) as exc:
        raise ArtifactVerificationError(f"Invalid GNN preprocessing config: {exc}") from exc
    if preprocessor.digest() != str(mf.get("preprocessing_digest", "")):
        raise ArtifactVerificationError("GNN preprocessing digest mismatch against manifest")

    npz_candidates = [k for k in files if k.endswith(".npz")]
    st_candidates = [k for k in files if k.endswith(".safetensors")]
    if not npz_candidates and not st_candidates:
        raise ArtifactVerificationError(
            "GNN manifest contains no safe .npz or .safetensors weights"
        )

    if config.prefer_safetensors and st_candidates:
        weights_name = sorted(st_candidates)[0]
        weights_format = "safetensors"
    elif npz_candidates:
        weights_name = sorted(npz_candidates)[0]
        weights_format = "npz"
    else:
        weights_name = sorted(st_candidates)[0]
        weights_format = "safetensors"

    weights_size = len(files[weights_name])
    if weights_size > config.max_artifact_bytes:
        raise ArtifactVerificationError(
            f"GNN weights exceed max_artifact_bytes ({weights_size} > {config.max_artifact_bytes})"
        )

    # Optional tensor sidecar metadata (strictly checked when present on disk).
    expected_tensors: tuple[dict[str, Any], ...] | None = None
    stem = Path(weights_name).stem
    sidecar_name = f"{stem}_tensors.json"
    if (root / sidecar_name).exists():
        sidecar_raw = _safe_read_regular_bytes(root, sidecar_name, max_bytes=512 * 1024)
        sidecar = _parse_json_bytes(sidecar_name, sidecar_raw)
        if isinstance(sidecar.get("tensors"), list):
            expected_tensors = tuple(dict(t) for t in sidecar["tensors"])
        if (
            weights_format == "npz"
            and "npz_sha256" in sidecar
            and sha256_bytes(files[weights_name]) != str(sidecar["npz_sha256"]).lower()
        ):
            raise ArtifactVerificationError("NPZ SHA-256 disagrees with *_tensors.json sidecar")
        if (
            weights_format == "safetensors"
            and "safetensors_sha256" in sidecar
            and sha256_bytes(files[weights_name]) != str(sidecar["safetensors_sha256"]).lower()
        ):
            raise ArtifactVerificationError(
                "Safetensors SHA-256 disagrees with *_tensors.json sidecar"
            )

    return VerifiedGNNBundle(
        bundle_dir=root,
        weights_path=root / weights_name,
        weights_format=weights_format,
        model_id=root.name,
        model_version=(
            f"{arch}:{variant}:L{model_cfg.get('num_layers')}:H{model_cfg.get('hidden_dim')}"
            f":s{mf.get('seed', 'x')}"
        ),
        model_config=dict(model_cfg),
        preprocessor=preprocessor,
        parameter_count=param_count,
        schema_digest=str(mf["schema_digest"]),
        ontology_schema_hash=str(mf["ontology_schema_hash"]),
        dataset_digest=ds_digest,
        weights_size_bytes=weights_size,
        weights_sha256=sha256_bytes(files[weights_name]),
        torch_version_trained=str(mf.get("torch_version", "unknown")),
        expected_tensors=expected_tensors,
    )


def load_gnn_weights_numpy(bundle: VerifiedGNNBundle) -> dict[str, np.ndarray]:
    """Load verified GNN weights into NumPy strictly without pickle and validate values."""
    raw = _safe_read_regular_bytes(
        bundle.bundle_dir,
        bundle.weights_path.name,
        max_bytes=bundle.weights_size_bytes,
    )
    if sha256_bytes(raw) != bundle.weights_sha256:
        raise ArtifactVerificationError(
            f"Weight file {bundle.weights_path.name!r} changed between verify and load"
        )
    if bundle.weights_format == "safetensors":
        try:
            from safetensors.numpy import load as st_load
        except ImportError as exc:
            raise ArtifactVerificationError(
                "safetensors package is required to load .safetensors weights"
            ) from exc
        try:
            arrays = {k: np.asarray(v) for k, v in st_load(raw).items()}
        except Exception as exc:
            raise ArtifactVerificationError(
                f"Failed to safely load Safetensors weights {bundle.weights_path.name}: {exc}"
            ) from exc
    else:
        try:
            with np.load(io.BytesIO(raw), allow_pickle=False) as z:
                arrays = {k: z[k].copy() for k in z.files}
        except Exception as exc:
            raise ArtifactVerificationError(
                f"Failed to safely load NPZ weights {bundle.weights_path.name}: {exc}"
            ) from exc

    if not arrays:
        raise ArtifactVerificationError("Loaded weight archive is empty")

    if bundle.expected_tensors is not None:
        exp_map = {str(t["name"]): t for t in bundle.expected_tensors}
        if set(arrays.keys()) != set(exp_map.keys()):
            missing = sorted(set(exp_map) - set(arrays))
            extra = sorted(set(arrays) - set(exp_map))
            raise ArtifactVerificationError(
                f"Tensor name mismatch: missing={missing[:5]}, extra={extra[:5]}"
            )
        for name, meta in exp_map.items():
            arr = arrays[name]
            exp_shape = tuple(int(d) for d in meta["shape"])
            exp_dtype = str(meta["dtype"])
            if arr.shape != exp_shape:
                raise ArtifactVerificationError(
                    f"Tensor {name!r} shape mismatch: {arr.shape} != {exp_shape}"
                )
            if str(arr.dtype) != exp_dtype:
                raise ArtifactVerificationError(
                    f"Tensor {name!r} dtype mismatch: {arr.dtype} != {exp_dtype}"
                )

    for name, arr in arrays.items():
        if str(arr.dtype) not in _ALLOWED_WEIGHT_DTYPES:
            raise ArtifactVerificationError(
                f"Unsupported weight dtype for {name!r}: {arr.dtype} (expected float32)"
            )
        if not np.all(np.isfinite(arr)):
            raise ArtifactVerificationError(f"Non-finite (NaN/Inf) weight detected in {name!r}")

    return arrays


__all__ = [
    "VerifiedGNNBundle",
    "VerifiedLightGBMBundle",
    "load_gnn_weights_numpy",
    "verify_compact_gnn_bundle",
    "verify_lightgbm_bundle",
]
