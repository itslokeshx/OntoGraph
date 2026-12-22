"""Sparse typed Relational GATv2 reranker (compact ~125K & primary ~1M) + MLP control.

Pure PyTorch sparse edge-based implementation (`scatter_reduce_` + `scatter_add_`) with
forced FP32 segmented attention softmax for NVIDIA T4 FP16 AMP stability and zero
`torch-scatter`/`torch-sparse` C++ wheel fragility on Colab.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ontograph.training.schema import (
    FEATURE_DIM,
    NUM_DIRECTIONAL_RELATIONS,
    NUM_NODE_KINDS,
    NodeKind,
)


@dataclass(frozen=True)
class GNNConfig:
    """Architecture hyperparameters shared across compact (~125K), primary (~1M), and MLP."""

    variant: str = "primary"  # "compact" | "primary" | "mlp_control"
    input_dim: int = FEATURE_DIM
    struct_dim: int = 4
    num_node_kinds: int = NUM_NODE_KINDS
    num_relations: int = NUM_DIRECTIONAL_RELATIONS
    hidden_dim: int = 160
    num_layers: int = 3
    num_heads: int = 4
    ffn_mult: int = 2
    dropout: float = 0.15
    attn_dropout: float = 0.10
    use_edge_conf: bool = True
    use_ffn: bool = True
    initial_eta: float = 0.25
    max_residual: float = 1.5
    anchor_safe_max_residual: float = 0.9
    protect_direct_anchors: bool = True
    enable_message_passing: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GNNConfig:
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


def compact_gnn_config() -> GNNConfig:
    """~125K-parameter capacity ablation variant."""
    return GNNConfig(
        variant="compact",
        hidden_dim=64,
        num_layers=2,
        num_heads=4,
        ffn_mult=2,
        dropout=0.15,
        attn_dropout=0.10,
    )


def primary_gnn_config() -> GNNConfig:
    """~1.0M-parameter primary Relational GATv2 variant (strictly in [900K, 1.1M])."""
    return GNNConfig(
        variant="primary",
        hidden_dim=160,
        num_layers=3,
        num_heads=4,
        ffn_mult=2,
        dropout=0.15,
        attn_dropout=0.10,
    )


def mlp_control_config() -> GNNConfig:
    """Feature-only residual MLP baseline (zero graph message passing)."""
    return GNNConfig(
        variant="mlp_control",
        hidden_dim=192,
        num_layers=3,
        num_heads=1,
        ffn_mult=2,
        dropout=0.15,
        attn_dropout=0.0,
        enable_message_passing=False,
    )


def count_parameters(model: Any) -> dict[str, Any]:
    """Return total trainable parameter count and per-submodule breakdown."""
    total = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total_all = sum(p.numel() for p in model.parameters())
    by_module: dict[str, int] = {}
    for name, module in model.named_children():
        by_module[name] = sum(p.numel() for p in module.parameters() if p.requires_grad)
    # Include standalone top-level parameters such as eta_raw.
    top_level = sum(p.numel() for p in model.parameters(recurse=False) if p.requires_grad)
    if top_level > 0:
        by_module["top_level_scalars"] = top_level
    return {
        "trainable_total": int(total),
        "all_total": int(total_all),
        "by_module": by_module,
    }


def _apply_residual_combination(
    torch_mod: Any,
    base_scores: Any,
    is_direct_anchor: Any,
    delta: Any,
    gate: Any,
    eta_raw: Any,
    *,
    max_residual: float,
    anchor_safe_max_residual: float,
    protect_direct_anchors: bool,
) -> tuple[Any, Any]:
    """Combine `baseline + eta * gate * tanh(delta)` with optional anchor band protection."""
    eta = torch_mod.sigmoid(eta_raw) * float(max_residual)
    raw_res = eta * gate * torch_mod.tanh(delta)
    if protect_direct_anchors:
        anchor_mask = (is_direct_anchor > 0.5).to(raw_res.dtype)
        # Clamp negative shift on verified direct anchors while keeping baseline band intact.
        safe_cap = float(anchor_safe_max_residual)
        clamped = torch_mod.clamp(raw_res, min=-safe_cap, max=safe_cap)
        residual = anchor_mask * clamped + (1.0 - anchor_mask) * raw_res
    else:
        residual = raw_res
    return base_scores.float() + residual.float(), residual.float()


def build_model(config: GNNConfig) -> Any:
    """Instantiate RelGATv2Reranker or FeatureOnlyMLPReranker lazily using PyTorch."""
    import math

    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    if config.variant == "mlp_control":

        class FeatureOnlyMLPReranker(nn.Module):  # type: ignore[misc]
            """Ablation D: feature-only residual MLP sharing exact head/loss/residual contract."""

            def __init__(self, cfg: GNNConfig) -> None:
                super().__init__()
                self.config = cfg
                h = cfg.hidden_dim
                self.file_encoder = nn.Sequential(
                    nn.Linear(cfg.input_dim, h),
                    nn.LayerNorm(h),
                    nn.GELU(),
                    nn.Dropout(cfg.dropout),
                    nn.Linear(h, h),
                    nn.LayerNorm(h),
                    nn.GELU(),
                )
                layers: list[nn.Module] = []
                for _ in range(cfg.num_layers):
                    layers.append(
                        nn.Sequential(
                            nn.Linear(h, h * cfg.ffn_mult),
                            nn.GELU(),
                            nn.Dropout(cfg.dropout),
                            nn.Linear(h * cfg.ffn_mult, h),
                            nn.LayerNorm(h),
                        )
                    )
                self.blocks = nn.ModuleList(layers)
                self.score_head = nn.Sequential(
                    nn.Linear(h + 1, h),
                    nn.LayerNorm(h),
                    nn.GELU(),
                    nn.Dropout(cfg.dropout),
                    nn.Linear(h, 1),
                )
                self.gate_head = nn.Linear(h + 1, 1)
                ratio = max(1e-4, min(1.0 - 1e-4, cfg.initial_eta / cfg.max_residual))
                self.eta_raw = nn.Parameter(torch.tensor(math.log(ratio / (1.0 - ratio))))

            def forward(
                self,
                batch: dict[str, Any],
                *,
                disable_graph: bool = False,
                return_details: bool = False,
            ) -> Any:
                _ = disable_graph
                cand_x = batch["cand_features"]
                base = batch["cand_base_scores"]
                anchors = batch["cand_is_direct_anchor"]
                h = self.file_encoder(cand_x)
                for blk in self.blocks:
                    h = h + blk(h)
                s_in = torch.cat([h, base.unsqueeze(-1)], dim=-1)
                delta = self.score_head(s_in).squeeze(-1)
                gate = torch.sigmoid(self.gate_head(s_in).squeeze(-1))
                scores, residual = _apply_residual_combination(
                    torch,
                    base,
                    anchors,
                    delta,
                    gate,
                    self.eta_raw,
                    max_residual=self.config.max_residual,
                    anchor_safe_max_residual=self.config.anchor_safe_max_residual,
                    protect_direct_anchors=self.config.protect_direct_anchors,
                )
                if return_details:
                    return scores, {"residual": residual, "gate": gate, "delta": delta}
                return scores

        return FeatureOnlyMLPReranker(config)

    if config.hidden_dim % config.num_heads != 0:
        raise ValueError(
            f"hidden_dim ({config.hidden_dim}) must be divisible by num_heads ({config.num_heads})"
        )

    class SparseRelGATv2Layer(nn.Module):  # type: ignore[misc]
        """Directed typed GATv2 dynamic attention over sparse edges with gated residual FFN."""

        def __init__(self, cfg: GNNConfig) -> None:
            super().__init__()
            h = cfg.hidden_dim
            self.num_heads = cfg.num_heads
            self.head_dim = h // cfg.num_heads
            self.use_edge_conf = cfg.use_edge_conf
            self.use_ffn = cfg.use_ffn

            self.w_q = nn.Linear(h, h)
            self.w_k = nn.Linear(h, h)
            self.w_v = nn.Linear(h, h)
            self.rel_k_proj = nn.Linear(h, h, bias=False)
            self.rel_v_proj = nn.Linear(h, h, bias=False)
            self.attn_vec = nn.Parameter(torch.empty(cfg.num_heads, self.head_dim))
            nn.init.xavier_uniform_(self.attn_vec.unsqueeze(0))
            if self.use_edge_conf:
                self.conf_weight = nn.Parameter(torch.tensor(1.0))

            self.w_out = nn.Linear(h, h)
            self.attn_drop = nn.Dropout(cfg.attn_dropout)
            self.drop = nn.Dropout(cfg.dropout)

            self.gate_proj = nn.Linear(2 * h, h)
            self.norm1 = nn.LayerNorm(h)
            if self.use_ffn:
                self.ffn = nn.Sequential(
                    nn.Linear(h, h * cfg.ffn_mult),
                    nn.GELU(),
                    nn.Dropout(cfg.dropout),
                    nn.Linear(h * cfg.ffn_mult, h),
                )
                self.norm2 = nn.LayerNorm(h)

        def forward(
            self,
            h: Any,
            edge_src: Any,
            edge_dst: Any,
            edge_rel: Any,
            edge_conf: Any,
            rel_table: Any,
        ) -> Any:
            m_nodes = h.shape[0]
            h_dim = h.shape[1]
            nh = self.num_heads
            hd = self.head_dim

            if edge_src.numel() > 0:
                q_all = self.w_q(h).view(m_nodes, nh, hd)
                k_all = self.w_k(h).view(m_nodes, nh, hd)
                v_all = self.w_v(h).view(m_nodes, nh, hd)

                r_emb = rel_table[edge_rel]  # (E, H)
                r_k = self.rel_k_proj(r_emb).view(-1, nh, hd)
                r_v = self.rel_v_proj(r_emb).view(-1, nh, hd)

                q_e = q_all[edge_dst]
                k_e = k_all[edge_src]
                v_e = v_all[edge_src] + r_v

                # Dynamic GATv2 attention logits computed in FP32 for T4 AMP numerical stability.
                z = F.leaky_relu(q_e + k_e + r_k, negative_slope=0.2)
                logits = (z.float() * self.attn_vec.float().unsqueeze(0)).sum(dim=-1)  # (E, nh)
                if self.use_edge_conf:
                    log_conf = torch.log(edge_conf.float().clamp(min=1e-3, max=1.0)).unsqueeze(-1)
                    logits = logits + self.conf_weight.float() * log_conf

                dst_idx = edge_dst.unsqueeze(-1).expand(-1, nh)
                # Segmented max -> exp -> sum per (dst, head), strictly safe for isolated nodes.
                max_buf = torch.full((m_nodes, nh), -1e30, dtype=torch.float32, device=h.device)
                max_buf.scatter_reduce_(0, dst_idx, logits, reduce="amax", include_self=True)
                exp_w = torch.exp((logits - max_buf[edge_dst]).clamp(min=-60.0, max=0.0))
                sum_buf = torch.zeros((m_nodes, nh), dtype=torch.float32, device=h.device)
                sum_buf.scatter_add_(0, dst_idx, exp_w)
                alpha = exp_w / sum_buf[edge_dst].clamp_min(1e-12)
                alpha = self.attn_drop(alpha)

                weighted_v = (v_e.float() * alpha.unsqueeze(-1)).to(h.dtype)
                agg = torch.zeros((m_nodes, nh, hd), dtype=h.dtype, device=h.device)
                agg.scatter_add_(0, dst_idx.unsqueeze(-1).expand(-1, nh, hd), weighted_v)
                msg = self.w_out(agg.view(m_nodes, h_dim))
            else:
                msg = torch.zeros_like(h)

            gate = torch.sigmoid(self.gate_proj(torch.cat([h, msg], dim=-1)))
            h_out = self.norm1(h + self.drop(gate * F.gelu(msg)))
            if self.use_ffn:
                h_out = self.norm2(h_out + self.drop(self.ffn(h_out)))
            return h_out

    class RelGATv2Reranker(nn.Module):  # type: ignore[misc]
        """Typed directed candidate-conditioned Relational GATv2 residual bug localizer."""

        def __init__(self, cfg: GNNConfig) -> None:
            super().__init__()
            self.config = cfg
            h = cfg.hidden_dim

            # A. File candidate feature encoder (40 -> H).
            self.file_encoder = nn.Sequential(
                nn.Linear(cfg.input_dim, h),
                nn.LayerNorm(h),
                nn.GELU(),
                nn.Dropout(cfg.dropout),
                nn.Linear(h, h),
                nn.LayerNorm(h),
                nn.GELU(),
            )
            # B. Context & structural node encoder (6 NodeKinds + 4 non-label topology attrs).
            self.node_kind_emb = nn.Embedding(cfg.num_node_kinds, h)
            self.struct_encoder = nn.Sequential(
                nn.Linear(cfg.struct_dim, h),
                nn.LayerNorm(h),
                nn.GELU(),
                nn.Linear(h, h),
                nn.LayerNorm(h),
            )
            # C. Shared 18-relation directional embedding table (forward 0..8 distinct from 9..17).
            self.rel_emb = nn.Embedding(cfg.num_relations, h)
            # D. Sparse typed GATv2 layers.
            self.layers = nn.ModuleList([SparseRelGATv2Layer(cfg) for _ in range(cfg.num_layers)])
            # E. Candidate-only scoring head + learnable residual gate.
            head_in = 3 * h + 2  # [cand_emb, graph_emb, graph_emb - cand_emb, base, in_graph]
            self.score_head = nn.Sequential(
                nn.Linear(head_in, h),
                nn.LayerNorm(h),
                nn.GELU(),
                nn.Dropout(cfg.dropout),
                nn.Linear(h, 1),
            )
            self.gate_head = nn.Linear(head_in, 1)
            ratio = max(1e-4, min(1.0 - 1e-4, cfg.initial_eta / cfg.max_residual))
            self.eta_raw = nn.Parameter(torch.tensor(math.log(ratio / (1.0 - ratio))))

        def forward(
            self,
            batch: dict[str, Any],
            *,
            disable_graph: bool = False,
            return_details: bool = False,
        ) -> Any:
            cand_x = batch["cand_features"]  # (C, 40)
            base = batch["cand_base_scores"]  # (C,)
            anchors = batch["cand_is_direct_anchor"]  # (C,)
            cand_to_node = batch["cand_to_node"]  # (C,)
            node_kinds = batch["node_kinds"]  # (M,)
            node_to_cand = batch["node_to_cand"]  # (M,)
            node_struct = batch["node_struct_feats"]  # (M, 4)
            edge_src = batch["edge_src"]  # (E,)
            edge_dst = batch["edge_dst"]  # (E,)
            edge_rel = batch["edge_rel"]  # (E,)
            edge_conf = batch["edge_conf"]  # (E,)

            cand_emb = self.file_encoder(cand_x)  # (C, H)
            n_cands = cand_emb.shape[0]
            n_nodes = node_kinds.shape[0]
            h_dim = cand_emb.shape[1]

            if n_nodes > 0 and self.config.enable_message_passing and not disable_graph:
                # Base representation for ALL nodes (file & context) using only legitimate info.
                h_node = self.node_kind_emb(node_kinds) + self.struct_encoder(node_struct)
                # Inject candidate 40-feature embeddings STRICTLY into mapped file nodes only!
                valid_n = node_to_cand >= 0
                if bool(valid_n.any().item()):
                    mapped_nodes = torch.nonzero(valid_n, as_tuple=False).squeeze(-1)
                    mapped_cands = node_to_cand[mapped_nodes]
                    h_node = h_node.clone()
                    h_node[mapped_nodes] = h_node[mapped_nodes] + cand_emb[mapped_cands].to(
                        h_node.dtype
                    )
                rel_table = self.rel_emb.weight
                for layer in self.layers:
                    h_node = layer(h_node, edge_src, edge_dst, edge_rel, edge_conf, rel_table)

                # Gather refined graph embeddings back onto eligible candidate files ONLY.
                in_graph = (cand_to_node >= 0).to(cand_emb.dtype)
                graph_emb = torch.zeros(
                    (n_cands, h_dim), dtype=cand_emb.dtype, device=cand_emb.device
                )
                valid_c = cand_to_node >= 0
                if bool(valid_c.any().item()):
                    c_idx = torch.nonzero(valid_c, as_tuple=False).squeeze(-1)
                    graph_emb[c_idx] = h_node[cand_to_node[c_idx]].to(cand_emb.dtype)
            else:
                in_graph = torch.zeros((n_cands,), dtype=cand_emb.dtype, device=cand_emb.device)
                graph_emb = torch.zeros(
                    (n_cands, h_dim), dtype=cand_emb.dtype, device=cand_emb.device
                )

            s_in = torch.cat(
                [
                    cand_emb,
                    graph_emb,
                    graph_emb - cand_emb,
                    base.to(cand_emb.dtype).unsqueeze(-1),
                    in_graph.unsqueeze(-1),
                ],
                dim=-1,
            )
            delta = self.score_head(s_in).squeeze(-1)
            gate = torch.sigmoid(self.gate_head(s_in).squeeze(-1))
            scores, residual = _apply_residual_combination(
                torch,
                base,
                anchors,
                delta,
                gate,
                self.eta_raw,
                max_residual=self.config.max_residual,
                anchor_safe_max_residual=self.config.anchor_safe_max_residual,
                protect_direct_anchors=self.config.protect_direct_anchors,
            )
            if return_details:
                return scores, {
                    "residual": residual,
                    "gate": gate,
                    "delta": delta,
                    "in_graph": in_graph,
                }
            return scores

    # Quick sanity check: FILE kind enum is 1 (unused guard keeps import explicit).
    _ = NodeKind.FILE
    return RelGATv2Reranker(config)
