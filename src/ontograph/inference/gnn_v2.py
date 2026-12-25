"""Pure-NumPy CPU-only Lifted Rel-GATv2 v2 reranker with joint File + Symbol readout heads.

Operates directly on the lifted FILE <-> FILE graph (`OGCSR v2`, 14 directional lifted
relations) and 48-slot `features-v2` so 2 message-passing layers cover 6-8 hops of the
raw symbol/route/data graph with zero PyTorch imports on the inference read path.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, cast

import numpy as np

from ontograph.graph.lifted import NUM_LIFTED_DIRECTIONAL_RELATIONS
from ontograph.retrieval.features_v2 import FEATURE_V2_DIM, FEATURE_V2_SCHEMA_DIGEST
from ontograph.training.features import enforce_direct_anchor_protection


@dataclass(frozen=True)
class LiftedGNNV2Config:
    """Architecture contract for the versioned v2 Lifted Rel-GATv2 reranker."""

    input_dim: int = FEATURE_V2_DIM
    symbol_input_dim: int = 8
    hidden_dim: int = 64
    num_layers: int = 2
    num_heads: int = 4
    num_relations: int = NUM_LIFTED_DIRECTIONAL_RELATIONS
    max_residual: float = 0.65
    anchor_safe_max_residual: float = 0.15
    schema_digest: str = FEATURE_V2_SCHEMA_DIGEST


@dataclass(frozen=True)
class LiftedBatchV2:
    """Pure-NumPy inference batch for lifted file + optional symbol joint scoring."""

    file_features: np.ndarray  # float32 [N_f, 48]
    base_scores: np.ndarray  # float32 [N_f]
    is_direct_anchor: np.ndarray  # float32 [N_f]
    edge_src: np.ndarray  # int32 [E]
    edge_dst: np.ndarray  # int32 [E]
    edge_rel: np.ndarray  # int8  [E] in [0..13]
    edge_weight: np.ndarray  # float32 [E]
    symbol_features: np.ndarray | None = None  # float32 [N_s, 8]
    symbol_to_file: np.ndarray | None = None  # int32 [N_s]


def _gelu(x: np.ndarray) -> np.ndarray:
    c = np.float32(0.7978845608)
    k = np.float32(0.044715)
    out: np.ndarray = np.float32(0.5) * x * (
        np.float32(1.0) + np.tanh(c * (x + k * x * x * x))
    )
    return out.astype(np.float32, copy=False)


def _leaky_relu(x: np.ndarray, slope: float = 0.2) -> np.ndarray:
    res: np.ndarray = np.where(x > 0.0, x, x * np.float32(slope)).astype(np.float32, copy=False)
    return res


def _sigmoid(x: np.ndarray) -> np.ndarray:
    xc = np.clip(x, -30.0, 30.0).astype(np.float32)
    res: np.ndarray = (np.float32(1.0) / (np.float32(1.0) + np.exp(-xc))).astype(np.float32)
    return res


def _layer_norm(x: np.ndarray, weight: np.ndarray, bias: np.ndarray) -> np.ndarray:
    mean = np.mean(x, axis=-1, keepdims=True)
    var = np.var(x, axis=-1, keepdims=True)
    normed = (x - mean) / np.sqrt(var + np.float32(1e-5))
    res: np.ndarray = (normed * weight + bias).astype(np.float32, copy=False)
    return res


def _linear(x: np.ndarray, w: np.ndarray, b: np.ndarray) -> np.ndarray:
    res: np.ndarray = (x @ w.T + b).astype(np.float32, copy=False)
    return res


def _segment_softmax(
    logits: np.ndarray,
    dst: np.ndarray,
    num_nodes: int,
) -> np.ndarray:
    """Numerically stable multi-head softmax grouped by destination node index."""
    heads = logits.shape[1]
    max_per_dst = np.full((num_nodes, heads), -1e30, dtype=np.float32)
    np.maximum.at(max_per_dst, dst, logits)
    shifted = np.exp(np.clip(logits - max_per_dst[dst], -30.0, 0.0))
    sum_per_dst = np.zeros((num_nodes, heads), dtype=np.float32)
    np.add.at(sum_per_dst, dst, shifted)
    res: np.ndarray = (shifted / np.maximum(sum_per_dst[dst], np.float32(1e-9))).astype(np.float32)
    return res


class _LiftedGATv2LayerNumPy:
    def __init__(self, idx: int, h: int, heads: int, weights: dict[str, np.ndarray]) -> None:
        self.h = h
        self.heads = heads
        self.head_dim = h // heads
        p = f"layers.{idx}"
        self.w_src = weights[f"{p}.w_src.weight"]
        self.b_src = weights[f"{p}.w_src.bias"]
        self.w_dst = weights[f"{p}.w_dst.weight"]
        self.b_dst = weights[f"{p}.w_dst.bias"]
        self.w_rel = weights[f"{p}.w_rel.weight"]
        self.b_rel = weights[f"{p}.w_rel.bias"]
        self.attn = weights[f"{p}.attn"]  # [heads, head_dim]
        self.w_out = weights[f"{p}.w_out.weight"]
        self.b_out = weights[f"{p}.w_out.bias"]
        self.ln_w = weights[f"{p}.ln.weight"]
        self.ln_b = weights[f"{p}.ln.bias"]

    def forward(
        self,
        h_node: np.ndarray,
        edge_src: np.ndarray,
        edge_dst: np.ndarray,
        edge_rel: np.ndarray,
        edge_weight: np.ndarray,
        rel_emb: np.ndarray,
    ) -> np.ndarray:
        n = h_node.shape[0]
        if edge_src.size == 0 or n == 0:
            return h_node
        hs = _linear(h_node, self.w_src, self.b_src).reshape(n, self.heads, self.head_dim)
        hd = _linear(h_node, self.w_dst, self.b_dst).reshape(n, self.heads, self.head_dim)
        hr = _linear(rel_emb, self.w_rel, self.b_rel).reshape(
            rel_emb.shape[0], self.heads, self.head_dim
        )

        e_hs = hs[edge_src]
        e_hd = hd[edge_dst]
        e_hr = hr[edge_rel]
        act = _leaky_relu(e_hs + e_hd + e_hr)
        logits = np.sum(act * self.attn[None, :, :], axis=-1)
        # Edge confidence/lift weight biases attention logits monotonically
        logits = logits + np.log(np.maximum(edge_weight, np.float32(1e-4)))[:, None] * np.float32(
            0.25
        )
        alpha = _segment_softmax(logits, edge_dst, n)
        msg = e_hs * alpha[:, :, None]
        agg = np.zeros((n, self.heads, self.head_dim), dtype=np.float32)
        np.add.at(agg, edge_dst, msg)
        out = _linear(agg.reshape(n, self.h), self.w_out, self.b_out)
        return _layer_norm(h_node + _gelu(out), self.ln_w, self.ln_b)


class LiftedRelGATv2NumPyModel:
    """Pure-NumPy eval-mode Rel-GATv2 v2 over lifted FILE <-> FILE graphs + joint symbol head."""

    def __init__(self, cfg: LiftedGNNV2Config, weights: dict[str, np.ndarray]) -> None:
        self.config = cfg
        self.weights = weights
        self.parameter_count = int(sum(int(np.asarray(v).size) for v in weights.values()))
        self.fe0_w = weights["file_enc.0.weight"]
        self.fe0_b = weights["file_enc.0.bias"]
        self.fe1_w = weights["file_enc.1.weight"]
        self.fe1_b = weights["file_enc.1.bias"]
        self.rel_emb = weights["rel_emb"]
        self.layers = [
            _LiftedGATv2LayerNumPy(i, cfg.hidden_dim, cfg.num_heads, weights)
            for i in range(cfg.num_layers)
        ]
        self.head_w = weights["file_head.weight"]
        self.head_b = weights["file_head.bias"]
        self.gate_w = weights["gate_head.weight"]
        self.gate_b = weights["gate_head.bias"]
        self.sym_w = weights["sym_head.weight"]
        self.sym_b = weights["sym_head.bias"]

    @classmethod
    def init_random(
        cls, cfg: LiftedGNNV2Config | None = None, *, seed: int = 42
    ) -> LiftedRelGATv2NumPyModel:
        """Create a deterministically initialized v2 model (for contract tests/export)."""
        c = cfg or LiftedGNNV2Config()
        rng = np.random.default_rng(seed)
        h = c.hidden_dim
        scale = np.float32(0.08)

        def _w(shape: tuple[int, ...]) -> np.ndarray:
            return (rng.standard_normal(shape) * scale).astype(np.float32)

        def _b(n: int) -> np.ndarray:
            return np.zeros((n,), dtype=np.float32)

        def _ones(n: int) -> np.ndarray:
            return np.ones((n,), dtype=np.float32)

        weights: dict[str, np.ndarray] = {
            "file_enc.0.weight": _w((h, c.input_dim)),
            "file_enc.0.bias": _b(h),
            "file_enc.1.weight": _ones(h),
            "file_enc.1.bias": _b(h),
            "rel_emb": _w((c.num_relations, h)),
            "file_head.weight": _w((1, h * 2 + 1)),
            "file_head.bias": _b(1),
            "gate_head.weight": _w((1, h * 2 + 1)),
            "gate_head.bias": _b(1),
            "sym_head.weight": _w((1, h + c.symbol_input_dim)),
            "sym_head.bias": _b(1),
        }
        for i in range(c.num_layers):
            p = f"layers.{i}"
            weights[f"{p}.w_src.weight"] = _w((h, h))
            weights[f"{p}.w_src.bias"] = _b(h)
            weights[f"{p}.w_dst.weight"] = _w((h, h))
            weights[f"{p}.w_dst.bias"] = _b(h)
            weights[f"{p}.w_rel.weight"] = _w((h, h))
            weights[f"{p}.w_rel.bias"] = _b(h)
            weights[f"{p}.attn"] = _w((c.num_heads, h // c.num_heads))
            weights[f"{p}.w_out.weight"] = _w((h, h))
            weights[f"{p}.w_out.bias"] = _b(h)
            weights[f"{p}.ln.weight"] = _ones(h)
            weights[f"{p}.ln.bias"] = _b(h)
        return cls(c, weights)

    def save_bundle(self, out_dir: Path, *, provenance: dict[str, Any] | None = None) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(out_dir / "model_v2.npz", **cast(dict[str, Any], self.weights))
        meta = {
            "format": "ontograph_lifted_rel_gatv2_v2",
            "config": asdict(self.config),
            "parameter_count": self.parameter_count,
            "provenance": provenance or {},
        }
        (out_dir / "manifest_v2.json").write_text(
            json.dumps(meta, indent=2, sort_keys=True), encoding="utf-8"
        )

    @classmethod
    def load_bundle(cls, bundle_dir: Path) -> LiftedRelGATv2NumPyModel:
        meta = json.loads((bundle_dir / "manifest_v2.json").read_text(encoding="utf-8"))
        cfg_d = meta["config"]
        cfg = LiftedGNNV2Config(**cfg_d)
        if cfg.schema_digest != FEATURE_V2_SCHEMA_DIGEST:
            raise ValueError("Incompatible features-v2 schema digest in bundle")
        with np.load(bundle_dir / "model_v2.npz") as npz:
            weights = {k: np.asarray(npz[k], dtype=np.float32) for k in npz.files}
        return cls(cfg, weights)

    def forward(
        self,
        batch: LiftedBatchV2,
        *,
        disable_graph: bool = False,
    ) -> tuple[np.ndarray, np.ndarray | None]:
        """Return `(file_scores, optional_symbol_scores)` with strict anchor protection."""
        x = np.asarray(batch.file_features, dtype=np.float32)
        base = np.asarray(batch.base_scores, dtype=np.float32)
        anchors = np.asarray(batch.is_direct_anchor, dtype=np.float32)
        n = x.shape[0]
        if n == 0:
            return np.zeros(0, dtype=np.float32), None

        h0 = _gelu(_layer_norm(_linear(x, self.fe0_w, self.fe0_b), self.fe1_w, self.fe1_b))
        h = h0.copy()
        if not disable_graph and batch.edge_src.size > 0:
            src = np.asarray(batch.edge_src, dtype=np.int64)
            dst = np.asarray(batch.edge_dst, dtype=np.int64)
            rel = np.asarray(batch.edge_rel, dtype=np.int64)
            ew = np.asarray(batch.edge_weight, dtype=np.float32)
            for layer in self.layers:
                h = layer.forward(h, src, dst, rel, ew, self.rel_emb)

        head_in = np.concatenate([h0, h, base[:, None]], axis=-1)
        delta = np.tanh(_linear(head_in, self.head_w, self.head_b).reshape(-1))
        gate = _sigmoid(_linear(head_in, self.gate_w, self.gate_b).reshape(-1))
        cap = np.where(
            anchors > 0.5,
            np.float32(self.config.anchor_safe_max_residual),
            np.float32(self.config.max_residual),
        )
        raw_scores = (base + gate * delta * cap).astype(np.float32)
        file_scores = enforce_direct_anchor_protection(raw_scores, anchors).astype(np.float32)

        sym_scores: np.ndarray | None = None
        if (
            batch.symbol_features is not None
            and batch.symbol_to_file is not None
            and batch.symbol_features.shape[0] > 0
        ):
            sf = np.asarray(batch.symbol_features, dtype=np.float32)
            s2f = np.asarray(batch.symbol_to_file, dtype=np.int64)
            parent_h = h[np.clip(s2f, 0, max(0, n - 1))]
            sym_in = np.concatenate([parent_h, sf], axis=-1)
            sym_scores = _linear(sym_in, self.sym_w, self.sym_b).reshape(-1).astype(np.float32)

        return file_scores, sym_scores


__all__ = [
    "LiftedBatchV2",
    "LiftedGNNV2Config",
    "LiftedRelGATv2NumPyModel",
]
