"""Compile canonical SQLite graph nodes & trusted edges into immutable OGCSR v1 binaries."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.config import OGCSR_FORMAT_VERSION, SCHEMA_VERSION
from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    NUM_FORWARD_RELATIONS,
    ONTOLOGY_SCHEMA_HASH,
    REVERSE_OFFSET,
    NodeKind,
)
from ontograph.graph.validation import validate_graph_directory
from ontograph.workspace import ensure_private_dir


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_array_file(path: Path, arr: np.ndarray[Any, Any]) -> dict[str, Any]:
    raw = arr.tobytes(order="C")
    with path.open("wb") as fh:
        fh.write(raw)
        fh.flush()
        os.fsync(fh.fileno())
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return {
        "filename": path.name,
        "dtype": str(arr.dtype),
        "shape": list(arr.shape),
        "length": int(arr.size),
        "byte_size": len(raw),
        "sha256": _sha256_bytes(raw),
    }


def compile_ogcsr_generation(
    conn: sqlite3.Connection,
    dest_dir: Path,
    *,
    generation: int,
    build_config_id: str = "default",
) -> dict[str, Any]:
    """Compile staged SQLite nodes & trusted edges into validated OGCSR v1 arrays atomically."""
    # Deterministic dense ordering independent of SQLite autoincrement rowids: (kind, symbol_key)
    node_rows = conn.execute(
        "SELECT node_id, kind, symbol_key FROM nodes "
        "WHERE kind != ? ORDER BY kind ASC, symbol_key ASC",
        (int(NodeKind.UNRESOLVED),),
    ).fetchall()

    n = len(node_rows)
    node_ids = np.array([int(r[0]) for r in node_rows], dtype="<u8")
    db_id_to_dense = {int(r[0]): idx for idx, r in enumerate(node_rows)}

    edge_rows = conn.execute(
        "SELECT src_id, dst_id, family, confidence FROM edges WHERE trusted = 1"
    ).fetchall()

    # Deduplicate canonical (src_dense, dst_dense, family) tuples keeping highest confidence
    dedup_fwd: dict[tuple[int, int, int], float] = {}
    for row in edge_rows:
        s_id = int(row[0])
        d_id = int(row[1])
        fam = int(row[2])
        conf_val = float(row[3])
        if s_id not in db_id_to_dense or d_id not in db_id_to_dense:
            continue
        if not (0 <= fam < NUM_FORWARD_RELATIONS):
            continue
        s_dense = db_id_to_dense[s_id]
        d_dense = db_id_to_dense[d_id]
        key = (s_dense, d_dense, fam)
        prev = dedup_fwd.get(key)
        if prev is None or conf_val > prev:
            dedup_fwd[key] = conf_val

    fwd_sorted = sorted(dedup_fwd.items(), key=lambda kv: (kv[0][0], kv[0][2], kv[0][1]))
    e_canon = len(fwd_sorted)

    indptr = np.zeros(n + 1, dtype="<u8")
    indices = np.zeros(e_canon, dtype="<u4")
    edge_type = np.zeros(e_canon, dtype="u1")
    conf = np.zeros(e_canon, dtype="<f4")

    rev_entries: list[tuple[int, int, int, float]] = []
    for idx, ((s_d, d_d, fam), c_val) in enumerate(fwd_sorted):
        indptr[s_d + 1] += 1
        indices[idx] = d_d
        edge_type[idx] = fam
        conf[idx] = np.float32(c_val)
        rev_entries.append((d_d, fam + REVERSE_OFFSET, s_d, c_val))

    if n > 0:
        np.cumsum(indptr, out=indptr)

    rev_entries.sort(key=lambda item: (item[0], item[1], item[2]))
    rev_indptr = np.zeros(n + 1, dtype="<u8")
    rev_indices = np.zeros(e_canon, dtype="<u4")
    rev_edge_type = np.zeros(e_canon, dtype="u1")
    rev_conf = np.zeros(e_canon, dtype="<f4")

    for idx, (d_d, rev_fam, s_d, c_val) in enumerate(rev_entries):
        rev_indptr[d_d + 1] += 1
        rev_indices[idx] = s_d
        rev_edge_type[idx] = rev_fam
        rev_conf[idx] = np.float32(c_val)

    if n > 0:
        np.cumsum(rev_indptr, out=rev_indptr)

    # Write into a staging temp directory in dest_dir.parent, validate, then atomic rename
    parent = ensure_private_dir(dest_dir.parent)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".tmp_graph_gen_{generation}_", dir=parent))
    try:
        arrays_meta = {
            "node_ids": _write_array_file(tmp_dir / "node_ids.u64", node_ids),
            "indptr": _write_array_file(tmp_dir / "indptr.u64", indptr),
            "indices": _write_array_file(tmp_dir / "indices.u32", indices),
            "edge_type": _write_array_file(tmp_dir / "edge_type.u8", edge_type),
            "conf": _write_array_file(tmp_dir / "conf.f32", conf),
            "reverse_indptr": _write_array_file(tmp_dir / "reverse_indptr.u64", rev_indptr),
            "reverse_indices": _write_array_file(tmp_dir / "reverse_indices.u32", rev_indices),
            "reverse_edge_type": _write_array_file(
                tmp_dir / "reverse_edge_type.u8", rev_edge_type
            ),
            "reverse_conf": _write_array_file(tmp_dir / "reverse_conf.f32", rev_conf),
        }

        manifest: dict[str, Any] = {
            "magic": "OGCSR",
            "format_version": OGCSR_FORMAT_VERSION,
            "schema_version": SCHEMA_VERSION,
            "schema_hash": ONTOLOGY_SCHEMA_HASH,
            "generation": generation,
            "byte_order": "little",
            "node_order": "(kind, symbol_key)",
            "build_config_id": build_config_id,
            "node_count": n,
            "canonical_edge_count": e_canon,
            "forward_edge_count": e_canon,
            "reverse_edge_count": e_canon,
            "directed_edge_count": 2 * e_canon,
            "relation_map": {
                str(i): name for i, name in enumerate(DIRECTIONAL_RELATION_NAMES)
            },
            "arrays": arrays_meta,
        }
        canonical_bytes = json.dumps(
            manifest, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        manifest["manifest_sha256"] = _sha256_bytes(canonical_bytes)

        manifest_path = tmp_dir / "manifest.json"
        with manifest_path.open("wb") as fh:
            fh.write(json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        with contextlib.suppress(OSError):
            os.chmod(manifest_path, 0o600)

        # Validate every invariant before publishing
        validate_graph_directory(tmp_dir)

        if dest_dir.exists():
            # Never overwrite an active live generation directory; caller manages generation numbers
            raise FileExistsError(f"Graph generation directory already exists: {dest_dir}")
        os.replace(tmp_dir, dest_dir)
        # fsync parent directory where supported
        with contextlib.suppress(OSError):
            dfd = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        return manifest
    except Exception:
        # Best-effort cleanup of incomplete temp directory
        for child in tmp_dir.iterdir():
            with contextlib.suppress(OSError):
                child.unlink()
        with contextlib.suppress(OSError):
            tmp_dir.rmdir()
        raise
