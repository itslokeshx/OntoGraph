from __future__ import annotations

import numpy as np

from ontograph.training.batching import collate_graph_batch
from ontograph.training.dataset import CaseRecord
from ontograph.training.features import FeaturePreprocessor


class _FakeDS:
    def __init__(self, rec: CaseRecord) -> None:
        self.rec = rec

    def get_case(self, _idx: int) -> CaseRecord:
        return self.rec


def test_shuffle_edges_preserves_degrees_and_rel_counts_deterministically() -> None:
    rng = np.random.default_rng(7)
    feats = rng.normal(size=(6, 40)).astype(np.float32)
    feats[:, 0] = 0.0
    fwd_src = np.array([0, 0, 1, 2, 3, 4, 1, 2], dtype=np.int32)
    fwd_dst = np.array([1, 2, 3, 4, 5, 0, 4, 5], dtype=np.int32)
    fwd_rel = np.array([0, 0, 0, 0, 2, 2, 2, 2], dtype=np.int8)
    rev_src = fwd_dst
    rev_dst = fwd_src
    rev_rel = (fwd_rel + 9).astype(np.int8)
    es = np.concatenate([fwd_src, rev_src])
    ed = np.concatenate([fwd_dst, rev_dst])
    er = np.concatenate([fwd_rel, rev_rel])
    ec = np.ones_like(er, dtype=np.float32)
    rec = CaseRecord(
        instance_id="case_alpha_001",
        split="train",
        cand_features=feats,
        cand_file_ids=np.arange(6, dtype=np.int64),
        cand_to_node=np.arange(6, dtype=np.int32),
        cand_labels=np.array([1, 0, 0, 0, 0, 0], dtype=np.int8),
        node_kinds=np.zeros(6, dtype=np.int8),
        node_file_mask=np.ones(6, dtype=np.int8),
        node_to_cand=np.arange(6, dtype=np.int32),
        node_labels=np.array([1, 0, 0, 0, 0, 0], dtype=np.int8),
        edge_src=es,
        edge_dst=ed,
        edge_rel=er,
        edge_conf=ec,
    )
    prep = FeaturePreprocessor.fit(feats, mode="standardize", fit_split="train")
    ds = _FakeDS(rec)

    orig_in, _ = collate_graph_batch(ds, [0], prep, shuffle_edges=False)
    sh1_in, _ = collate_graph_batch(ds, [0], prep, shuffle_edges=True, edge_shuffle_seed=42)
    sh2_in, _ = collate_graph_batch(ds, [0], prep, shuffle_edges=True, edge_shuffle_seed=42)

    assert np.array_equal(sh1_in.edge_src, sh2_in.edge_src)
    assert np.array_equal(sh1_in.edge_dst, sh2_in.edge_dst)
    assert np.array_equal(sh1_in.edge_rel, sh2_in.edge_rel)
    assert not np.array_equal(orig_in.edge_dst, sh1_in.edge_dst)
    assert np.array_equal(
        np.bincount(orig_in.edge_rel, minlength=18),
        np.bincount(sh1_in.edge_rel, minlength=18),
    )
    assert np.array_equal(
        np.bincount(orig_in.edge_src, minlength=6),
        np.bincount(sh1_in.edge_src, minlength=6),
    )
    assert np.array_equal(
        np.bincount(orig_in.edge_dst, minlength=6),
        np.bincount(sh1_in.edge_dst, minlength=6),
    )
    assert np.allclose(orig_in.node_struct_feats, sh1_in.node_struct_feats)
