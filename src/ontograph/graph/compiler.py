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
from ontograph.graph.validation import load_and_validate_manifest, validate_graph_directory
from ontograph.workspace import ensure_private_dir


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_array_file(
    path: Path, arr: np.ndarray[Any, Any], *, mode: int = 0o600
) -> dict[str, Any]:
    raw = arr.tobytes(order="C")
    with path.open("wb") as fh:
        fh.write(raw)
        fh.flush()
        os.fsync(fh.fileno())
    with contextlib.suppress(OSError):
        os.chmod(path, mode)
    return {
        "filename": path.name,
        "dtype": str(arr.dtype),
        "shape": list(arr.shape),
        "length": int(arr.size),
        "byte_size": len(raw),
        "sha256": _sha256_bytes(raw),
    }


def _write_or_reuse_payload(
    payload_dir: Path,
    arrays: list[tuple[str, str, np.ndarray[Any, Any]]],
) -> tuple[dict[str, dict[str, Any]], bool]:
    """Write immutable OGCSR payload arrays once under `payload_dir`, or reuse if valid."""
    meta_path = payload_dir / "arrays_meta.json"
    if payload_dir.is_dir() and meta_path.is_file():
        try:
            existing_meta: dict[str, dict[str, Any]] = json.loads(
                meta_path.read_text(encoding="utf-8")
            )
            if all(
                (payload_dir / desc["filename"]).is_file()
                and (payload_dir / desc["filename"]).stat().st_size == int(desc["byte_size"])
                for desc in existing_meta.values()
            ):
                return existing_meta, True
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            pass

    ensure_private_dir(payload_dir.parent)
    tmp_pdir = Path(tempfile.mkdtemp(prefix=f".tmp_{payload_dir.name}_", dir=payload_dir.parent))
    try:
        arrays_meta: dict[str, dict[str, Any]] = {}
        for key, fname, arr in arrays:
            arrays_meta[key] = _write_array_file(tmp_pdir / fname, arr, mode=0o444)
        mp = tmp_pdir / "arrays_meta.json"
        with mp.open("wb") as fh:
            fh.write(json.dumps(arrays_meta, sort_keys=True).encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        with contextlib.suppress(OSError):
            os.chmod(mp, 0o444)
        if payload_dir.exists():
            # Clean stale broken payload_dir safely before replacing
            for ch in list(payload_dir.iterdir()):
                with contextlib.suppress(OSError):
                    os.chmod(ch, 0o600)
                    ch.unlink()
            with contextlib.suppress(OSError):
                payload_dir.rmdir()
        os.replace(tmp_pdir, payload_dir)
        return arrays_meta, False
    except Exception:
        for ch in tmp_pdir.iterdir():
            with contextlib.suppress(OSError):
                os.chmod(ch, 0o600)
                ch.unlink()
        with contextlib.suppress(OSError):
            tmp_pdir.rmdir()
        raise


def compile_ogcsr_generation(
    conn: sqlite3.Connection,
    dest_dir: Path,
    *,
    generation: int,
    build_config_id: str = "default",
    payload_root: Path | None = None,
) -> dict[str, Any]:
    """Compile staged SQLite nodes & trusted edges into validated OGCSR v1 arrays atomically."""
    # Deterministic dense ordering independent of SQLite autoincrement rowids: (kind, symbol_key)
    node_rows = conn.execute(
        "SELECT node_id FROM nodes WHERE kind != ? ORDER BY kind ASC, symbol_key ASC",
        (int(NodeKind.UNRESOLVED),),
    ).fetchall()

    n = len(node_rows)
    node_ids = np.array([int(r[0]) for r in node_rows], dtype="<u8")
    db_id_to_dense = {int(r[0]): idx for idx, r in enumerate(node_rows)}
    del node_rows

    # Deduplicate canonical (src_dense, dst_dense, family) tuples keeping highest confidence
    dedup_fwd: dict[tuple[int, int, int], float] = {}
    for row in conn.execute(
        "SELECT src_id, dst_id, family, confidence FROM edges WHERE trusted = 1"
    ):
        s_id = int(row[0])
        d_id = int(row[1])
        fam = int(row[2])
        conf_val = float(row[3])
        s_dense = db_id_to_dense.get(s_id)
        d_dense = db_id_to_dense.get(d_id)
        if s_dense is None or d_dense is None:
            continue
        if not (0 <= fam < NUM_FORWARD_RELATIONS):
            continue
        key = (s_dense, d_dense, fam)
        prev = dedup_fwd.get(key)
        if prev is None or conf_val > prev:
            dedup_fwd[key] = conf_val
    del db_id_to_dense

    e_canon = len(dedup_fwd)
    indptr = np.zeros(n + 1, dtype="<u8")
    rev_indptr = np.zeros(n + 1, dtype="<u8")

    if e_canon > 0:
        fwd_sorted = sorted(dedup_fwd.items(), key=lambda kv: (kv[0][0], kv[0][2], kv[0][1]))
        del dedup_fwd
        src_arr = np.fromiter((kv[0][0] for kv in fwd_sorted), dtype=np.int64, count=e_canon)
        indices = np.fromiter((kv[0][1] for kv in fwd_sorted), dtype="<u4", count=e_canon)
        edge_type = np.fromiter((kv[0][2] for kv in fwd_sorted), dtype="u1", count=e_canon)
        conf = np.fromiter((kv[1] for kv in fwd_sorted), dtype="<f4", count=e_canon)
        del fwd_sorted

        if n > 0:
            np.cumsum(np.bincount(src_arr, minlength=n).astype("<u8"), out=indptr[1:])

        rev_fam_arr = edge_type + np.uint8(REVERSE_OFFSET)
        rev_order = np.lexsort((src_arr, rev_fam_arr, indices))
        rev_dst_sorted = indices[rev_order].astype(np.int64, copy=False)
        rev_indices = src_arr[rev_order].astype("<u4", copy=False)
        rev_edge_type = rev_fam_arr[rev_order]
        rev_conf = conf[rev_order]
        if n > 0:
            np.cumsum(
                np.bincount(rev_dst_sorted, minlength=n).astype("<u8"), out=rev_indptr[1:]
            )
    else:
        indices = np.zeros(0, dtype="<u4")
        edge_type = np.zeros(0, dtype="u1")
        conf = np.zeros(0, dtype="<f4")
        rev_indices = np.zeros(0, dtype="<u4")
        rev_edge_type = np.zeros(0, dtype="u1")
        rev_conf = np.zeros(0, dtype="<f4")

    # Compute topology digest over node_ids + CSR arrays to detect identical unchanged payloads
    top_h = hashlib.sha256()
    for arr_part in (node_ids, indptr, indices, edge_type, conf):
        top_h.update(arr_part.tobytes(order="C"))
    topology_sha256 = top_h.hexdigest()

    array_specs: list[tuple[str, str, np.ndarray[Any, Any]]] = [
        ("node_ids", "node_ids.u64", node_ids),
        ("indptr", "indptr.u64", indptr),
        ("indices", "indices.u32", indices),
        ("edge_type", "edge_type.u8", edge_type),
        ("conf", "conf.f32", conf),
        ("reverse_indptr", "reverse_indptr.u64", rev_indptr),
        ("reverse_indices", "reverse_indices.u32", rev_indices),
        ("reverse_edge_type", "reverse_edge_type.u8", rev_edge_type),
        ("reverse_conf", "reverse_conf.f32", rev_conf),
    ]

    # Write into a staging temp directory in dest_dir.parent, validate, then atomic rename
    parent = ensure_private_dir(dest_dir.parent)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".tmp_graph_gen_{generation}_", dir=parent))
    try:
        payload_rel: str | None = None
        payload_reused = False
        if payload_root is not None:
            pdir_name = f"p_{topology_sha256[:16]}"
            pdir = payload_root / pdir_name
            arrays_meta, payload_reused = _write_or_reuse_payload(pdir, array_specs)
            payload_rel = f"../{payload_root.name}/{pdir_name}"
        else:
            arrays_meta = {
                key: _write_array_file(tmp_dir / fname, arr)
                for key, fname, arr in array_specs
            }

        payload_bytes_total = sum(int(m["byte_size"]) for m in arrays_meta.values())
        arrays_bytes_written = 0 if payload_reused else payload_bytes_total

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
            "topology_sha256": topology_sha256,
            "payload_dir": payload_rel,
            "payload_reused": payload_reused,
            "arrays_bytes_written": arrays_bytes_written,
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


def reuse_ogcsr_generation(
    prev_graph_dir: Path,
    dest_dir: Path,
    *,
    generation: int,
    build_config_id: str = "default",
) -> dict[str, Any] | None:
    """Publish a new OGCSR generation reusing an unchanged validated payload directory."""
    prev_manifest_path = prev_graph_dir / "manifest.json"
    if not prev_manifest_path.is_file():
        return None
    try:
        prev = json.loads(prev_manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(prev, dict):
        return None
    if (
        prev.get("magic") != "OGCSR"
        or prev.get("format_version") != OGCSR_FORMAT_VERSION
        or prev.get("schema_version") != SCHEMA_VERSION
        or prev.get("schema_hash") != ONTOLOGY_SCHEMA_HASH
    ):
        return None
    payload_rel = prev.get("payload_dir")
    if not isinstance(payload_rel, str) or not payload_rel:
        return None
    payload_target = (prev_graph_dir / payload_rel).resolve()
    if not payload_target.is_dir():
        return None

    manifest = {k: v for k, v in prev.items() if k != "manifest_sha256"}
    manifest["generation"] = generation
    manifest["build_config_id"] = build_config_id
    manifest["payload_reused"] = True
    manifest["arrays_bytes_written"] = 0
    canonical_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    manifest["manifest_sha256"] = _sha256_bytes(canonical_bytes)

    parent = ensure_private_dir(dest_dir.parent)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".tmp_graph_gen_{generation}_", dir=parent))
    try:
        manifest_path = tmp_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        with contextlib.suppress(OSError):
            os.chmod(manifest_path, 0o600)
        load_and_validate_manifest(tmp_dir, verify_checksums=False)
        if dest_dir.exists():
            raise FileExistsError(f"Graph generation directory already exists: {dest_dir}")
        os.replace(tmp_dir, dest_dir)
        return manifest
    except Exception:
        for child in tmp_dir.iterdir():
            with contextlib.suppress(OSError):
                child.unlink()
        with contextlib.suppress(OSError):
            tmp_dir.rmdir()
        return None
