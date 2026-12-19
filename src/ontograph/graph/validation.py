"""OGCSR v1 immutable binary CSR/CSC graph validation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.config import OGCSR_FORMAT_VERSION, SCHEMA_VERSION
from ontograph.errors import GraphValidationError, SnapshotCorruptError
from ontograph.graph.ontology import (
    NUM_DIRECTIONAL_RELATIONS,
    NUM_FORWARD_RELATIONS,
    ONTOLOGY_SCHEMA_HASH,
    REVERSE_OFFSET,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def load_and_validate_manifest(
    graph_dir: Path,
    *,
    verify_checksums: bool = True,
) -> dict[str, Any]:
    """Load OGCSR v1 manifest.json and verify header + SHA-256 checksums of all arrays."""
    manifest_path = graph_dir / "manifest.json"
    if not manifest_path.is_file():
        raise SnapshotCorruptError(f"Missing OGCSR manifest: {manifest_path}")
    try:
        manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SnapshotCorruptError(f"Corrupt OGCSR manifest {manifest_path}: {exc}") from exc

    if manifest.get("magic") != "OGCSR":
        raise GraphValidationError(f"Invalid OGCSR magic: {manifest.get('magic')!r}")
    if manifest.get("format_version") != OGCSR_FORMAT_VERSION:
        raise GraphValidationError(
            f"Unsupported OGCSR format_version: {manifest.get('format_version')!r}"
        )
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise GraphValidationError(
            f"Incompatible graph schema_version: {manifest.get('schema_version')!r}"
        )
    if manifest.get("schema_hash") != ONTOLOGY_SCHEMA_HASH:
        raise GraphValidationError("Graph ontology schema_hash mismatch")
    if manifest.get("byte_order") != "little":
        raise GraphValidationError(f"Unsupported byte_order: {manifest.get('byte_order')!r}")

    arrays = manifest.get("arrays")
    if not isinstance(arrays, dict):
        raise GraphValidationError("Missing 'arrays' section in OGCSR manifest")

    required_arrays = (
        "node_ids",
        "indptr",
        "indices",
        "edge_type",
        "conf",
        "reverse_indptr",
        "reverse_indices",
        "reverse_edge_type",
        "reverse_conf",
    )
    for key in required_arrays:
        meta = arrays.get(key)
        if not isinstance(meta, dict):
            raise GraphValidationError(f"Missing array descriptor {key!r} in manifest")
        fpath = graph_dir / str(meta["filename"])
        if not fpath.is_file():
            raise SnapshotCorruptError(f"Missing graph binary array: {fpath}")
        actual_size = fpath.stat().st_size
        if actual_size != int(meta["byte_size"]):
            raise SnapshotCorruptError(
                f"Size mismatch for {fpath.name}: expected {meta['byte_size']}, got {actual_size}"
            )
        if verify_checksums:
            actual_sha = _sha256_file(fpath)
            if actual_sha != str(meta["sha256"]):
                raise SnapshotCorruptError(
                    f"SHA-256 mismatch for {fpath.name}: "
                    f"expected {meta['sha256']}, got {actual_sha}"
                )

    return manifest


def validate_graph_directory(graph_dir: Path) -> dict[str, Any]:
    """Perform full structural, bounds, finiteness, and transpose validation on OGCSR v1."""
    manifest = load_and_validate_manifest(graph_dir)
    n = int(manifest["node_count"])
    e_canon = int(manifest["canonical_edge_count"])
    e_fwd = int(manifest["forward_edge_count"])
    e_rev = int(manifest["reverse_edge_count"])

    if e_fwd != e_canon or e_rev != e_canon:
        raise GraphValidationError(
            f"Edge count mismatch: canon={e_canon}, fwd={e_fwd}, rev={e_rev}"
        )

    arrays_meta = manifest["arrays"]
    node_ids = np.fromfile(graph_dir / arrays_meta["node_ids"]["filename"], dtype="<u8")
    indptr = np.fromfile(graph_dir / arrays_meta["indptr"]["filename"], dtype="<u8")
    indices = np.fromfile(graph_dir / arrays_meta["indices"]["filename"], dtype="<u4")
    edge_type = np.fromfile(graph_dir / arrays_meta["edge_type"]["filename"], dtype="u1")
    conf = np.fromfile(graph_dir / arrays_meta["conf"]["filename"], dtype="<f4")

    rev_indptr = np.fromfile(graph_dir / arrays_meta["reverse_indptr"]["filename"], dtype="<u8")
    rev_indices = np.fromfile(graph_dir / arrays_meta["reverse_indices"]["filename"], dtype="<u4")
    rev_edge_type = np.fromfile(
        graph_dir / arrays_meta["reverse_edge_type"]["filename"], dtype="u1"
    )
    rev_conf = np.fromfile(graph_dir / arrays_meta["reverse_conf"]["filename"], dtype="<f4")

    if len(node_ids) != n:
        raise GraphValidationError(f"node_ids length {len(node_ids)} != node_count {n}")
    if len(np.unique(node_ids)) != n:
        raise GraphValidationError("Duplicate node_ids in dense mapping")
    if len(indptr) != n + 1 or len(rev_indptr) != n + 1:
        raise GraphValidationError("indptr/reverse_indptr length must equal node_count + 1")

    for name, ptr, elen in (
        ("indptr", indptr, e_fwd),
        ("reverse_indptr", rev_indptr, e_rev),
    ):
        if int(ptr[0]) != 0:
            raise GraphValidationError(f"{name}[0] must be 0, got {ptr[0]}")
        if np.any(ptr[1:] < ptr[:-1]):
            raise GraphValidationError(f"{name} is not monotonic non-decreasing")
        if int(ptr[-1]) != elen:
            raise GraphValidationError(f"{name}[-1] ({ptr[-1]}) != edge count ({elen})")

    for name, arr, expected in (
        ("indices", indices, e_fwd),
        ("edge_type", edge_type, e_fwd),
        ("conf", conf, e_fwd),
        ("reverse_indices", rev_indices, e_rev),
        ("reverse_edge_type", rev_edge_type, e_rev),
        ("reverse_conf", rev_conf, e_rev),
    ):
        if len(arr) != expected:
            raise GraphValidationError(f"{name} length {len(arr)} != {expected}")

    if e_fwd > 0:
        if n == 0 or int(indices.max()) >= n or int(rev_indices.max()) >= n:
            raise GraphValidationError("CSR/CSC destination index out of bounds")
        if int(edge_type.max()) >= NUM_FORWARD_RELATIONS:
            raise GraphValidationError("Forward edge_type exceeds 0..8 range")
        if (
            int(rev_edge_type.min()) < REVERSE_OFFSET
            or int(rev_edge_type.max()) >= NUM_DIRECTIONAL_RELATIONS
        ):
            raise GraphValidationError("Reverse edge_type outside 9..17 range")
        if not np.isfinite(conf).all() or not np.isfinite(rev_conf).all():
            raise GraphValidationError("Non-finite confidence values in graph arrays")

        # Verify exact transpose invariant: forward (u -> v, fam, c) == reverse (v -> u, fam+9, c)
        fwd_src = np.repeat(np.arange(n, dtype=np.uint32), np.diff(indptr).astype(np.int64))
        fwd_triples = sorted(
            zip(
                fwd_src.tolist(),
                indices.tolist(),
                edge_type.tolist(),
                [round(float(x), 6) for x in conf.tolist()],
                strict=True,
            )
        )
        rev_dst = np.repeat(np.arange(n, dtype=np.uint32), np.diff(rev_indptr).astype(np.int64))
        rev_as_fwd = sorted(
            zip(
                rev_indices.tolist(),
                rev_dst.tolist(),
                [int(t) - REVERSE_OFFSET for t in rev_edge_type.tolist()],
                [round(float(x), 6) for x in rev_conf.tolist()],
                strict=True,
            )
        )
        if fwd_triples != rev_as_fwd:
            raise GraphValidationError("Reverse CSC is not the exact transpose of forward CSR")

    return manifest
