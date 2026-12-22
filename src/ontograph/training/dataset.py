"""Shared safe release loader, contract validator, and CSR-packed runtime-local cache."""

from __future__ import annotations

import io
import json
import shutil
import tarfile
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from ontograph.training.schema import (
    EXPECTED_RELEASE_SCHEMA_DIGEST,
    FEATURE_DIM,
    FEATURE_SCHEMA_DIGEST,
    FEATURE_SCHEMA_VERSION,
    MAX_PROJECTION_EDGES,
    MAX_PROJECTION_NODES,
    NUM_DIRECTIONAL_RELATIONS,
    NUM_NODE_KINDS,
    ONTOLOGY_SCHEMA_HASH,
    PACKED_CACHE_VERSION,
    RELATION_PAIR_MAP,
    assert_schema_compatibility,
    sha256_file,
    sha256_json,
    validate_split_allowed,
)

REQUIRED_FEATURES_KEYS: tuple[str, ...] = (
    "features",
    "file_ids",
    "node_db_ids",
    "node_kinds",
    "file_mask",
    "selected_file_ids",
    "node_file_ids",
    "edge_src",
    "edge_dst",
    "edge_rel",
    "edge_conf",
)

REQUIRED_LABEL_KEYS: tuple[str, ...] = (
    "cand_to_proj_node",
    "node_to_cand_idx",
    "gt_cand_label",
    "gt_node_label",
)


@dataclass(frozen=True)
class CaseRecord:
    """Validated single-case graph and candidate arrays (labels separate from features)."""

    instance_id: str
    split: str
    cand_features: np.ndarray  # (N, 40) float32
    cand_file_ids: np.ndarray  # (N,) int64
    cand_to_node: np.ndarray  # (N,) int32
    cand_labels: np.ndarray  # (N,) int8
    node_kinds: np.ndarray  # (M,) int8
    node_file_mask: np.ndarray  # (M,) int8
    node_to_cand: np.ndarray  # (M,) int32
    node_labels: np.ndarray  # (M,) int8
    edge_src: np.ndarray  # (E,) int32
    edge_dst: np.ndarray  # (E,) int32
    edge_rel: np.ndarray  # (E,) int8
    edge_conf: np.ndarray  # (E,) float32


def verify_release_checksums(
    release_dir: Path, *, max_entries: int | None = None
) -> dict[str, Any]:
    """Verify SHA256SUMS entries inside a Phase 3C release directory."""
    sums_path = release_dir / "SHA256SUMS"
    if not sums_path.is_file():
        raise FileNotFoundError(f"Missing release checksum file: {sums_path}")
    root_resolved = release_dir.resolve()
    lines = [ln.strip() for ln in sums_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if max_entries is not None:
        lines = lines[:max_entries]
    mismatches: list[str] = []
    missing: list[str] = []
    checked = 0
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"Malformed SHA256SUMS line: {line!r}")
        expected_hash, raw_rel = parts[0].lower(), parts[1].strip().lstrip("*")
        target = (release_dir / raw_rel).resolve()
        if not target.is_relative_to(root_resolved):
            raise ValueError(f"Unsafe path traversal in SHA256SUMS: {raw_rel!r}")
        if not target.is_file():
            missing.append(raw_rel)
            continue
        actual_hash = sha256_file(target)
        if actual_hash != expected_hash:
            mismatches.append(raw_rel)
        checked += 1
    if missing or mismatches:
        raise ValueError(
            f"Release checksum verification failed: missing={len(missing)} "
            f"mismatches={len(mismatches)} (examples: {(missing + mismatches)[:5]})"
        )
    return {
        "release_dir": str(release_dir),
        "sums_sha256": sha256_file(sums_path),
        "entries_verified": checked,
        "verified": True,
    }


def validate_tar_member_name(name: str) -> str:
    """Reject absolute paths, backslashes, or `..` traversal in tar archive entries."""
    norm = name.replace("\\", "/")
    if not norm or norm.startswith("/"):
        raise ValueError(f"Unsafe absolute archive member path: {name!r}")
    parts = norm.split("/")
    if any(p == ".." for p in parts):
        raise ValueError(f"Unsafe parent traversal in archive member path: {name!r}")
    return norm


def iter_safe_tar_cases(
    tar_path: Path,
) -> list[tuple[str, dict[str, bytes]]]:
    """Safely read `<instance_id>/*` regular files from a `.tar.gz` shard into memory."""
    grouped: dict[str, dict[str, bytes]] = {}
    with tarfile.open(tar_path, "r:gz") as tf:
        for member in sorted(tf.getmembers(), key=lambda m: m.name):
            clean = validate_tar_member_name(member.name)
            if member.isdir():
                continue
            if not member.isfile():
                raise ValueError(
                    f"Refusing non-regular archive entry {member.name!r} in {tar_path.name}"
                )
            parts = clean.split("/")
            if len(parts) != 2:
                raise ValueError(f"Unexpected archive layout {member.name!r} in {tar_path.name}")
            case_id, filename = parts[0], parts[1]
            fh = tf.extractfile(member)
            if fh is None:
                raise ValueError(f"Unable to extract {member.name!r} from {tar_path.name}")
            grouped.setdefault(case_id, {})[filename] = fh.read()
    return sorted(grouped.items(), key=lambda item: item[0])


def safe_extract_tar(tar_path: Path, dest_dir: Path) -> list[Path]:
    """Extract a `.tar.gz` shard safely, rejecting traversal, symlinks, and devices."""
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    with tarfile.open(tar_path, "r:gz") as tf:
        for member in tf.getmembers():
            clean = validate_tar_member_name(member.name)
            target = (dest_root / clean).resolve()
            if not target.is_relative_to(dest_root):
                raise ValueError(f"Archive extraction escapes destination: {member.name!r}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise ValueError(
                    f"Refusing non-regular archive entry {member.name!r} in {tar_path.name}"
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            fh = tf.extractfile(member)
            if fh is None:
                raise ValueError(f"Failed to read archive entry {member.name!r}")
            target.write_bytes(fh.read())
            extracted.append(target)
    return extracted


def validate_case_arrays(
    *,
    instance_id: str,
    split: str,
    features_npz: Mapping[str, np.ndarray],
    labels_npz: Mapping[str, np.ndarray],
    features_manifest: Mapping[str, Any],
    verify_reverse_edges: bool = True,
) -> CaseRecord:
    """Validate every Phase 3C tensor, index, relation, and label invariant on load."""
    clean_split = validate_split_allowed(split)
    assert_schema_compatibility(
        schema_version=features_manifest.get("schema_version"),
        schema_digest=features_manifest.get("schema_digest"),
    )
    for k in REQUIRED_FEATURES_KEYS:
        if k not in features_npz:
            raise ValueError(f"{instance_id}: missing key {k!r} in features.npz")
    for k in REQUIRED_LABEL_KEYS:
        if k not in labels_npz:
            raise ValueError(f"{instance_id}: missing key {k!r} in alignment_and_labels.npz")

    feats = features_npz["features"]
    file_ids = features_npz["file_ids"]
    node_db_ids = features_npz["node_db_ids"]
    node_kinds = features_npz["node_kinds"]
    file_mask = features_npz["file_mask"]
    selected_file_ids = features_npz["selected_file_ids"]
    node_file_ids = features_npz["node_file_ids"]
    edge_src = features_npz["edge_src"]
    edge_dst = features_npz["edge_dst"]
    edge_rel = features_npz["edge_rel"]
    edge_conf = features_npz["edge_conf"]

    cand_to_node = labels_npz["cand_to_proj_node"]
    node_to_cand = labels_npz["node_to_cand_idx"]
    gt_cand_label = labels_npz["gt_cand_label"]
    gt_node_label = labels_npz["gt_node_label"]

    if feats.dtype != np.float32 or feats.ndim != 2 or feats.shape[1] != FEATURE_DIM:
        raise ValueError(f"{instance_id}: invalid features spec {feats.shape} {feats.dtype}")
    if not np.all(np.isfinite(feats)):
        raise ValueError(f"{instance_id}: non-finite values in features")

    n_cand = int(feats.shape[0])
    n_nodes = int(node_db_ids.shape[0])
    n_edges = int(edge_src.shape[0])

    if n_nodes > MAX_PROJECTION_NODES:
        raise ValueError(f"{instance_id}: node count {n_nodes} > {MAX_PROJECTION_NODES}")
    if n_edges > MAX_PROJECTION_EDGES:
        raise ValueError(f"{instance_id}: edge count {n_edges} > {MAX_PROJECTION_EDGES}")

    if file_ids.dtype != np.int64 or file_ids.shape != (n_cand,):
        raise ValueError(f"{instance_id}: invalid file_ids shape/dtype")
    if n_cand > 0 and len(np.unique(file_ids)) != n_cand:
        raise ValueError(f"{instance_id}: duplicate candidate file_ids")
    if node_db_ids.dtype != np.int64 or node_db_ids.ndim != 1:
        raise ValueError(f"{instance_id}: invalid node_db_ids shape/dtype")
    if n_nodes > 0 and len(np.unique(node_db_ids)) != n_nodes:
        raise ValueError(f"{instance_id}: duplicate node_db_ids")
    if node_kinds.dtype != np.int8 or node_kinds.shape != (n_nodes,):
        raise ValueError(f"{instance_id}: invalid node_kinds shape/dtype")
    if n_nodes > 0 and (int(node_kinds.min()) < 0 or int(node_kinds.max()) >= NUM_NODE_KINDS):
        raise ValueError(f"{instance_id}: node_kinds out of [0, {NUM_NODE_KINDS - 1}]")
    if file_mask.dtype != np.int8 or file_mask.shape != (n_nodes,):
        raise ValueError(f"{instance_id}: invalid file_mask shape/dtype")
    if n_nodes > 0 and not np.all((file_mask == 0) | (file_mask == 1)):
        raise ValueError(f"{instance_id}: file_mask must contain only 0/1")
    if node_file_ids.dtype != np.int64 or node_file_ids.shape != (n_nodes,):
        raise ValueError(f"{instance_id}: invalid node_file_ids shape/dtype")
    if selected_file_ids.dtype != np.int64 or selected_file_ids.ndim != 1:
        raise ValueError(f"{instance_id}: invalid selected_file_ids shape/dtype")
    if not np.array_equal(selected_file_ids, node_file_ids[file_mask == 1]):
        raise ValueError(f"{instance_id}: selected_file_ids != node_file_ids[file_mask == 1]")

    # Edge bounds, relation IDs, confidence bounds, and forward/reverse symmetry.
    if (
        edge_src.dtype != np.int32
        or edge_dst.dtype != np.int32
        or edge_rel.dtype != np.int8
        or edge_conf.dtype != np.float32
        or edge_dst.shape != (n_edges,)
        or edge_rel.shape != (n_edges,)
        or edge_conf.shape != (n_edges,)
    ):
        raise ValueError(f"{instance_id}: invalid edge array shapes or dtypes")
    if n_edges > 0:
        if n_nodes == 0:
            raise ValueError(f"{instance_id}: non-empty edges on zero-node graph")
        if int(edge_src.min()) < 0 or int(edge_src.max()) >= n_nodes:
            raise ValueError(f"{instance_id}: edge_src out of bounds [0, {n_nodes - 1}]")
        if int(edge_dst.min()) < 0 or int(edge_dst.max()) >= n_nodes:
            raise ValueError(f"{instance_id}: edge_dst out of bounds [0, {n_nodes - 1}]")
        if int(edge_rel.min()) < 0 or int(edge_rel.max()) >= NUM_DIRECTIONAL_RELATIONS:
            raise ValueError(f"{instance_id}: edge_rel out of [0, {NUM_DIRECTIONAL_RELATIONS - 1}]")
        if not np.all(np.isfinite(edge_conf)):
            raise ValueError(f"{instance_id}: non-finite edge_conf")
        if float(edge_conf.min()) < 0.0 or float(edge_conf.max()) > 1.0:
            raise ValueError(f"{instance_id}: edge_conf out of [0, 1]")

        if verify_reverse_edges and bool(features_manifest.get("include_reverse_edges", True)):
            fwd_edges: dict[tuple[int, int, int], float] = {}
            rev_edges: dict[tuple[int, int, int], float] = {}
            for s, d, r, cf in zip(
                edge_src.tolist(),
                edge_dst.tolist(),
                edge_rel.tolist(),
                edge_conf.tolist(),
                strict=True,
            ):
                if r < 9:
                    fwd_edges[(s, d, r)] = cf
                else:
                    rev_edges[(s, d, r)] = cf
            if len(fwd_edges) != len(rev_edges):
                raise ValueError(
                    f"{instance_id}: asymmetric forward ({len(fwd_edges)}) vs "
                    f"reverse ({len(rev_edges)}) edge counts"
                )
            for (s, d, r), cf in fwd_edges.items():
                expected = (d, s, RELATION_PAIR_MAP[r])
                if expected not in rev_edges:
                    raise ValueError(
                        f"{instance_id}: missing reverse edge for {(s, d, r)} -> {expected}"
                    )
                if abs(rev_edges[expected] - cf) > 1e-5:
                    raise ValueError(
                        f"{instance_id}: confidence mismatch on reverse edge {expected}"
                    )

    # Candidate <-> graph node mapping and label alignment checks.
    if cand_to_node.dtype != np.int32 or cand_to_node.shape != (n_cand,):
        raise ValueError(f"{instance_id}: invalid cand_to_proj_node shape/dtype")
    if node_to_cand.dtype != np.int32 or node_to_cand.shape != (n_nodes,):
        raise ValueError(f"{instance_id}: invalid node_to_cand_idx shape/dtype")
    if gt_cand_label.dtype != np.int8 or gt_cand_label.shape != (n_cand,):
        raise ValueError(f"{instance_id}: invalid gt_cand_label shape/dtype")
    if gt_node_label.dtype != np.int8 or gt_node_label.shape != (n_nodes,):
        raise ValueError(f"{instance_id}: invalid gt_node_label shape/dtype")

    if n_cand > 0:
        if not np.all((gt_cand_label == 0) | (gt_cand_label == 1)):
            raise ValueError(f"{instance_id}: gt_cand_label must be binary 0/1")
        if int(cand_to_node.min()) < -1 or int(cand_to_node.max()) >= n_nodes:
            raise ValueError(f"{instance_id}: cand_to_proj_node out of bounds")
    if n_nodes > 0:
        if not np.all((gt_node_label == 0) | (gt_node_label == 1)):
            raise ValueError(f"{instance_id}: gt_node_label must be binary 0/1")
        if int(node_to_cand.min()) < -1 or int(node_to_cand.max()) >= n_cand:
            raise ValueError(f"{instance_id}: node_to_cand_idx out of bounds")
        # Context nodes must never map to candidate rows or carry positive file labels.
        ctx_mask = file_mask == 0
        if np.any(node_to_cand[ctx_mask] != -1):
            raise ValueError(f"{instance_id}: context node mapped to candidate feature row")
        if np.any(gt_node_label[ctx_mask] != 0):
            raise ValueError(f"{instance_id}: context node carries positive label")

    # Bidirectional mapping round-trip & candidate/node label equality.
    for c_idx in range(n_cand):
        m_idx = int(cand_to_node[c_idx])
        if m_idx >= 0:
            if int(file_mask[m_idx]) != 1:
                raise ValueError(f"{instance_id}: candidate {c_idx} maps to non-file node {m_idx}")
            if int(node_to_cand[m_idx]) != c_idx:
                raise ValueError(f"{instance_id}: cand_to_node/node_to_cand mismatch at c={c_idx}")
            if int(gt_node_label[m_idx]) != int(gt_cand_label[c_idx]):
                raise ValueError(
                    f"{instance_id}: label mismatch between cand {c_idx} and node {m_idx}"
                )
    for m_idx in range(n_nodes):
        c_idx = int(node_to_cand[m_idx])
        if c_idx >= 0 and int(cand_to_node[c_idx]) != m_idx:
            raise ValueError(f"{instance_id}: node_to_cand/cand_to_node mismatch at m={m_idx}")

    return CaseRecord(
        instance_id=instance_id,
        split=clean_split,
        cand_features=feats.astype(np.float32, copy=True),
        cand_file_ids=file_ids.astype(np.int64, copy=True),
        cand_to_node=cand_to_node.astype(np.int32, copy=True),
        cand_labels=gt_cand_label.astype(np.int8, copy=True),
        node_kinds=node_kinds.astype(np.int8, copy=True),
        node_file_mask=file_mask.astype(np.int8, copy=True),
        node_to_cand=node_to_cand.astype(np.int32, copy=True),
        node_labels=gt_node_label.astype(np.int8, copy=True),
        edge_src=edge_src.astype(np.int32, copy=True),
        edge_dst=edge_dst.astype(np.int32, copy=True),
        edge_rel=edge_rel.astype(np.int8, copy=True),
        edge_conf=edge_conf.astype(np.float32, copy=True),
    )


def _compact_case_metadata(
    instance_id: str,
    split: str,
    md: Mapping[str, Any],
    *,
    num_cands: int,
    num_nodes: int,
    num_edges: int,
    num_pos_cands: int,
    num_truncated_cands: int,
) -> dict[str, Any]:
    gt = md.get("ground_truth_post_hoc") or {}
    det = list(gt.get("gold_details") or ())
    gpaths = list(gt.get("gold_paths") or ())
    bm = md.get("bm25_baseline") or {}
    bm_ranks_map = bm.get("gold_ranks") or {}
    ret = md.get("retrieval") or {}
    canon_repo = str(md.get("canonical_repo") or "unknown")
    repo_family_id = str(md.get("repo_family_id") or canon_repo.lower())
    return {
        "instance_id": instance_id,
        "split": split,
        "canonical_repo": canon_repo,
        "repo_owner": canon_repo.lower().split("/")[0],
        "repo_family_id": repo_family_id,
        "primary_language_bucket": str(md.get("primary_language_bucket") or "Other"),
        "modified_languages": list(md.get("modified_languages") or ()),
        "frontend_frameworks": list(md.get("frontend_frameworks") or ()),
        "backend_frameworks": list(md.get("backend_frameworks") or ()),
        "databases_and_orms": list(md.get("databases_and_orms") or ()),
        "gt_is_cross_stack": bool(md.get("gt_is_cross_stack", False)),
        "gt_is_multi_file": bool(md.get("gt_is_multi_file", False)),
        "repo_role": str(md.get("repo_role") or "unknown"),
        "verification_tier": str(md.get("verification_tier") or "unknown"),
        "statement_origin": str(md.get("statement_origin") or "unknown"),
        "license": str(md.get("license") or "unknown"),
        "license_commit_verified": bool(md.get("license_commit_verified", False)),
        "regime": str(ret.get("regime") or "unknown"),
        "evidence_strength": str(ret.get("evidence_strength") or "unknown"),
        "protected_direct_count": int(ret.get("protected_direct_count", 0)),
        "gold_file_count": int(gt.get("gold_file_count", len(gpaths))),
        "c1_gold_ranks": [d.get("candidate_rank") for d in det],
        "c1_in_pool": sum(1 for d in det if d.get("in_candidate_pool")),
        "c1_in_proj": sum(1 for d in det if d.get("in_graph_projection")),
        "bm25_gold_ranks": [bm_ranks_map.get(gp) for gp in gpaths],
        "num_cands": num_cands,
        "num_nodes": num_nodes,
        "num_edges": num_edges,
        "num_pos_cands": num_pos_cands,
        "num_truncated_cands": num_truncated_cands,
    }


def _expected_cache_key(
    release_dir: Path,
    *,
    max_cases_per_split: int | None,
    verify_reverse_edges: bool,
) -> dict[str, Any]:
    sums_path = release_dir / "SHA256SUMS"
    sums_sha = sha256_file(sums_path) if sums_path.is_file() else "missing"
    return {
        "cache_version": PACKED_CACHE_VERSION,
        "source_sums_sha256": sums_sha,
        "schema_version": FEATURE_SCHEMA_VERSION,
        "schema_digest": FEATURE_SCHEMA_DIGEST,
        "ontology_schema_hash": ONTOLOGY_SCHEMA_HASH,
        "max_cases_per_split": max_cases_per_split,
        "verify_reverse_edges": verify_reverse_edges,
    }


def load_failed_cases(release_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """Load unresolved train/validation failure records from `failures.jsonl`."""
    out: dict[str, list[dict[str, Any]]] = {"train": [], "validation": []}
    fpath = release_dir / "failures.jsonl"
    if not fpath.is_file():
        return out
    for line in fpath.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        sp = validate_split_allowed(str(rec.get("split", "")))
        out[sp].append(rec)
    return out


def build_packed_cache(
    release_dir: Path,
    cache_dir: Path,
    *,
    splits: Sequence[str] = ("train", "validation"),
    max_cases_per_split: int | None = None,
    verify_checksums: bool = True,
    verify_reverse_edges: bool = True,
    force_rebuild: bool = False,
) -> Path:
    """Stream-validate all `.tar.gz` shards once into a contiguous `.npy` CSR-packed cache."""
    for sp in splits:
        validate_split_allowed(sp)
    index_path = release_dir / "manifests" / "training_dataset_index.json"
    if not index_path.is_file():
        raise FileNotFoundError(f"Missing release index: {index_path}")
    index_obj = json.loads(index_path.read_text(encoding="utf-8"))
    if index_obj.get("test_split_included"):
        raise ValueError("Release index unexpectedly reports test_split_included=True")

    expected_key = _expected_cache_key(
        release_dir,
        max_cases_per_split=max_cases_per_split,
        verify_reverse_edges=verify_reverse_edges,
    )
    manifest_path = cache_dir / "cache_manifest.json"
    if not force_rebuild and manifest_path.is_file():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        if existing.get("cache_key") == expected_key:
            return cache_dir

    checksum_info: dict[str, Any] = {"verified": False}
    if verify_checksums:
        checksum_info = verify_release_checksums(release_dir)

    # First pass checks uniqueness & builds into a temporary directory before atomic rename.
    tmp_dir = Path(tempfile.mkdtemp(prefix="ontograph_cache_", dir=str(cache_dir.parent)))
    try:
        cand_feat_list: list[np.ndarray] = []
        cand_fid_list: list[np.ndarray] = []
        cand_c2n_list: list[np.ndarray] = []
        cand_lab_list: list[np.ndarray] = []
        cand_offsets: list[int] = [0]

        node_kind_list: list[np.ndarray] = []
        node_fm_list: list[np.ndarray] = []
        node_n2c_list: list[np.ndarray] = []
        node_lab_list: list[np.ndarray] = []
        node_offsets: list[int] = [0]

        edge_src_list: list[np.ndarray] = []
        edge_dst_list: list[np.ndarray] = []
        edge_rel_list: list[np.ndarray] = []
        edge_conf_list: list[np.ndarray] = []
        edge_offsets: list[int] = [0]

        case_metas: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_by_split: dict[str, set[str]] = {"train": set(), "validation": set()}
        owners_by_split: dict[str, set[str]] = {"train": set(), "validation": set()}
        c_cur = 0
        n_cur = 0
        e_cur = 0

        for sp in splits:
            split_info = index_obj["splits"].get(sp)
            if not split_info:
                raise ValueError(f"Split {sp!r} missing from training_dataset_index.json")
            taken = 0
            for shard_entry in split_info["shards"]:
                if max_cases_per_split is not None and taken >= max_cases_per_split:
                    break
                tar_path = release_dir / str(shard_entry["shard_file"])
                if not tar_path.is_file():
                    raise FileNotFoundError(f"Missing shard archive: {tar_path}")
                for case_id, blobs in iter_safe_tar_cases(tar_path):
                    if max_cases_per_split is not None and taken >= max_cases_per_split:
                        break
                    if case_id in seen_ids:
                        raise ValueError(f"Duplicate instance_id across release: {case_id}")
                    fman = json.loads(blobs["features.manifest.json"].decode("utf-8"))
                    md = json.loads(blobs["metadata.json"].decode("utf-8"))
                    md_split = validate_split_allowed(str(md.get("split", sp)))
                    if md_split != sp:
                        raise ValueError(
                            f"{case_id}: metadata split {md_split!r} != shard split {sp!r}"
                        )
                    with np.load(io.BytesIO(blobs["features.npz"]), allow_pickle=False) as fnz:
                        f_arrays = {k: fnz[k].copy() for k in fnz.files}
                    with np.load(
                        io.BytesIO(blobs["alignment_and_labels.npz"]), allow_pickle=False
                    ) as lnz:
                        l_arrays = {k: lnz[k].copy() for k in lnz.files}

                    rec = validate_case_arrays(
                        instance_id=case_id,
                        split=sp,
                        features_npz=f_arrays,
                        labels_npz=l_arrays,
                        features_manifest=fman,
                        verify_reverse_edges=verify_reverse_edges,
                    )
                    seen_ids.add(case_id)
                    seen_by_split[sp].add(case_id)
                    cmeta = _compact_case_metadata(
                        case_id,
                        sp,
                        md,
                        num_cands=int(rec.cand_features.shape[0]),
                        num_nodes=int(rec.node_kinds.shape[0]),
                        num_edges=int(rec.edge_src.shape[0]),
                        num_pos_cands=int(rec.cand_labels.sum()),
                        num_truncated_cands=int(np.sum(rec.cand_to_node < 0)),
                    )
                    owners_by_split[sp].add(cmeta["repo_owner"])
                    case_metas.append(cmeta)

                    cand_feat_list.append(rec.cand_features)
                    cand_fid_list.append(rec.cand_file_ids)
                    cand_c2n_list.append(rec.cand_to_node)
                    cand_lab_list.append(rec.cand_labels)
                    c_cur += int(rec.cand_features.shape[0])
                    cand_offsets.append(c_cur)

                    node_kind_list.append(rec.node_kinds)
                    node_fm_list.append(rec.node_file_mask)
                    node_n2c_list.append(rec.node_to_cand)
                    node_lab_list.append(rec.node_labels)
                    n_cur += int(rec.node_kinds.shape[0])
                    node_offsets.append(n_cur)

                    edge_src_list.append(rec.edge_src)
                    edge_dst_list.append(rec.edge_dst)
                    edge_rel_list.append(rec.edge_rel)
                    edge_conf_list.append(rec.edge_conf)
                    e_cur += int(rec.edge_src.shape[0])
                    edge_offsets.append(e_cur)
                    taken += 1

        if seen_by_split["train"] & seen_by_split["validation"]:
            raise ValueError("Train/validation instance_id overlap detected!")
        if owners_by_split["train"] & owners_by_split["validation"]:
            raise ValueError("Train/validation canonical repository owner overlap detected!")

        def _save_cat(
            name: str, chunks: list[np.ndarray], empty_shape: tuple[int, ...], dtype: Any
        ) -> None:
            arr = np.concatenate(chunks, axis=0) if chunks else np.zeros(empty_shape, dtype=dtype)
            np.save(tmp_dir / name, arr, allow_pickle=False)

        _save_cat("cand_features.npy", cand_feat_list, (0, FEATURE_DIM), np.float32)
        _save_cat("cand_file_ids.npy", cand_fid_list, (0,), np.int64)
        _save_cat("cand_to_node.npy", cand_c2n_list, (0,), np.int32)
        _save_cat("cand_labels.npy", cand_lab_list, (0,), np.int8)
        np.save(
            tmp_dir / "cand_offsets.npy",
            np.asarray(cand_offsets, dtype=np.int64),
            allow_pickle=False,
        )

        _save_cat("node_kinds.npy", node_kind_list, (0,), np.int8)
        _save_cat("node_file_mask.npy", node_fm_list, (0,), np.int8)
        _save_cat("node_to_cand.npy", node_n2c_list, (0,), np.int32)
        _save_cat("node_labels.npy", node_lab_list, (0,), np.int8)
        np.save(
            tmp_dir / "node_offsets.npy",
            np.asarray(node_offsets, dtype=np.int64),
            allow_pickle=False,
        )

        _save_cat("edge_src.npy", edge_src_list, (0,), np.int32)
        _save_cat("edge_dst.npy", edge_dst_list, (0,), np.int32)
        _save_cat("edge_rel.npy", edge_rel_list, (0,), np.int8)
        _save_cat("edge_conf.npy", edge_conf_list, (0,), np.float32)
        np.save(
            tmp_dir / "edge_offsets.npy",
            np.asarray(edge_offsets, dtype=np.int64),
            allow_pickle=False,
        )

        with (tmp_dir / "cases.jsonl").open("w", encoding="utf-8") as fh:
            for cm in case_metas:
                fh.write(json.dumps(cm, sort_keys=True) + "\n")

        failed_by_split = load_failed_cases(release_dir)
        (tmp_dir / "failures_by_split.json").write_text(
            json.dumps(failed_by_split, indent=2, sort_keys=True), encoding="utf-8"
        )

        split_counts = {sp: len(seen_by_split[sp]) for sp in splits}
        manifest = {
            "cache_key": expected_key,
            "cache_digest": sha256_json(expected_key),
            "checksum_verification": checksum_info,
            "schema_version": FEATURE_SCHEMA_VERSION,
            "schema_digest": FEATURE_SCHEMA_DIGEST,
            "expected_release_schema_digest": EXPECTED_RELEASE_SCHEMA_DIGEST,
            "ontology_schema_hash": ONTOLOGY_SCHEMA_HASH,
            "num_cases": len(case_metas),
            "split_counts": split_counts,
            "total_cands": c_cur,
            "total_nodes": n_cur,
            "total_edges": e_cur,
            "total_pos_cands": sum(int(m["num_pos_cands"]) for m in case_metas),
            "zero_pos_cases": sum(1 for m in case_metas if int(m["num_pos_cands"]) == 0),
            "test_split_included": False,
        }
        (tmp_dir / "cache_manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
        )

        if cache_dir.exists():
            shutil.rmtree(cache_dir)
        tmp_dir.rename(cache_dir)
        return cache_dir
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


class PackedGraphDataset:
    """Memory-mappable contiguous CSR dataset built from verified Phase 3C shards."""

    def __init__(
        self, cache_dir: Path, *, mmap_mode: Literal["r+", "r", "w+", "c"] | None = "r"
    ) -> None:
        self.cache_dir = cache_dir
        manifest_path = cache_dir / "cache_manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Missing cache manifest: {manifest_path}")
        self.manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert_schema_compatibility(
            schema_version=self.manifest.get("schema_version"),
            schema_digest=self.manifest.get("schema_digest"),
            ontology_hash=self.manifest.get("ontology_schema_hash"),
        )
        if self.manifest.get("test_split_included"):
            raise ValueError("Refusing packed cache containing test split data")

        self.cand_features: np.ndarray = np.load(
            cache_dir / "cand_features.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.cand_file_ids: np.ndarray = np.load(
            cache_dir / "cand_file_ids.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.cand_to_node: np.ndarray = np.load(
            cache_dir / "cand_to_node.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.cand_labels: np.ndarray = np.load(
            cache_dir / "cand_labels.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.cand_offsets: np.ndarray = np.load(cache_dir / "cand_offsets.npy", allow_pickle=False)

        self.node_kinds: np.ndarray = np.load(
            cache_dir / "node_kinds.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.node_file_mask: np.ndarray = np.load(
            cache_dir / "node_file_mask.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.node_to_cand: np.ndarray = np.load(
            cache_dir / "node_to_cand.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.node_labels: np.ndarray = np.load(
            cache_dir / "node_labels.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.node_offsets: np.ndarray = np.load(cache_dir / "node_offsets.npy", allow_pickle=False)

        self.edge_src: np.ndarray = np.load(
            cache_dir / "edge_src.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.edge_dst: np.ndarray = np.load(
            cache_dir / "edge_dst.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.edge_rel: np.ndarray = np.load(
            cache_dir / "edge_rel.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.edge_conf: np.ndarray = np.load(
            cache_dir / "edge_conf.npy", mmap_mode=mmap_mode, allow_pickle=False
        )
        self.edge_offsets: np.ndarray = np.load(cache_dir / "edge_offsets.npy", allow_pickle=False)

        self.case_metas: list[dict[str, Any]] = [
            json.loads(ln)
            for ln in (cache_dir / "cases.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        fails_path = cache_dir / "failures_by_split.json"
        self.failed_by_split: dict[str, list[dict[str, Any]]] = (
            json.loads(fails_path.read_text(encoding="utf-8"))
            if fails_path.is_file()
            else {"train": [], "validation": []}
        )
        self.cand_counts: list[int] = [int(m["num_cands"]) for m in self.case_metas]
        self.node_counts: list[int] = [int(m["num_nodes"]) for m in self.case_metas]
        self.edge_counts: list[int] = [int(m["num_edges"]) for m in self.case_metas]

    @property
    def dataset_digest(self) -> str:
        return str(self.manifest["cache_digest"])

    def __len__(self) -> int:
        return len(self.case_metas)

    def split_indices(self, split: str) -> list[int]:
        """Return ordered case indices for 'train' or 'validation' (blocks 'test')."""
        clean = validate_split_allowed(split)
        return [i for i, m in enumerate(self.case_metas) if m["split"] == clean]

    def get_case(self, idx: int) -> CaseRecord:
        """Return copied NumPy views for one validated case (no tar/gzip overhead)."""
        meta = self.case_metas[idx]
        c0, c1 = int(self.cand_offsets[idx]), int(self.cand_offsets[idx + 1])
        n0, n1 = int(self.node_offsets[idx]), int(self.node_offsets[idx + 1])
        e0, e1 = int(self.edge_offsets[idx]), int(self.edge_offsets[idx + 1])
        return CaseRecord(
            instance_id=str(meta["instance_id"]),
            split=str(meta["split"]),
            cand_features=np.asarray(self.cand_features[c0:c1], dtype=np.float32),
            cand_file_ids=np.asarray(self.cand_file_ids[c0:c1], dtype=np.int64),
            cand_to_node=np.asarray(self.cand_to_node[c0:c1], dtype=np.int32),
            cand_labels=np.asarray(self.cand_labels[c0:c1], dtype=np.int8),
            node_kinds=np.asarray(self.node_kinds[n0:n1], dtype=np.int8),
            node_file_mask=np.asarray(self.node_file_mask[n0:n1], dtype=np.int8),
            node_to_cand=np.asarray(self.node_to_cand[n0:n1], dtype=np.int32),
            node_labels=np.asarray(self.node_labels[n0:n1], dtype=np.int8),
            edge_src=np.asarray(self.edge_src[e0:e1], dtype=np.int32),
            edge_dst=np.asarray(self.edge_dst[e0:e1], dtype=np.int32),
            edge_rel=np.asarray(self.edge_rel[e0:e1], dtype=np.int8),
            edge_conf=np.asarray(self.edge_conf[e0:e1], dtype=np.float32),
        )

    def flat_candidate_matrix(
        self,
        indices: Sequence[int],
        *,
        drop_zero_positive: bool = False,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[int]]:
        """Build contiguous `(X, y, groups, kept_indices)` aligned strictly to query boundaries."""
        xs: list[np.ndarray] = []
        ys: list[np.ndarray] = []
        groups: list[int] = []
        kept: list[int] = []
        for idx in indices:
            c0, c1 = int(self.cand_offsets[idx]), int(self.cand_offsets[idx + 1])
            n_c = c1 - c0
            if n_c == 0:
                continue
            y = np.asarray(self.cand_labels[c0:c1], dtype=np.int8)
            if drop_zero_positive and int(y.sum()) == 0:
                continue
            xs.append(np.asarray(self.cand_features[c0:c1], dtype=np.float32))
            ys.append(y)
            groups.append(n_c)
            kept.append(idx)
        if not xs:
            return (
                np.zeros((0, FEATURE_DIM), dtype=np.float32),
                np.zeros((0,), dtype=np.int8),
                np.zeros((0,), dtype=np.int32),
                [],
            )
        x_cat = np.concatenate(xs, axis=0)
        y_cat = np.concatenate(ys, axis=0)
        g_arr = np.asarray(groups, dtype=np.int32)
        if int(g_arr.sum()) != int(x_cat.shape[0]):
            raise AssertionError("LightGBM group array sum != total candidate rows")
        return x_cat, y_cat, g_arr, kept
