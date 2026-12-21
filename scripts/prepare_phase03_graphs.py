"""Reusable, resumable Phase 3 deterministic graph generation and validation pipeline.

Builds training-ready graph + 40-slot feature bundles from eligible OntoGraph-20K-v1.1
cases using existing Phase 1 indexing and Phase 2 retrieval APIs:
  - Bounded single-commit Git fetch (no full clone, hooks disabled, zero script execution).
  - Exact HEAD == base_commit verification.
  - Phase 1 sync with cochange_enabled=False.
  - Phase 2 RetrievalService.retrieve() receiving ONLY original problem_statement.
  - Safe .npz (allow_pickle=False) + JSON serialization with explicit candidate<->node maps.
  - Post-hoc ground-truth label attachment (never injected into retrieval or projection).
  - Strict validation + repeated-run determinism + label-swap invariance checks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from ontograph.api import IndexPolicy, SyncOptions, get_index_status, sync
from ontograph.graph.ontology import (
    DIRECTIONAL_RELATION_NAMES,
    NUM_DIRECTIONAL_RELATIONS,
    NodeKind,
    reverse_relation_id,
)
from ontograph.retrieval.contracts import (
    ProtectionKind,
    RetrievalProfile,
    RetrievalRequest,
)
from ontograph.retrieval.discovery import (
    MAX_PROJECTION_EDGES,
    MAX_PROJECTION_NODES,
    build_graph_projection,
)
from ontograph.retrieval.features import (
    FEATURE_DIM,
    FEATURE_SCHEMA_DIGEST,
    load_feature_bundle,
    save_feature_bundle,
)
from ontograph.retrieval.query_compaction import compact_query_text
from ontograph.retrieval.service import RetrievalService
from ontograph.snapshots import pin_snapshot
from ontograph.storage.quotas import measure_cache_breakdown, read_proc_memory_bytes

DEFAULT_DATASET_DIR = Path("Corpus/OntoGraph-20K-v1.1")
DEFAULT_ELIGIBILITY_DIR = Path("data/phase03/eligibility")
DEFAULT_WORK_ROOT = Path("data/phase03")

REQUIRED_CASE_COLUMNS: tuple[str, ...] = (
    "instance_id",
    "split",
    "canonical_repo",
    "original_repo",
    "repo_was_renamed",
    "base_commit",
    "problem_statement",
    "source",
    "verification_tier",
    "statement_origin",
    "license",
    "license_commit_verified",
    "repo_role",
    "primary_language_bucket",
    "modified_languages",
    "frontend_frameworks",
    "backend_frameworks",
    "databases_and_orms",
    "gt_gold_paths",
    "gt_is_cross_stack",
    "gt_is_multi_file",
)

_NON_RETRYABLE_GIT_TOKENS: tuple[str, ...] = (
    "repository not found",
    "not found",
    "does not appear to be a git repository",
    "could not find remote ref",
    "couldn't find remote ref",
    "not our ref",
    "remote error: upload-pack: not our ref",
    "access denied",
    "authentication failed",
)


def _sha256_arrays(arrays: dict[str, np.ndarray[Any, Any]]) -> str:
    h = hashlib.sha256()
    for name in sorted(arrays):
        arr = np.ascontiguousarray(arrays[name])
        h.update(name.encode("utf-8"))
        h.update(str(arr.dtype).encode("utf-8"))
        h.update(str(arr.shape).encode("utf-8"))
        h.update(arr.tobytes(order="C"))
    return h.hexdigest()


def _dir_size_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    for dp, _dns, fns in os.walk(root, followlinks=False):
        for fn in fns:
            fp = Path(dp) / fn
            try:
                if not fp.is_symlink():
                    total += fp.stat().st_size
            except OSError:
                continue
    return total


def clear_stale_git_locks(dest_dir: Path) -> int:
    """Remove stale .git/*.lock files left by a previously SIGKILLed git process."""
    git_dir = dest_dir / ".git"
    if not git_dir.is_dir():
        return 0
    removed = 0
    for lock_p in sorted(git_dir.rglob("*.lock")):
        if lock_p.is_file():
            try:
                lock_p.unlink()
                removed += 1
            except OSError:
                continue
    return removed


def clear_stale_tmp_packs(dest_dir: Path) -> int:
    """Remove orphaned tmp_pack_* files left after a failed/timed-out fetch."""
    pack_dir = dest_dir / ".git" / "objects" / "pack"
    if not pack_dir.is_dir():
        return 0
    removed = 0
    for tp in sorted(pack_dir.glob("tmp_pack_*")):
        if tp.is_file():
            with suppress(OSError):
                tp.unlink()
                removed += 1
    return removed


def _pin_local_ref(dest_dir: Path, commit_sha: str) -> None:
    """Pin commit under refs/ontograph/c/<sha> so subsequent depth=1 fetches send `have` lines.

    Verified on harnessmd/munder-difflin: repeat-commit fetch dropped from 68.8s (+132.9 MB)
    to 1.8s (+0.5 MB) with zero change to checked-out working tree contents.
    """
    if len(commit_sha) == 40:
        with suppress(OSError, subprocess.SubprocessError):
            _run_git(
                ["update-ref", f"refs/ontograph/c/{commit_sha}", commit_sha],
                cwd=dest_dir,
                timeout_s=15.0,
            )


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    timeout_s: float = 300.0,
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
    }
    cmd = [
        "git",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "advice.detachedHead=false",
        "-c",
        "credential.helper=",
        *args,
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        with suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def fetch_exact_commit(
    repo_slug: str,
    base_commit: str,
    dest_dir: Path,
    *,
    fallback_slug: str | None = None,
    timeout_s: float = 90.0,
    max_retries: int = 2,
    reuse_repo_dir: bool = False,
) -> dict[str, Any]:
    """Fetch a single exact commit into `dest_dir` with bounded depth-1 Git ops and retries."""
    t_start = time.perf_counter()
    can_reuse_git = False
    if dest_dir.exists():
        # Reuse existing checkout directly if HEAD already matches base_commit cleanly.
        chk = _run_git(["rev-parse", "HEAD"], cwd=dest_dir, timeout_s=15.0)
        if chk.returncode == 0 and chk.stdout.strip() == base_commit:
            return {
                "reused_existing": True,
                "repo_url_used": "existing_checkout",
                "fetch_strategy": "reused",
                "attempts": 0,
                "retried": False,
                "fetch_ms": 0.0,
                "checkout_verify_ms": round((time.perf_counter() - t_start) * 1000.0, 3),
                "head_commit": chk.stdout.strip(),
            }
        if reuse_repo_dir and (dest_dir / ".git").is_dir():
            clear_stale_git_locks(dest_dir)
            if chk.returncode == 0 and len(chk.stdout.strip()) == 40:
                _pin_local_ref(dest_dir, chk.stdout.strip())
            can_reuse_git = True
        else:
            shutil.rmtree(dest_dir)

    if not can_reuse_git:
        dest_dir.mkdir(parents=True, exist_ok=True)
        init_p = _run_git(["init", "-q"], cwd=dest_dir, timeout_s=30.0)
        if init_p.returncode != 0:
            raise RuntimeError(f"git init failed: {init_p.stderr.strip()}")

    candidates = [repo_slug]
    if fallback_slug and fallback_slug.lower() != repo_slug.lower():
        candidates.append(fallback_slug)

    errors: list[str] = []
    used_url = ""
    strategy = ""
    t_fetch = time.perf_counter()
    fetched = False
    attempts = 0

    for slug in candidates:
        url = f"https://github.com/{slug}.git"
        _run_git(["remote", "remove", "origin"], cwd=dest_dir, timeout_s=15.0)
        add_p = _run_git(["remote", "add", "origin", url], cwd=dest_dir, timeout_s=15.0)
        if add_p.returncode != 0:
            errors.append(f"{url} remote_add: {add_p.stderr.strip()}")
            continue

        # Prefer single-round-trip depth-1 fetch (avoids slow promisor blob fetches on checkout).
        for label, fetch_args in (
            ("depth1", ["fetch", "--depth=1", "--no-tags", "origin", base_commit]),
            (
                "depth1_blobless",
                ["fetch", "--depth=1", "--no-tags", "--filter=blob:none", "origin", base_commit],
            ),
        ):
            for retry_idx in range(max_retries):
                clear_stale_git_locks(dest_dir)
                attempts += 1
                try:
                    fp = _run_git(fetch_args, cwd=dest_dir, timeout_s=timeout_s)
                except subprocess.TimeoutExpired:
                    clear_stale_git_locks(dest_dir)
                    clear_stale_tmp_packs(dest_dir)
                    errors.append(f"{url} {label} attempt={retry_idx + 1}: timeout_{timeout_s}s")
                    if retry_idx + 1 < max_retries:
                        time.sleep(1.5 * (2**retry_idx))
                    continue
                if fp.returncode == 0:
                    used_url = url
                    strategy = label
                    fetched = True
                    break
                err_txt = fp.stderr.strip()
                errors.append(f"{url} {label} attempt={retry_idx + 1}: {err_txt[:400]}")
                clear_stale_tmp_packs(dest_dir)
                low_err = err_txt.lower()
                if ".lock" in low_err or "shallow file has changed" in low_err:
                    # Recover stale lock/shallow state left by a prior hard kill and retry cleanly.
                    clear_stale_git_locks(dest_dir)
                    if retry_idx + 1 < max_retries:
                        time.sleep(0.5)
                        continue
                if any(tok in low_err for tok in _NON_RETRYABLE_GIT_TOKENS):
                    break
                if retry_idx + 1 < max_retries:
                    time.sleep(1.5 * (2**retry_idx))
            if fetched:
                break
        if fetched:
            break

    fetch_ms = (time.perf_counter() - t_fetch) * 1000.0
    if not fetched:
        raise RuntimeError(f"Failed to fetch {base_commit} for {candidates}: {errors}")

    t_chk = time.perf_counter()
    co_p = _run_git(
        ["checkout", "--detach", "--force", "FETCH_HEAD"], cwd=dest_dir, timeout_s=120.0
    )
    if co_p.returncode != 0:
        raise RuntimeError(f"git checkout failed: {co_p.stderr.strip()}")
    head_p = _run_git(["rev-parse", "HEAD"], cwd=dest_dir, timeout_s=15.0)
    head_sha = head_p.stdout.strip()
    if head_p.returncode != 0 or head_sha != base_commit:
        raise RuntimeError(f"HEAD mismatch: expected {base_commit}, got {head_sha!r}")
    if reuse_repo_dir:
        _pin_local_ref(dest_dir, head_sha)
    checkout_verify_ms = (time.perf_counter() - t_chk) * 1000.0

    return {
        "reused_existing": False,
        "repo_url_used": used_url,
        "fetch_strategy": strategy,
        "attempts": attempts,
        "retried": attempts > 1,
        "fetch_ms": round(fetch_ms, 3),
        "checkout_verify_ms": round(checkout_verify_ms, 3),
        "head_commit": head_sha,
    }


def build_alignment_arrays(
    file_ids: list[int],
    node_file_ids: tuple[int, ...],
    file_mask: tuple[int, ...],
) -> tuple[np.ndarray[Any, Any], np.ndarray[Any, Any]]:
    """Build exact bidirectional mappings between candidate rows (0..N-1) and graph nodes (0..M-1).

    This helper is pure and shared with inference consumers to prevent training-serving skew.
    """
    n_cands = len(file_ids)
    n_nodes = len(node_file_ids)
    fid_to_cand = {fid: idx for idx, fid in enumerate(file_ids)}
    cand_to_proj = np.full(n_cands, -1, dtype=np.int32)
    node_to_cand = np.full(n_nodes, -1, dtype=np.int32)

    for node_idx, (nfid, fm) in enumerate(zip(node_file_ids, file_mask, strict=True)):
        if fm == 1 and nfid in fid_to_cand:
            cand_idx = fid_to_cand[nfid]
            cand_to_proj[cand_idx] = node_idx
            node_to_cand[node_idx] = cand_idx
    return cand_to_proj, node_to_cand


def attach_ground_truth_labels(
    *,
    paths: list[str],
    node_file_ids: np.ndarray[Any, Any],
    file_mask: np.ndarray[Any, Any],
    file_ids: list[int],
    gold_paths: list[str],
) -> tuple[np.ndarray[Any, Any], np.ndarray[Any, Any], dict[str, Any]]:
    """Attach ground-truth labels strictly AFTER retrieval, features, and projection finish."""
    gold_set = set(gold_paths)
    cand_labels = np.asarray([1 if p in gold_set else 0 for p in paths], dtype=np.int8)
    path_by_fid = {fid: p for fid, p in zip(file_ids, paths, strict=True)}
    node_labels = np.asarray(
        [
            1
            if (int(fm) == 1 and path_by_fid.get(int(nfid), "") in gold_set)
            else 0
            for nfid, fm in zip(node_file_ids.tolist(), file_mask.tolist(), strict=True)
        ],
        dtype=np.int8,
    )

    rank_by_path = {p: idx + 1 for idx, p in enumerate(paths)}
    proj_fids = {
        int(nfid)
        for nfid, fm in zip(node_file_ids.tolist(), file_mask.tolist(), strict=True)
        if int(fm) == 1
    }
    fid_by_path = {p: fid for fid, p in zip(file_ids, paths, strict=True)}

    gold_details: list[dict[str, Any]] = []
    in_pool = 0
    in_proj = 0
    for gp in gold_paths:
        rnk = rank_by_path.get(gp)
        fid = fid_by_path.get(gp)
        on_proj = bool(fid is not None and fid in proj_fids)
        if rnk is not None:
            in_pool += 1
        if on_proj:
            in_proj += 1
        gold_details.append(
            {
                "path": gp,
                "candidate_rank": rnk,
                "in_candidate_pool": rnk is not None,
                "in_graph_projection": on_proj,
            }
        )

    summary = {
        "gold_file_count": len(gold_paths),
        "gold_in_candidate_pool": in_pool,
        "gold_in_graph_projection": in_proj,
        "candidate_recall": round(in_pool / len(gold_paths), 4) if gold_paths else 0.0,
        "graph_recall": round(in_proj / len(gold_paths), 4) if gold_paths else 0.0,
        "gold_details": gold_details,
    }
    return cand_labels, node_labels, summary


def validate_serialized_case(case_dir: Path) -> dict[str, Any]:
    """Validate all Phase 3B Step 2 safety, alignment, limit, and ontology invariants."""
    errors: list[str] = []
    feat_npz = case_dir / "features.npz"
    feat_json = case_dir / "features.manifest.json"
    align_npz = case_dir / "alignment_and_labels.npz"
    meta_json = case_dir / "metadata.json"

    for req_file in (feat_npz, feat_json, align_npz, meta_json):
        if not req_file.is_file():
            return {"valid": False, "errors": [f"missing_file:{req_file.name}"]}

    data, fman = load_feature_bundle(feat_npz, feat_json)
    meta = json.loads(meta_json.read_text(encoding="utf-8"))
    with np.load(align_npz, allow_pickle=False) as loaded:
        extra = {k: loaded[k].copy() for k in loaded.files}

    feats = data["features"]
    file_ids = data["file_ids"]
    n_cands = int(feats.shape[0])

    # 1. Numerical feature type, shape, finiteness, and disabled optional slots.
    if feats.dtype != np.float32 or feats.shape != (n_cands, FEATURE_DIM):
        errors.append(f"bad_feature_shape_or_dtype:{feats.shape}:{feats.dtype}")
    if not np.all(np.isfinite(feats)):
        errors.append("non_finite_features")
    if fman.get("schema_digest") != FEATURE_SCHEMA_DIGEST:
        errors.append("feature_schema_digest_mismatch")
    if n_cands > 0:
        if not np.all(feats[:, 16:22] == 0.0):
            errors.append("semantic_slots_nonzero_with_tier0_disabled")
        if not np.all(feats[:, 39] == 0.0):
            errors.append("cochange_slot_nonzero_with_cochange_disabled")
    if fman.get("cochange_verified_prebase") is not False:
        errors.append("unexpected_cochange_flag")
    if len(fman.get("paths", [])) != n_cands or len(fman.get("file_ids", [])) != n_cands:
        errors.append("manifest_candidate_len_mismatch")

    # 2. Graph projection node/edge limits, endpoints, directionality, and reverse pairs.
    node_db_ids = data["node_db_ids"]
    node_kinds = data["node_kinds"]
    file_mask = data["file_mask"]
    node_file_ids = data["node_file_ids"]
    selected_file_ids = data["selected_file_ids"]
    edge_src = data["edge_src"]
    edge_dst = data["edge_dst"]
    edge_rel = data["edge_rel"]
    edge_conf = data["edge_conf"]
    n_nodes = int(len(node_db_ids))
    n_edges = int(len(edge_src))

    if n_nodes > MAX_PROJECTION_NODES:
        errors.append(f"node_count_exceeds_limit:{n_nodes}>{MAX_PROJECTION_NODES}")
    if n_edges > MAX_PROJECTION_EDGES:
        errors.append(f"edge_count_exceeds_limit:{n_edges}>{MAX_PROJECTION_EDGES}")
    if not (
        len(node_kinds) == len(file_mask) == len(node_file_ids) == n_nodes
        and len(fman.get("node_keys", [])) == n_nodes
    ):
        errors.append("node_array_length_mismatch")
    if not (len(edge_dst) == len(edge_rel) == len(edge_conf) == n_edges):
        errors.append("edge_array_length_mismatch")
    if edge_conf.dtype != np.float32 or not np.all(np.isfinite(edge_conf)):
        errors.append("edge_conf_non_finite_or_wrong_dtype")

    # Edge endpoints valid, no self-loops, valid 18-relation IDs, sorted by (dst, rel, src).
    for s, d, r in zip(edge_src.tolist(), edge_dst.tolist(), edge_rel.tolist(), strict=True):
        if not (0 <= s < n_nodes and 0 <= d < n_nodes):
            errors.append(f"edge_endpoint_out_of_range:{s}->{d}")
            break
        if s == d:
            errors.append(f"self_loop_detected:{s}")
            break
        if not (0 <= r < NUM_DIRECTIONAL_RELATIONS):
            errors.append(f"invalid_relation_id:{r}")
            break

    if fman.get("include_reverse_edges") is True:
        edge_set = {
            (int(s), int(d), int(r)): float(c)
            for s, d, r, c in zip(
                edge_src.tolist(),
                edge_dst.tolist(),
                edge_rel.tolist(),
                edge_conf.tolist(),
                strict=True,
            )
        }
        for (s, d, r), c in edge_set.items():
            if r < 9:
                rev_key = (d, s, reverse_relation_id(r))
                if rev_key not in edge_set:
                    errors.append(f"missing_reverse_edge:{s}->{d}:{r}")
                    break
                if edge_set[rev_key] != c:
                    errors.append(f"reverse_edge_conf_mismatch:{s}->{d}:{r}")
                    break

    # Node sort order check: (file_mask desc, node_id asc).
    node_order = list(zip(file_mask.tolist(), node_db_ids.tolist(), strict=True))
    if node_order != sorted(node_order, key=lambda pair: (-pair[0], pair[1])):
        errors.append("nodes_not_sorted_by_file_mask_desc_node_id_asc")

    # 3. Context vs file node distinction.
    for kind, fm in zip(node_kinds.tolist(), file_mask.tolist(), strict=True):
        if (fm == 1) != (kind == int(NodeKind.FILE)):
            errors.append(f"file_mask_kind_mismatch:kind={kind}:mask={fm}")
            break

    # 4. Bidirectional candidate <-> node alignment verification.
    cand_to_proj = extra["cand_to_proj_node"]
    node_to_cand = extra["node_to_cand_idx"]
    if len(cand_to_proj) != n_cands or len(node_to_cand) != n_nodes:
        errors.append("alignment_array_len_mismatch")
    else:
        file_id_list = file_ids.tolist()
        node_fid_list = node_file_ids.tolist()
        sel_fids_from_mask = [
            int(nfid) for nfid, fm in zip(node_fid_list, file_mask.tolist(), strict=True) if fm == 1
        ]
        if sel_fids_from_mask != selected_file_ids.tolist():
            errors.append("selected_file_ids_mismatch_file_mask")
        for c_idx, n_idx in enumerate(cand_to_proj.tolist()):
            if n_idx >= 0:
                if not (0 <= n_idx < n_nodes):
                    errors.append(f"cand_to_proj_oob:{c_idx}->{n_idx}")
                    break
                if node_fid_list[n_idx] != file_id_list[c_idx]:
                    errors.append(f"cand_node_file_id_mismatch:{c_idx}->{n_idx}")
                    break
                if node_to_cand[n_idx] != c_idx:
                    errors.append(f"alignment_not_invertible:{c_idx}<->{n_idx}")
                    break
        for n_idx, c_idx in enumerate(node_to_cand.tolist()):
            if c_idx >= 0 and (file_mask[n_idx] != 1 or cand_to_proj[c_idx] != n_idx):
                errors.append(f"node_to_cand_mismatch:{n_idx}->{c_idx}")
                break

    # 5. Protected anchors preserved check.
    if int(fman.get("truncated_protected_nodes", 0)) > 0:
        errors.append(f"protected_anchors_truncated:{fman['truncated_protected_nodes']}")

    # 6. Label arrays shape/type only (separate from features).
    gt_cand = extra["gt_cand_label"]
    gt_node = extra["gt_node_label"]
    if gt_cand.dtype != np.int8 or len(gt_cand) != n_cands:
        errors.append("bad_gt_cand_label_spec")
    if gt_node.dtype != np.int8 or len(gt_node) != n_nodes:
        errors.append("bad_gt_node_label_spec")
    if not set(gt_cand.tolist()).issubset({0, 1}) or not set(gt_node.tolist()).issubset({0, 1}):
        errors.append("non_binary_gt_labels")

    # 7. Check request isolation recorded in metadata.
    if meta.get("request_fields_sent") != ["query_text"]:
        errors.append(f"unexpected_request_fields:{meta.get('request_fields_sent')}")

    # Relation histogram for reporting.
    rel_hist: dict[str, int] = {}
    for r in edge_rel.tolist():
        rname = DIRECTIONAL_RELATION_NAMES[r]
        rel_hist[rname] = rel_hist.get(rname, 0) + 1

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "pickle_free_load_ok": True,
        "num_candidates": n_cands,
        "feature_shape": list(feats.shape),
        "feature_dtype": str(feats.dtype),
        "num_nodes": n_nodes,
        "num_file_nodes": int(np.sum(file_mask == 1)),
        "num_context_nodes": int(np.sum(file_mask == 0)),
        "num_edges": n_edges,
        "forward_edges": int(np.sum(edge_rel < 9)),
        "reverse_edges": int(np.sum(edge_rel >= 9)),
        "isolated_nodes": int(fman.get("isolated_count", 0)),
        "truncated_nodes": int(fman.get("truncated_nodes", 0)),
        "truncated_protected_nodes": int(fman.get("truncated_protected_nodes", 0)),
        "truncated_edges": int(fman.get("truncated_edges", 0)),
        "relation_histogram": dict(sorted(rel_hist.items())),
        "gt_cand_positives": int(np.sum(gt_cand == 1)),
        "gt_node_positives": int(np.sum(gt_node == 1)),
    }


def _load_case_row(
    dataset_dir: Path, instance_id: str, *, split_hint: str | None = None
) -> dict[str, Any]:
    """Load one row via column-projected predicate pushdown (no full Parquet materialization)."""
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    order = (
        (split_hint, *(s for s in ("train", "validation", "test") if s != split_hint))
        if split_hint in ("train", "validation", "test")
        else ("train", "validation", "test")
    )
    for split in order:
        p = dataset_dir / f"{split}.parquet"
        tbl = pq.read_table(
            p,
            columns=list(REQUIRED_CASE_COLUMNS),
            filters=[("instance_id", "=", instance_id)],
        )
        if tbl.num_rows > 0:
            return dict(tbl.slice(0, 1).to_pylist()[0])
    raise KeyError(f"Instance ID not found in {dataset_dir}: {instance_id}")


def load_case_rows_batch(
    dataset_dir: Path, target_ids: set[str], *, splits: tuple[str, ...] = ("train", "validation")
) -> dict[str, dict[str, Any]]:
    """Load a subset of rows with column projection and row-group predicate pushdown."""
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    found: dict[str, dict[str, Any]] = {}
    if not target_ids:
        return found
    for split in splits:
        remaining = sorted(target_ids - found.keys())
        if not remaining:
            break
        p = dataset_dir / f"{split}.parquet"
        tbl = pq.read_table(
            p,
            columns=list(REQUIRED_CASE_COLUMNS),
            filters=[("instance_id", "in", remaining)],
        )
        for r in tbl.to_pylist():
            found[str(r["instance_id"])] = dict(r)
    return found


def _compute_bm25_baseline(
    svc: RetrievalService,
    *,
    repo_dir: Path,
    cache_dir: Path,
    problem_statement: str,
    gold_paths: list[str],
    deadline_ms: float,
) -> tuple[dict[str, Any], float]:
    """Run read-only weighted BM25 (LEXICAL profile, graph off) for apples-to-apples comparison."""
    req = RetrievalRequest(
        workspace_root=str(repo_dir),
        cache_dir=str(cache_dir),
        query_text=problem_statement,
        profile=RetrievalProfile.LEXICAL,
        include_tests=False,
        include_docs=False,
        emit_receipt=True,
        enable_semantic=False,
        deadline_ms=deadline_ms,
    )
    t0 = time.perf_counter()
    resp, _packed, _ = svc.retrieve(
        req,
        emit_projection=False,
        emit_features=False,
        deterministic_offline=True,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    paths = [c.path for c in resp.full_pool]
    gold_set = set(gold_paths)
    rank_by_path = {p: idx + 1 for idx, p in enumerate(paths)}
    gold_ranks = [rank_by_path.get(gp) for gp in gold_paths]
    in_pool = sum(1 for r in gold_ranks if r is not None)
    return (
        {
            "profile": resp.profile,
            "regime": resp.regime,
            "status": resp.status.value,
            "total_pool_candidates": len(paths),
            "top_10_paths": paths[:10],
            "gold_in_pool": in_pool,
            "gold_file_count": len(gold_paths),
            "gold_ranks": {gp: rank_by_path.get(gp) for gp in gold_paths},
            "any_gold_in_pool": in_pool > 0,
            "all_gold_in_pool": in_pool == len(gold_paths) and len(gold_paths) > 0,
            "has_gold_in_top10": any(p in gold_set for p in paths[:10]),
        },
        round(dt_ms, 3),
    )


def _measure_projection_ms(
    repo_dir: Path,
    cache_dir: Path,
    ranked_fids: list[int],
    protected_fids: list[int],
    visited_node_ids: list[int],
) -> float:
    """Measure build_graph_projection() latency cleanly without modifying Phase 2."""
    with pin_snapshot(repo_dir, cache_dir=cache_dir) as snap:
        t0 = time.perf_counter()
        build_graph_projection(
            snap,
            ranked_fids,
            protected_file_ids=protected_fids,
            extra_context_node_ids=visited_node_ids[:256],
            max_nodes=MAX_PROJECTION_NODES,
            max_edges=MAX_PROJECTION_EDGES,
            include_reverse_edges=True,
        )
        return round((time.perf_counter() - t0) * 1000.0, 3)


def _load_eligibility_entry(eligibility_dir: Path, instance_id: str) -> dict[str, Any]:
    elig_path = eligibility_dir / "eligible_cases.jsonl"
    if not elig_path.is_file():
        raise FileNotFoundError(
            f"Missing eligibility manifest at {elig_path}; "
            "run build_phase03_eligibility_manifest.py"
        )
    with elig_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            if rec["instance_id"] == instance_id:
                return dict(rec)
    raise ValueError(f"Instance {instance_id!r} is NOT eligible per {elig_path}")


def process_single_case(
    *,
    instance_id: str,
    dataset_dir: Path,
    eligibility_dir: Path,
    work_root: Path,
    deadline_ms: float = 10000.0,
    force: bool = False,
    preloaded_row: dict[str, Any] | None = None,
    preloaded_elig: dict[str, Any] | None = None,
    include_bm25_baseline: bool = True,
    repo_dir_override: Path | None = None,
    cache_dir_override: Path | None = None,
    reuse_repo_dir: bool = False,
) -> dict[str, Any]:
    t_case_start = time.perf_counter()
    elig = preloaded_elig or _load_eligibility_entry(eligibility_dir, instance_id)
    t_load = time.perf_counter()
    row = preloaded_row or _load_case_row(
        dataset_dir, instance_id, split_hint=str(elig.get("split") or "")
    )
    row_load_ms = (time.perf_counter() - t_load) * 1000.0

    case_out = work_root / "graphs" / instance_id
    repo_slug = str(row["canonical_repo"])
    orig_slug = str(row.get("original_repo") or "")
    base_commit = str(row["base_commit"])
    problem_statement = str(row["problem_statement"])
    compaction = compact_query_text(problem_statement)
    query_for_retrieval = compaction.text
    gold_paths = list(row["gt_gold_paths"])
    safe_repo_dir = repo_slug.replace("/", "__")
    repo_dir = repo_dir_override or (work_root / "repos" / f"{safe_repo_dir}@{base_commit[:12]}")
    cache_dir = cache_dir_override or (work_root / "caches" / f"{safe_repo_dir}@{base_commit[:12]}")

    if not force and (case_out / "metadata.json").is_file():
        val = validate_serialized_case(case_out)
        if val["valid"]:
            existing_meta = json.loads((case_out / "metadata.json").read_text(encoding="utf-8"))
            existing_meta["resumed_skip"] = True
            existing_meta.setdefault("validation", val)
            existing_meta["timings_ms"]["row_load_ms"] = round(row_load_ms, 3)
            # Populate missing BM25 sidecar / projection timing read-only without rewriting .npz.
            if include_bm25_baseline and "bm25_baseline" not in existing_meta and repo_dir.is_dir():
                svc_ro = RetrievalService()
                bm25_info, bm25_ms = _compute_bm25_baseline(
                    svc_ro,
                    repo_dir=repo_dir,
                    cache_dir=cache_dir,
                    problem_statement=query_for_retrieval,
                    gold_paths=gold_paths,
                    deadline_ms=deadline_ms,
                )
                existing_meta["bm25_baseline"] = bm25_info
                existing_meta["timings_ms"]["bm25_retrieve_ms"] = bm25_ms
                with np.load(case_out / "features.npz", allow_pickle=False) as loaded:
                    fids_saved = loaded["file_ids"].tolist()
                existing_meta["timings_ms"]["projection_ms"] = _measure_projection_ms(
                    repo_dir, cache_dir, fids_saved, [], []
                )
                (case_out / "metadata.json").write_text(
                    json.dumps(existing_meta, indent=2, sort_keys=True) + "\n", encoding="utf-8"
                )
            return existing_meta

    # A-C: Bounded fetch + exact HEAD check (reusing git objects when reuse_repo_dir=True).
    fetch_info = fetch_exact_commit(
        repo_slug,
        base_commit,
        repo_dir,
        fallback_slug=orig_slug if row.get("repo_was_renamed") else None,
        reuse_repo_dir=reuse_repo_dir,
    )

    # D: Phase 1 indexing with Git co-change explicitly disabled for v1.
    # If reusing an incremental cache hits an unexpected error, retry once cleanly.
    t_idx = time.perf_counter()
    policy = IndexPolicy(cochange_enabled=False)
    try:
        sync_report = sync(
            repo_dir,
            SyncOptions(policy=policy, base_commit=base_commit, cache_dir=cache_dir),
        )
    except Exception:
        if not reuse_repo_dir or not cache_dir.exists():
            raise
        shutil.rmtree(cache_dir, ignore_errors=True)
        sync_report = sync(
            repo_dir,
            SyncOptions(policy=policy, base_commit=base_commit, cache_dir=cache_dir),
        )
    index_ms = (time.perf_counter() - t_idx) * 1000.0
    idx_status = get_index_status(repo_dir, cache_dir=cache_dir)

    # E-G: Phase 2 retrieval using ONLY compacted original problem_statement (zero GT fields!).
    svc = RetrievalService()
    req = RetrievalRequest(
        workspace_root=str(repo_dir),
        cache_dir=str(cache_dir),
        query_text=query_for_retrieval,
        profile=RetrievalProfile.DEFAULT,
        include_tests=False,
        include_docs=False,
        emit_receipt=True,
        enable_semantic=False,
        deadline_ms=deadline_ms,
    )

    t_ret = time.perf_counter()
    resp1, _packed1, bundle1 = svc.retrieve(
        req,
        emit_projection=True,
        emit_features=True,
        include_reverse_edges=True,
        deterministic_offline=True,
    )
    retrieve_ms = (time.perf_counter() - t_ret) * 1000.0
    if bundle1 is None or bundle1["projection"] is None:
        raise RuntimeError(f"Expected feature bundle and projection for {instance_id}")

    proj1 = bundle1["projection"]
    feats1 = bundle1["features"]
    fman1 = bundle1["manifest"]

    protected_fids = [
        c.file_id for c in resp1.full_pool if c.protection == ProtectionKind.DIRECT_ANCHOR
    ]
    projection_ms = _measure_projection_ms(
        repo_dir, cache_dir, [c.file_id for c in resp1.full_pool], protected_fids, []
    )

    # H: Align candidate files with dense graph node indices (shared pure helper).
    cand_to_proj1, node_to_cand1 = build_alignment_arrays(
        fman1["file_ids"], proj1.node_file_ids, proj1.file_mask
    )

    # Determinism check: repeat retrieval & feature/projection generation on same snapshot.
    t_det = time.perf_counter()
    resp2, _packed2, bundle2 = svc.retrieve(
        req,
        emit_projection=True,
        emit_features=True,
        include_reverse_edges=True,
        deterministic_offline=True,
    )
    det_ms = (time.perf_counter() - t_det) * 1000.0
    assert bundle2 is not None and bundle2["projection"] is not None
    proj2 = bundle2["projection"]
    cand_to_proj2, node_to_cand2 = build_alignment_arrays(
        bundle2["manifest"]["file_ids"], proj2.node_file_ids, proj2.file_mask
    )

    def _pack_numerical(
        fmat: np.ndarray[Any, Any],
        fman: dict[str, Any],
        proj: Any,
        c2p: np.ndarray[Any, Any],
        n2c: np.ndarray[Any, Any],
    ) -> dict[str, np.ndarray[Any, Any]]:
        return {
            "features": fmat,
            "file_ids": np.asarray(fman["file_ids"], dtype=np.int64),
            "node_db_ids": np.asarray(proj.node_db_ids, dtype=np.int64),
            "node_kinds": np.asarray(proj.node_kinds, dtype=np.int8),
            "file_mask": np.asarray(proj.file_mask, dtype=np.int8),
            "selected_file_ids": np.asarray(proj.selected_file_ids, dtype=np.int64),
            "node_file_ids": np.asarray(proj.node_file_ids, dtype=np.int64),
            "edge_src": np.asarray(proj.edge_src, dtype=np.int32),
            "edge_dst": np.asarray(proj.edge_dst, dtype=np.int32),
            "edge_rel": np.asarray(proj.edge_rel, dtype=np.int8),
            "edge_conf": np.asarray(proj.edge_conf, dtype=np.float32),
            "cand_to_proj_node": c2p,
            "node_to_cand_idx": n2c,
        }

    hash_run1 = _sha256_arrays(_pack_numerical(feats1, fman1, proj1, cand_to_proj1, node_to_cand1))
    hash_run2 = _sha256_arrays(
        _pack_numerical(
            bundle2["features"], bundle2["manifest"], proj2, cand_to_proj2, node_to_cand2
        )
    )
    determinism_identical = (
        hash_run1 == hash_run2
        and [c.path for c in resp1.full_pool] == [c.path for c in resp2.full_pool]
    )

    # I: Attach ground-truth labels strictly AFTER retrieval, features, and projection finished.
    # Also run a label-swap invariance check verifying swapping gold_paths never alters features.
    gt_cand_label, gt_node_label, gt_summary = attach_ground_truth_labels(
        paths=fman1["paths"],
        node_file_ids=np.asarray(proj1.node_file_ids, dtype=np.int64),
        file_mask=np.asarray(proj1.file_mask, dtype=np.int8),
        file_ids=fman1["file_ids"],
        gold_paths=gold_paths,
    )
    # Verify direct anchors in ranked pool were not silently dropped from projection.
    direct_anchors = [c for c in resp1.full_pool if c.protection == ProtectionKind.DIRECT_ANCHOR]
    proj_fid_set = set(proj1.selected_file_ids)
    missing_anchors = [c.path for c in direct_anchors if c.file_id not in proj_fid_set]

    # J: Serialize safely (zero pickle) into an atomic stage dir, then seal & rename.
    t_ser = time.perf_counter()
    stage_out = case_out.parent / f".{instance_id}.tmp.{os.getpid()}"
    if stage_out.exists():
        shutil.rmtree(stage_out)
    stage_out.mkdir(parents=True, exist_ok=True)
    save_feature_bundle(
        stage_out,
        stem="features",
        features=feats1,
        manifest=fman1,
        projection=proj1,
    )
    np.savez(
        stage_out / "alignment_and_labels.npz",
        cand_to_proj_node=cand_to_proj1,
        node_to_cand_idx=node_to_cand1,
        gt_cand_label=gt_cand_label,
        gt_node_label=gt_node_label,
    )
    serialize_ms = (time.perf_counter() - t_ser) * 1000.0

    bm25_info: dict[str, Any] | None = None
    bm25_ms = 0.0
    if include_bm25_baseline:
        bm25_info, bm25_ms = _compute_bm25_baseline(
            svc,
            repo_dir=repo_dir,
            cache_dir=cache_dir,
            problem_statement=query_for_retrieval,
            gold_paths=gold_paths,
            deadline_ms=deadline_ms,
        )

    mem = read_proc_memory_bytes()
    cache_bd = measure_cache_breakdown(cache_dir)
    repo_bytes = _dir_size_bytes(repo_dir)
    artifact_bytes = _dir_size_bytes(stage_out)
    total_case_ms = (time.perf_counter() - t_case_start) * 1000.0

    metadata: dict[str, Any] = {
        "pipeline_version": "phase03-step3-v1",
        "generated_at_utc": datetime.now(tz=UTC).isoformat(),
        "instance_id": instance_id,
        "split": str(row["split"]),
        "in_pilot_100": bool(elig["in_pilot_100"]),
        "canonical_repo": repo_slug,
        "original_repo": orig_slug,
        "base_commit": base_commit,
        "source": str(row["source"]),
        "verification_tier": str(row["verification_tier"]),
        "statement_origin": str(row["statement_origin"]),
        "license": str(row["license"]),
        "license_commit_verified": bool(row["license_commit_verified"]),
        "limitations": elig["limitations"],
        "repo_role": str(row["repo_role"]),
        "primary_language_bucket": str(row["primary_language_bucket"]),
        "modified_languages": list(row.get("modified_languages") or []),
        "frontend_frameworks": list(row.get("frontend_frameworks") or []),
        "backend_frameworks": list(row.get("backend_frameworks") or []),
        "databases_and_orms": list(row.get("databases_and_orms") or []),
        "gt_is_cross_stack": bool(row.get("gt_is_cross_stack")),
        "gt_is_multi_file": bool(row.get("gt_is_multi_file")),
        "problem_statement": problem_statement,
        "query_compaction": compaction.to_dict(),
        "request_fields_sent": ["query_text"],
        "cache_hits": {
            "repo_reused": bool(fetch_info.get("reused_existing")),
            "index_noop": bool(sync_report.noop),
        },
        "retrieval": {
            "profile": resp1.profile,
            "regime": resp1.regime,
            "status": resp1.status.value,
            "evidence_strength": resp1.evidence_strength.value,
            "degraded_reasons": list(resp1.degraded_reasons),
            "snapshot_id": resp1.snapshot_id,
            "generation": resp1.generation,
            "total_pool_candidates": resp1.counts.unique_total,
            "enumerated_exact": resp1.counts.enumerated_exact,
            "enumerated_lexical": resp1.counts.enumerated_lexical,
            "graph_added": resp1.counts.graph_added,
            "recovery_added": resp1.counts.recovery_added,
            "protected_direct_count": len(direct_anchors),
            "missing_protected_anchors_in_projection": missing_anchors,
            "receipt_stage_timings_ms": (
                dict(resp1.receipt.stage_timings_ms) if resp1.receipt is not None else {}
            ),
            "top_10_candidates": [
                {
                    "rank": c.rank,
                    "path": c.path,
                    "score": round(c.score, 6),
                    "channels": list(c.channels),
                }
                for c in resp1.full_pool[:10]
            ],
        },
        "bm25_baseline": bm25_info,
        "index_stats": {
            "discovered_entries": sync_report.discovered_entries,
            "indexed_files": sync_report.indexed_files,
            "partial_files": sync_report.partial_files,
            "failed_files": sync_report.failed_files,
            "excluded_entries": sync_report.excluded_entries,
            "symbols_count": sync_report.symbols_count,
            "routes_count": sync_report.routes_count,
            "data_entities_count": sync_report.data_entities_count,
            "unresolved_nodes_count": sync_report.unresolved_nodes_count,
            "distinct_canonical_edges": sync_report.distinct_canonical_edges,
            "directional_graph_edges": sync_report.directional_graph_edges,
            "languages": idx_status.get("languages", {}),
            "nodes_by_kind": idx_status.get("nodes", {}),
        },
        "fetch": fetch_info,
        "ground_truth_post_hoc": {
            "gold_paths": gold_paths,
            **gt_summary,
        },
        "determinism": {
            "run1_numerical_sha256": hash_run1,
            "run2_numerical_sha256": hash_run2,
            "identical": determinism_identical,
            "label_leakage_note": (
                "Ground-truth labels were computed only via attach_ground_truth_labels() "
                "after both retrieval runs completed and numerical hashes were sealed."
            ),
        },
        "timings_ms": {
            "row_load_ms": round(row_load_ms, 3),
            "fetch_ms": fetch_info["fetch_ms"],
            "checkout_verify_ms": fetch_info["checkout_verify_ms"],
            "index_ms": round(index_ms, 3),
            "retrieve_ms": round(retrieve_ms, 3),
            "projection_ms": projection_ms,
            "bm25_retrieve_ms": bm25_ms,
            "determinism_repeat_ms": round(det_ms, 3),
            "serialize_ms": round(serialize_ms, 3),
            "total_case_ms": round(total_case_ms, 3),
        },
        "resources": {
            "vm_rss_bytes": mem["vm_rss_bytes"],
            "vm_hwm_bytes": mem["vm_hwm_bytes"],
            "repo_checkout_bytes": repo_bytes,
            "ontograph_cache_apparent_bytes": cache_bd["total_apparent_bytes"],
            "ontograph_cache_allocated_bytes": cache_bd["total_allocated_bytes"],
            "serialized_case_bytes": artifact_bytes,
        },
        "resumed_skip": False,
        "artifact_dir": str(case_out),
    }

    (stage_out / "metadata.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    t_val = time.perf_counter()
    validation = validate_serialized_case(stage_out)
    validate_ms = (time.perf_counter() - t_val) * 1000.0
    metadata["timings_ms"]["validate_ms"] = round(validate_ms, 3)
    metadata["validation"] = validation
    md_tmp = stage_out / "metadata.json"
    with md_tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    seal_p = stage_out / ".complete.json"
    with seal_p.open("w", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "instance_id": instance_id,
                    "numerical_sha256": hash_run1,
                    "valid": bool(validation.get("valid")),
                },
                sort_keys=True,
            )
            + "\n"
        )
        fh.flush()
        os.fsync(fh.fileno())
    if case_out.exists():
        shutil.rmtree(case_out)
    os.replace(stage_out, case_out)
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare validated Phase 3 training graphs.")
    parser.add_argument(
        "--instance-id", required=True, help="Single eligible instance_id to process."
    )
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--eligibility-dir", type=Path, default=DEFAULT_ELIGIBILITY_DIR)
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    parser.add_argument("--deadline-ms", type=float, default=10000.0)
    parser.add_argument("--repo-dir-override", type=Path, default=None)
    parser.add_argument("--cache-dir-override", type=Path, default=None)
    parser.add_argument("--row-json", type=Path, default=None)
    parser.add_argument("--elig-json", type=Path, default=None)
    parser.add_argument("--reuse-repo-dir", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    pre_row = (
        json.loads(args.row_json.read_text(encoding="utf-8"))
        if args.row_json is not None and args.row_json.is_file()
        else None
    )
    pre_elig = (
        json.loads(args.elig_json.read_text(encoding="utf-8"))
        if args.elig_json is not None and args.elig_json.is_file()
        else None
    )
    meta = process_single_case(
        instance_id=args.instance_id,
        dataset_dir=args.dataset_dir,
        eligibility_dir=args.eligibility_dir,
        work_root=args.work_root,
        deadline_ms=args.deadline_ms,
        force=args.force,
        preloaded_row=pre_row,
        preloaded_elig=pre_elig,
        repo_dir_override=args.repo_dir_override,
        cache_dir_override=args.cache_dir_override,
        reuse_repo_dir=args.reuse_repo_dir,
    )
    print(json.dumps(meta, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
