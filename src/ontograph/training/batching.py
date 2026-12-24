"""Variable-sized disconnected graph batching with node/edge budgets (NumPy + optional Torch)."""

from __future__ import annotations

import random
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from ontograph.training.features import FeaturePreprocessor, compute_c1_baseline_score
from ontograph.training.schema import RELATION_PAIR_MAP, SLOT_IS_DIRECT_ANCHOR

RelationMode = Literal["typed", "homogenized", "drop_edges"]


@dataclass(frozen=True)
class GraphBatchInputs:
    """Strictly label-free inputs for disconnected multi-graph GNN forward passes."""

    cand_features: np.ndarray  # (total_cands, 40) float32 (preprocessed)
    cand_base_scores: np.ndarray  # (total_cands,) float32 (raw C1 baseline score)
    cand_is_direct_anchor: np.ndarray  # (total_cands,) float32 {0, 1}
    cand_to_node: np.ndarray  # (total_cands,) int64 (offset into batch nodes; -1 if truncated)
    cand_offsets: np.ndarray  # (B + 1,) int64
    cand_batch_idx: np.ndarray  # (total_cands,) int64
    node_kinds: np.ndarray  # (total_nodes,) int64 (0..5)
    node_file_mask: np.ndarray  # (total_nodes,) int8 {0, 1}
    node_to_cand: np.ndarray  # (total_nodes,) int64 (offset into batch cands; -1 if ctx/non-cand)
    node_struct_feats: np.ndarray  # (total_nodes, 4) float32 (pure non-label graph topology)
    node_batch_idx: np.ndarray  # (total_nodes,) int64
    edge_src: np.ndarray  # (total_edges,) int64 (strictly within each graph)
    edge_dst: np.ndarray  # (total_edges,) int64 (strictly within each graph)
    edge_rel: np.ndarray  # (total_edges,) int64 (0..17)
    edge_conf: np.ndarray  # (total_edges,) float32 in [0, 1]
    case_ids: tuple[str, ...]
    num_graphs: int


@dataclass(frozen=True)
class GraphBatchLabels:
    """Ground-truth labels kept structurally separate from GraphBatchInputs."""

    cand_labels: np.ndarray  # (total_cands,) float32 {0, 1}
    cand_offsets: np.ndarray  # (B + 1,) int64
    sample_weights: np.ndarray  # (B,) float32 (optional quality weight per query)


def compute_node_struct_features(
    num_nodes: int,
    file_mask: np.ndarray,
    edge_src: np.ndarray,
    edge_dst: np.ndarray,
) -> np.ndarray:
    """Compute 4 purely structural, label-free node attributes for context & file nodes.

    Columns: [is_file_node, log1p(in_deg)/log1p(64), log1p(out_deg)/log1p(64), is_isolated].
    """
    out = np.zeros((num_nodes, 4), dtype=np.float32)
    if num_nodes == 0:
        return out
    out[:, 0] = file_mask.astype(np.float32)
    in_deg = np.zeros(num_nodes, dtype=np.float32)
    out_deg = np.zeros(num_nodes, dtype=np.float32)
    if edge_src.size > 0:
        np.add.at(out_deg, edge_src, 1.0)
        np.add.at(in_deg, edge_dst, 1.0)
    denom = np.float32(np.log1p(64.0))
    out[:, 1] = np.clip(np.log1p(in_deg) / denom, 0.0, 2.0)
    out[:, 2] = np.clip(np.log1p(out_deg) / denom, 0.0, 2.0)
    out[:, 3] = ((in_deg + out_deg) == 0.0).astype(np.float32)
    return out


def make_budgeted_batches(
    indices: Sequence[int],
    cand_counts: Sequence[int],
    node_counts: Sequence[int],
    edge_counts: Sequence[int],
    *,
    max_graphs: int = 32,
    max_nodes: int = 12288,
    max_edges: int = 98304,
    shuffle: bool = True,
    seed: int = 42,
) -> list[list[int]]:
    """Group case indices into batches obeying graph, node, and edge caps.

    Never drops a single oversized case: if one graph exceeds a cap it runs alone.
    """
    if max_graphs < 1:
        raise ValueError("max_graphs must be >= 1")
    ordered = list(indices)
    if shuffle:
        rng = random.Random(seed)
        rng.shuffle(ordered)

    batches: list[list[int]] = []
    cur: list[int] = []
    cur_n = 0
    cur_e = 0
    for idx in ordered:
        n = int(node_counts[idx])
        e = int(edge_counts[idx])
        _ = cand_counts[idx]
        if cur and (len(cur) >= max_graphs or cur_n + n > max_nodes or cur_e + e > max_edges):
            batches.append(cur)
            cur = []
            cur_n = 0
            cur_e = 0
        cur.append(idx)
        cur_n += n
        cur_e += e
    if cur:
        batches.append(cur)
    return batches


def collate_graph_batch(
    dataset: Any,
    indices: Sequence[int],
    preprocessor: FeaturePreprocessor,
    *,
    relation_mode: RelationMode = "typed",
    use_edge_conf: bool = True,
    shuffle_edges: bool = False,
    edge_shuffle_seed: int = 42,
    sample_weights: Mapping[int, float] | Sequence[float] | None = None,
) -> tuple[GraphBatchInputs, GraphBatchLabels]:
    """Pack independent case graphs into one disconnected batch with exact index offsetting."""
    if not indices:
        raise ValueError("Cannot collate an empty batch")
    if relation_mode not in ("typed", "homogenized", "drop_edges"):
        raise ValueError(f"Unsupported relation_mode: {relation_mode!r}")

    feat_chunks: list[np.ndarray] = []
    base_chunks: list[np.ndarray] = []
    anc_chunks: list[np.ndarray] = []
    c2n_chunks: list[np.ndarray] = []
    c_batch_chunks: list[np.ndarray] = []
    clab_chunks: list[np.ndarray] = []

    nk_chunks: list[np.ndarray] = []
    nfm_chunks: list[np.ndarray] = []
    n2c_chunks: list[np.ndarray] = []
    nstruct_chunks: list[np.ndarray] = []
    n_batch_chunks: list[np.ndarray] = []

    esrc_chunks: list[np.ndarray] = []
    edst_chunks: list[np.ndarray] = []
    erel_chunks: list[np.ndarray] = []
    econf_chunks: list[np.ndarray] = []

    cand_offsets = np.zeros(len(indices) + 1, dtype=np.int64)
    weights = np.ones(len(indices), dtype=np.float32)
    case_ids: list[str] = []

    c_base = 0
    n_base = 0
    for b_pos, case_idx in enumerate(indices):
        case = dataset.get_case(case_idx)
        case_ids.append(case.instance_id)

        raw_x = case.cand_features
        nc = int(raw_x.shape[0])
        nm = int(case.node_kinds.shape[0])
        cand_offsets[b_pos] = c_base

        feat_chunks.append(preprocessor.transform(raw_x))
        base_chunks.append(compute_c1_baseline_score(raw_x))
        anc_chunks.append(raw_x[:, SLOT_IS_DIRECT_ANCHOR].astype(np.float32, copy=True))
        clab_chunks.append(case.cand_labels.astype(np.float32, copy=True))

        c2n = case.cand_to_node.astype(np.int64, copy=True)
        valid_c2n = c2n >= 0
        c2n[valid_c2n] += n_base
        c2n_chunks.append(c2n)
        c_batch_chunks.append(np.full(nc, b_pos, dtype=np.int64))

        nk_chunks.append(case.node_kinds.astype(np.int64, copy=True))
        nfm_chunks.append(case.node_file_mask.astype(np.int8, copy=True))
        n2c = case.node_to_cand.astype(np.int64, copy=True)
        valid_n2c = n2c >= 0
        n2c[valid_n2c] += c_base
        n2c_chunks.append(n2c)
        n_batch_chunks.append(np.full(nm, b_pos, dtype=np.int64))

        if relation_mode == "drop_edges" or case.edge_src.size == 0:
            local_src = np.zeros(0, dtype=np.int32)
            local_dst = np.zeros(0, dtype=np.int32)
            esrc = np.zeros(0, dtype=np.int64)
            edst = np.zeros(0, dtype=np.int64)
            erel = np.zeros(0, dtype=np.int64)
            econf = np.zeros(0, dtype=np.float32)
        elif shuffle_edges and case.edge_src.size >= 4:
            rng_sh = np.random.default_rng(
                (int(edge_shuffle_seed) * 1000003 + zlib.crc32(case.instance_id.encode("utf-8")))
                & 0xFFFFFFFF
            )
            fwd_mask = case.edge_rel < 9
            fwd_src = case.edge_src[fwd_mask]
            fwd_dst = case.edge_dst[fwd_mask]
            fwd_rel = case.edge_rel[fwd_mask]
            fwd_conf = case.edge_conf[fwd_mask]
            new_dst = fwd_dst.copy()
            for r_val in np.unique(fwd_rel):
                r_idx = np.flatnonzero(fwd_rel == r_val)
                if r_idx.size >= 2:
                    new_dst[r_idx] = fwd_dst[rng_sh.permutation(r_idx)]
            rev_src = new_dst
            rev_dst = fwd_src
            rev_rel = np.asarray(
                [RELATION_PAIR_MAP[int(r_v)] for r_v in fwd_rel.tolist()], dtype=np.int8
            )
            rev_conf = fwd_conf
            local_src = np.concatenate([fwd_src, rev_src]).astype(np.int32)
            local_dst = np.concatenate([new_dst, rev_dst]).astype(np.int32)
            raw_rel = np.concatenate([fwd_rel, rev_rel]).astype(np.int64)
            raw_conf = np.concatenate([fwd_conf, rev_conf]).astype(np.float32)
            esrc = local_src.astype(np.int64) + n_base
            edst = local_dst.astype(np.int64) + n_base
            erel = (
                np.zeros(esrc.shape[0], dtype=np.int64)
                if relation_mode == "homogenized"
                else raw_rel
            )
            econf = raw_conf if use_edge_conf else np.ones(esrc.shape[0], dtype=np.float32)
        else:
            local_src = case.edge_src
            local_dst = case.edge_dst
            esrc = case.edge_src.astype(np.int64, copy=True) + n_base
            edst = case.edge_dst.astype(np.int64, copy=True) + n_base
            if relation_mode == "homogenized":
                erel = np.zeros(esrc.shape[0], dtype=np.int64)
            else:
                erel = case.edge_rel.astype(np.int64, copy=True)
            econf = (
                case.edge_conf.astype(np.float32, copy=True)
                if use_edge_conf
                else np.ones(esrc.shape[0], dtype=np.float32)
            )

        nstruct_chunks.append(
            compute_node_struct_features(nm, case.node_file_mask, local_src, local_dst)
        )

        esrc_chunks.append(esrc)
        edst_chunks.append(edst)
        erel_chunks.append(erel)
        econf_chunks.append(econf)

        if sample_weights is not None:
            weights[b_pos] = float(sample_weights[case_idx])

        c_base += nc
        n_base += nm

    cand_offsets[len(indices)] = c_base

    def _cat(chunks: list[np.ndarray], shape_tail: tuple[int, ...], dtype: Any) -> np.ndarray:
        if not chunks:
            return np.zeros((0, *shape_tail), dtype=dtype)
        return np.concatenate(chunks, axis=0)

    inputs = GraphBatchInputs(
        cand_features=_cat(feat_chunks, (40,), np.float32),
        cand_base_scores=_cat(base_chunks, (), np.float32),
        cand_is_direct_anchor=_cat(anc_chunks, (), np.float32),
        cand_to_node=_cat(c2n_chunks, (), np.int64),
        cand_offsets=cand_offsets,
        cand_batch_idx=_cat(c_batch_chunks, (), np.int64),
        node_kinds=_cat(nk_chunks, (), np.int64),
        node_file_mask=_cat(nfm_chunks, (), np.int8),
        node_to_cand=_cat(n2c_chunks, (), np.int64),
        node_struct_feats=_cat(nstruct_chunks, (4,), np.float32),
        node_batch_idx=_cat(n_batch_chunks, (), np.int64),
        edge_src=_cat(esrc_chunks, (), np.int64),
        edge_dst=_cat(edst_chunks, (), np.int64),
        edge_rel=_cat(erel_chunks, (), np.int64),
        edge_conf=_cat(econf_chunks, (), np.float32),
        case_ids=tuple(case_ids),
        num_graphs=len(indices),
    )
    labels = GraphBatchLabels(
        cand_labels=_cat(clab_chunks, (), np.float32),
        cand_offsets=cand_offsets.copy(),
        sample_weights=weights,
    )
    return inputs, labels


def batch_inputs_to_torch(inputs: GraphBatchInputs, device: Any) -> dict[str, Any]:
    """Convert GraphBatchInputs arrays to PyTorch tensors on the target device."""
    import torch

    return {
        "cand_features": torch.from_numpy(inputs.cand_features).to(device, non_blocking=True),
        "cand_base_scores": torch.from_numpy(inputs.cand_base_scores).to(device, non_blocking=True),
        "cand_is_direct_anchor": torch.from_numpy(inputs.cand_is_direct_anchor).to(
            device, non_blocking=True
        ),
        "cand_to_node": torch.from_numpy(inputs.cand_to_node).to(device, non_blocking=True),
        "cand_offsets": torch.from_numpy(inputs.cand_offsets).to(device, non_blocking=True),
        "node_kinds": torch.from_numpy(inputs.node_kinds).to(device, non_blocking=True),
        "node_file_mask": torch.from_numpy(inputs.node_file_mask).to(device, non_blocking=True),
        "node_to_cand": torch.from_numpy(inputs.node_to_cand).to(device, non_blocking=True),
        "node_struct_feats": torch.from_numpy(inputs.node_struct_feats).to(
            device, non_blocking=True
        ),
        "edge_src": torch.from_numpy(inputs.edge_src).to(device, non_blocking=True),
        "edge_dst": torch.from_numpy(inputs.edge_dst).to(device, non_blocking=True),
        "edge_rel": torch.from_numpy(inputs.edge_rel).to(device, non_blocking=True),
        "edge_conf": torch.from_numpy(inputs.edge_conf).to(device, non_blocking=True),
    }


def batch_labels_to_torch(labels: GraphBatchLabels, device: Any) -> dict[str, Any]:
    """Convert GraphBatchLabels arrays to PyTorch tensors on the target device."""
    import torch

    return {
        "cand_labels": torch.from_numpy(labels.cand_labels).to(device, non_blocking=True),
        "cand_offsets": torch.from_numpy(labels.cand_offsets).to(device, non_blocking=True),
        "sample_weights": torch.from_numpy(labels.sample_weights).to(device, non_blocking=True),
    }
