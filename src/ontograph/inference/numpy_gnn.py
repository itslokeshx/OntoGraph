"""Pure-NumPy/SciPy float32 inference runtime for RelGATv2Reranker and FeatureOnlyMLPReranker."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ontograph.inference.contracts import ArtifactVerificationError
from ontograph.training.batching import GraphBatchInputs
from ontograph.training.gnn import GNNConfig

_ERF_FN: Any = None

_INV_SQRT2 = np.float32(1.0 / math.sqrt(2.0))
_LN_EPS = np.float32(1e-5)
_LEAKY_SLOPE = np.float32(0.2)
_NEG_INF_BUF = np.float32(-1e30)
_SOFTMAX_DENOM_MIN = np.float32(1e-12)
_LOG_CONF_MIN = np.float32(1e-3)
_LOG_CONF_MAX = np.float32(1.0)


def _linear(x: np.ndarray, weight: np.ndarray, bias: np.ndarray | None = None) -> np.ndarray:
    out = x @ weight.T
    if bias is not None:
        out = out + bias
    return np.asarray(out, dtype=np.float32)


def _layer_norm(
    x: np.ndarray,
    weight: np.ndarray,
    bias: np.ndarray,
    eps: np.float32 = _LN_EPS,
) -> np.ndarray:
    mean = np.mean(x, axis=-1, keepdims=True, dtype=np.float32)
    diff = x - mean
    var = np.mean(diff * diff, axis=-1, keepdims=True, dtype=np.float32)
    normed = diff / np.sqrt(var + eps)
    return np.asarray(normed * weight + bias, dtype=np.float32)


def _erf_numpy_f32(x: np.ndarray) -> np.ndarray:
    """Pure-NumPy float32 erf via Abramowitz & Stegun 7.1.26 (max abs err < 2e-7, zero SciPy)."""
    x64 = np.asarray(x, dtype=np.float64)
    sign = np.sign(x64)
    ax = np.abs(x64)
    t = 1.0 / (1.0 + 0.3275911 * ax)
    poly = t * (
        0.254829592
        + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))
    )
    return np.asarray(sign * (1.0 - poly * np.exp(-ax * ax)), dtype=np.float32)


def _gelu(x: np.ndarray) -> np.ndarray:
    global _ERF_FN
    if _ERF_FN is None:
        _ERF_FN = _erf_numpy_f32
    half = np.float32(0.5)
    one = np.float32(1.0)
    return np.asarray(half * x * (one + _ERF_FN(x * _INV_SQRT2)), dtype=np.float32)


def _leaky_relu(x: np.ndarray, slope: np.float32 = _LEAKY_SLOPE) -> np.ndarray:
    return np.asarray(np.where(x > np.float32(0.0), x, slope * x), dtype=np.float32)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    clipped = np.clip(x.astype(np.float32, copy=False), np.float32(-60.0), np.float32(60.0))
    return np.asarray(np.float32(1.0) / (np.float32(1.0) + np.exp(-clipped)), dtype=np.float32)


def _apply_residual_combination_numpy(
    base_scores: np.ndarray,
    is_direct_anchor: np.ndarray,
    delta: np.ndarray,
    gate: np.ndarray,
    eta_raw: np.ndarray,
    *,
    max_residual: float,
    anchor_safe_max_residual: float,
    protect_direct_anchors: bool,
) -> tuple[np.ndarray, np.ndarray]:
    eta = _sigmoid(eta_raw) * np.float32(max_residual)
    raw_res = (eta * gate * np.tanh(delta)).astype(np.float32, copy=False)
    if protect_direct_anchors:
        anchor_mask = (is_direct_anchor > np.float32(0.5)).astype(np.float32)
        safe_cap = np.float32(anchor_safe_max_residual)
        clamped = np.clip(raw_res, -safe_cap, safe_cap)
        residual = anchor_mask * clamped + (np.float32(1.0) - anchor_mask) * raw_res
    else:
        residual = raw_res
    return (base_scores.astype(np.float32, copy=False) + residual).astype(
        np.float32, copy=False
    ), residual.astype(np.float32, copy=False)


def _require(
    weights: dict[str, np.ndarray],
    key: str,
    expected_shape: tuple[int, ...],
) -> np.ndarray:
    arr = weights.get(key)
    if arr is None:
        raise ArtifactVerificationError(f"Missing required GNN weight tensor: {key!r}")
    if arr.dtype != np.float32:
        arr = arr.astype(np.float32, copy=False)
    if tuple(arr.shape) != expected_shape:
        raise ArtifactVerificationError(
            f"Tensor {key!r} shape mismatch: got {tuple(arr.shape)}, expected {expected_shape}"
        )
    if not bool(np.all(np.isfinite(arr))):
        raise ArtifactVerificationError(f"Non-finite values in tensor {key!r}")
    return np.ascontiguousarray(arr, dtype=np.float32)


class _SparseRelGATv2LayerNumPy:
    def __init__(self, cfg: GNNConfig, weights: dict[str, np.ndarray], idx: int) -> None:
        h = cfg.hidden_dim
        nh = cfg.num_heads
        hd = h // nh
        p = f"layers.{idx}"
        self.h = h
        self.num_heads = nh
        self.head_dim = hd
        self.use_edge_conf = cfg.use_edge_conf
        self.use_ffn = cfg.use_ffn

        self.w_q_w = _require(weights, f"{p}.w_q.weight", (h, h))
        self.w_q_b = _require(weights, f"{p}.w_q.bias", (h,))
        self.w_k_w = _require(weights, f"{p}.w_k.weight", (h, h))
        self.w_k_b = _require(weights, f"{p}.w_k.bias", (h,))
        self.w_v_w = _require(weights, f"{p}.w_v.weight", (h, h))
        self.w_v_b = _require(weights, f"{p}.w_v.bias", (h,))
        self.rel_k_w = _require(weights, f"{p}.rel_k_proj.weight", (h, h))
        self.rel_v_w = _require(weights, f"{p}.rel_v_proj.weight", (h, h))
        self.attn_vec = _require(weights, f"{p}.attn_vec", (nh, hd))
        self.conf_weight = (
            _require(weights, f"{p}.conf_weight", ()) if self.use_edge_conf else np.float32(0.0)
        )
        self.w_out_w = _require(weights, f"{p}.w_out.weight", (h, h))
        self.w_out_b = _require(weights, f"{p}.w_out.bias", (h,))
        self.gate_proj_w = _require(weights, f"{p}.gate_proj.weight", (h, 2 * h))
        self.gate_proj_b = _require(weights, f"{p}.gate_proj.bias", (h,))
        self.norm1_w = _require(weights, f"{p}.norm1.weight", (h,))
        self.norm1_b = _require(weights, f"{p}.norm1.bias", (h,))
        if self.use_ffn:
            ff = h * cfg.ffn_mult
            self.ffn0_w = _require(weights, f"{p}.ffn.0.weight", (ff, h))
            self.ffn0_b = _require(weights, f"{p}.ffn.0.bias", (ff,))
            self.ffn3_w = _require(weights, f"{p}.ffn.3.weight", (h, ff))
            self.ffn3_b = _require(weights, f"{p}.ffn.3.bias", (h,))
            self.norm2_w = _require(weights, f"{p}.norm2.weight", (h,))
            self.norm2_b = _require(weights, f"{p}.norm2.bias", (h,))

    def forward(
        self,
        h: np.ndarray,
        edge_src: np.ndarray,
        edge_dst: np.ndarray,
        edge_rel: np.ndarray,
        edge_conf: np.ndarray,
        rel_table: np.ndarray,
    ) -> np.ndarray:
        m_nodes = int(h.shape[0])
        h_dim = int(h.shape[1])
        nh = self.num_heads
        hd = self.head_dim

        if edge_src.size > 0:
            q_all = _linear(h, self.w_q_w, self.w_q_b).reshape(m_nodes, nh, hd)
            k_all = _linear(h, self.w_k_w, self.w_k_b).reshape(m_nodes, nh, hd)
            v_all = _linear(h, self.w_v_w, self.w_v_b).reshape(m_nodes, nh, hd)

            r_emb = rel_table[edge_rel]
            r_k = _linear(r_emb, self.rel_k_w).reshape(-1, nh, hd)
            r_v = _linear(r_emb, self.rel_v_w).reshape(-1, nh, hd)

            q_e = q_all[edge_dst]
            k_e = k_all[edge_src]
            v_e = v_all[edge_src] + r_v

            z = _leaky_relu(q_e + k_e + r_k)
            logits = np.sum(z * self.attn_vec[None, :, :], axis=-1, dtype=np.float32)
            if self.use_edge_conf:
                log_conf = np.log(
                    np.clip(edge_conf.astype(np.float32, copy=False), _LOG_CONF_MIN, _LOG_CONF_MAX)
                )
                logits = logits + self.conf_weight * log_conf[:, None]

            max_buf = np.full((m_nodes, nh), -np.inf, dtype=np.float32)
            np.maximum.at(max_buf, edge_dst, logits)
            safe_max = np.where(np.isfinite(max_buf), max_buf, np.float32(0.0))
            exp_w = np.exp(
                np.clip(logits - safe_max[edge_dst], np.float32(-60.0), np.float32(0.0))
            ).astype(np.float32, copy=False)
            sum_buf = np.zeros((m_nodes, nh), dtype=np.float32)
            np.add.at(sum_buf, edge_dst, exp_w)
            alpha = exp_w / np.maximum(sum_buf[edge_dst], _SOFTMAX_DENOM_MIN)

            weighted_v = v_e * alpha[:, :, None]
            agg = np.zeros((m_nodes, nh, hd), dtype=np.float32)
            np.add.at(agg, edge_dst, weighted_v)
            msg = _linear(agg.reshape(m_nodes, h_dim), self.w_out_w, self.w_out_b)
        else:
            msg = np.zeros_like(h, dtype=np.float32)

        gate_in = np.concatenate([h, msg], axis=-1)
        gate = _sigmoid(_linear(gate_in, self.gate_proj_w, self.gate_proj_b))
        h_out = _layer_norm(h + gate * _gelu(msg), self.norm1_w, self.norm1_b)
        if self.use_ffn:
            ff = _linear(_gelu(_linear(h_out, self.ffn0_w, self.ffn0_b)), self.ffn3_w, self.ffn3_b)
            h_out = _layer_norm(h_out + ff, self.norm2_w, self.norm2_b)
        return h_out


class RelGATv2NumPyModel:
    """Exact eval-mode float32 NumPy implementation of `RelGATv2Reranker`."""

    def __init__(self, cfg: GNNConfig, weights: dict[str, np.ndarray]) -> None:
        if cfg.hidden_dim % cfg.num_heads != 0:
            raise ArtifactVerificationError(
                f"hidden_dim ({cfg.hidden_dim}) must be divisible by num_heads ({cfg.num_heads})"
            )
        self.config = cfg
        h = cfg.hidden_dim
        self.parameter_count = int(sum(int(np.asarray(v).size) for v in weights.values()))

        self.fe0_w = _require(weights, "file_encoder.0.weight", (h, cfg.input_dim))
        self.fe0_b = _require(weights, "file_encoder.0.bias", (h,))
        self.fe1_w = _require(weights, "file_encoder.1.weight", (h,))
        self.fe1_b = _require(weights, "file_encoder.1.bias", (h,))
        self.fe4_w = _require(weights, "file_encoder.4.weight", (h, h))
        self.fe4_b = _require(weights, "file_encoder.4.bias", (h,))
        self.fe5_w = _require(weights, "file_encoder.5.weight", (h,))
        self.fe5_b = _require(weights, "file_encoder.5.bias", (h,))

        self.node_kind_emb = _require(weights, "node_kind_emb.weight", (cfg.num_node_kinds, h))
        self.se0_w = _require(weights, "struct_encoder.0.weight", (h, cfg.struct_dim))
        self.se0_b = _require(weights, "struct_encoder.0.bias", (h,))
        self.se1_w = _require(weights, "struct_encoder.1.weight", (h,))
        self.se1_b = _require(weights, "struct_encoder.1.bias", (h,))
        self.se3_w = _require(weights, "struct_encoder.3.weight", (h, h))
        self.se3_b = _require(weights, "struct_encoder.3.bias", (h,))
        self.se4_w = _require(weights, "struct_encoder.4.weight", (h,))
        self.se4_b = _require(weights, "struct_encoder.4.bias", (h,))

        self.rel_emb = _require(weights, "rel_emb.weight", (cfg.num_relations, h))
        self.layers = [_SparseRelGATv2LayerNumPy(cfg, weights, i) for i in range(cfg.num_layers)]

        head_in = 3 * h + 2
        self.sh0_w = _require(weights, "score_head.0.weight", (h, head_in))
        self.sh0_b = _require(weights, "score_head.0.bias", (h,))
        self.sh1_w = _require(weights, "score_head.1.weight", (h,))
        self.sh1_b = _require(weights, "score_head.1.bias", (h,))
        self.sh4_w = _require(weights, "score_head.4.weight", (1, h))
        self.sh4_b = _require(weights, "score_head.4.bias", (1,))
        self.gh_w = _require(weights, "gate_head.weight", (1, head_in))
        self.gh_b = _require(weights, "gate_head.bias", (1,))
        self.eta_raw = _require(weights, "eta_raw", ())

    def forward(
        self,
        batch: GraphBatchInputs,
        *,
        disable_graph: bool = False,
    ) -> np.ndarray:
        cand_x = np.asarray(batch.cand_features, dtype=np.float32)
        base = np.asarray(batch.cand_base_scores, dtype=np.float32)
        anchors = np.asarray(batch.cand_is_direct_anchor, dtype=np.float32)
        cand_to_node = np.asarray(batch.cand_to_node, dtype=np.int64)
        node_kinds = np.asarray(batch.node_kinds, dtype=np.int64)
        node_to_cand = np.asarray(batch.node_to_cand, dtype=np.int64)
        node_struct = np.asarray(batch.node_struct_feats, dtype=np.float32)
        edge_src = np.asarray(batch.edge_src, dtype=np.int64)
        edge_dst = np.asarray(batch.edge_dst, dtype=np.int64)
        edge_rel = np.asarray(batch.edge_rel, dtype=np.int64)
        edge_conf = np.asarray(batch.edge_conf, dtype=np.float32)

        h_c = _gelu(_layer_norm(_linear(cand_x, self.fe0_w, self.fe0_b), self.fe1_w, self.fe1_b))
        cand_emb = _gelu(_layer_norm(_linear(h_c, self.fe4_w, self.fe4_b), self.fe5_w, self.fe5_b))

        n_cands = int(cand_emb.shape[0])
        n_nodes = int(node_kinds.shape[0])
        h_dim = int(cand_emb.shape[1])

        if n_nodes > 0 and self.config.enable_message_passing and not disable_graph:
            h_s = _gelu(
                _layer_norm(_linear(node_struct, self.se0_w, self.se0_b), self.se1_w, self.se1_b)
            )
            h_s = _layer_norm(_linear(h_s, self.se3_w, self.se3_b), self.se4_w, self.se4_b)
            h_node = (self.node_kind_emb[node_kinds] + h_s).astype(np.float32, copy=True)

            valid_n = node_to_cand >= 0
            if bool(np.any(valid_n)):
                mapped_nodes = np.nonzero(valid_n)[0]
                h_node[mapped_nodes] = h_node[mapped_nodes] + cand_emb[node_to_cand[mapped_nodes]]

            for layer in self.layers:
                h_node = layer.forward(
                    h_node, edge_src, edge_dst, edge_rel, edge_conf, self.rel_emb
                )

            valid_c = cand_to_node >= 0
            in_graph = valid_c.astype(np.float32)
            graph_emb = np.zeros((n_cands, h_dim), dtype=np.float32)
            if bool(np.any(valid_c)):
                c_idx = np.nonzero(valid_c)[0]
                graph_emb[c_idx] = h_node[cand_to_node[c_idx]]
        else:
            in_graph = np.zeros((n_cands,), dtype=np.float32)
            graph_emb = np.zeros((n_cands, h_dim), dtype=np.float32)

        s_in = np.concatenate(
            [
                cand_emb,
                graph_emb,
                graph_emb - cand_emb,
                base[:, None],
                in_graph[:, None],
            ],
            axis=-1,
        )
        sh = _gelu(_layer_norm(_linear(s_in, self.sh0_w, self.sh0_b), self.sh1_w, self.sh1_b))
        delta = _linear(sh, self.sh4_w, self.sh4_b).reshape(-1)
        gate = _sigmoid(_linear(s_in, self.gh_w, self.gh_b).reshape(-1))
        scores, _res = _apply_residual_combination_numpy(
            base,
            anchors,
            delta,
            gate,
            self.eta_raw,
            max_residual=self.config.max_residual,
            anchor_safe_max_residual=self.config.anchor_safe_max_residual,
            protect_direct_anchors=self.config.protect_direct_anchors,
        )
        return scores


class FeatureOnlyMLPNumPyModel:
    """Exact eval-mode float32 NumPy implementation of `FeatureOnlyMLPReranker`."""

    def __init__(self, cfg: GNNConfig, weights: dict[str, np.ndarray]) -> None:
        self.config = cfg
        h = cfg.hidden_dim
        self.parameter_count = int(sum(int(np.asarray(v).size) for v in weights.values()))

        self.fe0_w = _require(weights, "file_encoder.0.weight", (h, cfg.input_dim))
        self.fe0_b = _require(weights, "file_encoder.0.bias", (h,))
        self.fe1_w = _require(weights, "file_encoder.1.weight", (h,))
        self.fe1_b = _require(weights, "file_encoder.1.bias", (h,))
        self.fe4_w = _require(weights, "file_encoder.4.weight", (h, h))
        self.fe4_b = _require(weights, "file_encoder.4.bias", (h,))
        self.fe5_w = _require(weights, "file_encoder.5.weight", (h,))
        self.fe5_b = _require(weights, "file_encoder.5.bias", (h,))

        ff = h * cfg.ffn_mult
        self.blocks: list[tuple[np.ndarray, ...]] = []
        for i in range(cfg.num_layers):
            p = f"blocks.{i}"
            self.blocks.append(
                (
                    _require(weights, f"{p}.0.weight", (ff, h)),
                    _require(weights, f"{p}.0.bias", (ff,)),
                    _require(weights, f"{p}.3.weight", (h, ff)),
                    _require(weights, f"{p}.3.bias", (h,)),
                    _require(weights, f"{p}.4.weight", (h,)),
                    _require(weights, f"{p}.4.bias", (h,)),
                )
            )

        self.sh0_w = _require(weights, "score_head.0.weight", (h, h + 1))
        self.sh0_b = _require(weights, "score_head.0.bias", (h,))
        self.sh1_w = _require(weights, "score_head.1.weight", (h,))
        self.sh1_b = _require(weights, "score_head.1.bias", (h,))
        self.sh4_w = _require(weights, "score_head.4.weight", (1, h))
        self.sh4_b = _require(weights, "score_head.4.bias", (1,))
        self.gh_w = _require(weights, "gate_head.weight", (1, h + 1))
        self.gh_b = _require(weights, "gate_head.bias", (1,))
        self.eta_raw = _require(weights, "eta_raw", ())

    def forward(
        self,
        batch: GraphBatchInputs,
        *,
        disable_graph: bool = False,
    ) -> np.ndarray:
        _ = disable_graph
        cand_x = np.asarray(batch.cand_features, dtype=np.float32)
        base = np.asarray(batch.cand_base_scores, dtype=np.float32)
        anchors = np.asarray(batch.cand_is_direct_anchor, dtype=np.float32)

        h = _gelu(_layer_norm(_linear(cand_x, self.fe0_w, self.fe0_b), self.fe1_w, self.fe1_b))
        h = _gelu(_layer_norm(_linear(h, self.fe4_w, self.fe4_b), self.fe5_w, self.fe5_b))
        for w0, b0, w3, b3, nw, nb in self.blocks:
            blk = _layer_norm(_linear(_gelu(_linear(h, w0, b0)), w3, b3), nw, nb)
            h = h + blk

        s_in = np.concatenate([h, base[:, None]], axis=-1)
        sh = _gelu(_layer_norm(_linear(s_in, self.sh0_w, self.sh0_b), self.sh1_w, self.sh1_b))
        delta = _linear(sh, self.sh4_w, self.sh4_b).reshape(-1)
        gate = _sigmoid(_linear(s_in, self.gh_w, self.gh_b).reshape(-1))
        scores, _res = _apply_residual_combination_numpy(
            base,
            anchors,
            delta,
            gate,
            self.eta_raw,
            max_residual=self.config.max_residual,
            anchor_safe_max_residual=self.config.anchor_safe_max_residual,
            protect_direct_anchors=self.config.protect_direct_anchors,
        )
        return scores


def build_numpy_model(
    cfg: GNNConfig,
    weights: dict[str, np.ndarray],
) -> RelGATv2NumPyModel | FeatureOnlyMLPNumPyModel:
    if cfg.variant == "mlp_control":
        return FeatureOnlyMLPNumPyModel(cfg, weights)
    return RelGATv2NumPyModel(cfg, weights)


__all__ = [
    "FeatureOnlyMLPNumPyModel",
    "RelGATv2NumPyModel",
    "build_numpy_model",
]
