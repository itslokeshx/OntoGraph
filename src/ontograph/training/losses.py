"""Numerically stable FP32 multi-positive listwise & hard-negative pairwise ranking losses."""

from __future__ import annotations

from typing import Any


def compute_ranking_loss(
    scores: Any,
    labels: Any,
    cand_offsets: Any,
    base_scores: Any | None = None,
    *,
    sample_weights: Any | None = None,
    w_listwise: float = 1.0,
    w_pairwise: float = 0.2,
    w_residual_reg: float = 0.0,
    w_no_answer: float = 0.0,
    pairwise_margin: float = 0.2,
    top_k_hard_negatives: int = 16,
    eps: float = 1e-8,
) -> tuple[Any, dict[str, float]]:
    """Compute query-normalized ranking loss strictly within each independent issue group.

    Forces FP32 reductions inside log-softmax and softplus margins for T4 FP16 AMP stability.
    Zero-positive queries are skipped cleanly from positive-dependent loss terms without
    fabricating labels or producing NaN/Inf.
    """
    import torch
    import torch.nn.functional as F

    scores_f32 = scores.float()
    labels_f32 = labels.float()
    offsets_list = cand_offsets.tolist()
    num_queries = max(0, len(offsets_list) - 1)
    device = scores_f32.device

    list_losses: list[Any] = []
    pair_losses: list[Any] = []
    q_weights: list[Any] = []
    no_ans_losses: list[Any] = []
    valid_q = 0
    zero_pos_q = 0

    for q in range(num_queries):
        c0 = int(offsets_list[q])
        c1 = int(offsets_list[q + 1])
        if c1 - c0 <= 0:
            zero_pos_q += 1
            continue
        sq = scores_f32[c0:c1]
        yq = labels_f32[c0:c1]
        pos_count = float(yq.sum().item())
        w_q = (
            sample_weights[q].float()
            if sample_weights is not None
            else torch.tensor(1.0, device=device)
        )

        if pos_count <= 0.0:
            zero_pos_q += 1
            if w_no_answer > 0.0:
                # Optional auxiliary abstention pressure on zero-positive queries only.
                no_ans_losses.append(torch.mean(F.softplus(sq)) * w_q)
            continue

        if c1 - c0 < 2:
            # Single candidate cannot form a ranking comparison.
            continue

        valid_q += 1
        q_weights.append(w_q)

        # Multi-positive listwise cross-entropy over uniform target distribution of gold files.
        p_pos = yq / yq.sum().clamp_min(eps)
        log_probs = F.log_softmax(sq, dim=0)
        list_losses.append(-(p_pos * log_probs).sum() * w_q)

        # Hard-negative pairwise softplus margin (bounded O(|pos| * K_hard), never O(N^2)).
        if w_pairwise > 0.0:
            pos_idx = torch.nonzero(yq > 0.5, as_tuple=False).squeeze(-1)
            neg_idx = torch.nonzero(yq <= 0.5, as_tuple=False).squeeze(-1)
            if pos_idx.numel() > 0 and neg_idx.numel() > 0:
                if neg_idx.numel() > top_k_hard_negatives:
                    rank_src = (
                        base_scores[c0:c1].float().detach()
                        if base_scores is not None
                        else sq.detach()
                    )
                    neg_scores_sel = rank_src[neg_idx]
                    _, top_local = torch.topk(neg_scores_sel, k=top_k_hard_negatives, largest=True)
                    neg_idx = neg_idx[top_local]
                s_pos = sq[pos_idx].unsqueeze(1)  # (P, 1)
                s_neg = sq[neg_idx].unsqueeze(0)  # (1, K)
                diff = s_pos - s_neg - float(pairwise_margin)
                pair_losses.append(F.softplus(-diff).mean() * w_q)

    zero_t = scores_f32.sum() * 0.0
    if list_losses:
        w_sum = torch.stack(q_weights).sum().clamp_min(eps)
        loss_list = torch.stack(list_losses).sum() / w_sum
    else:
        loss_list = zero_t

    # Mean over valid queries that had both positives and negatives.
    loss_pair = torch.stack(pair_losses).mean() if pair_losses else zero_t

    if w_residual_reg > 0.0 and base_scores is not None and scores_f32.numel() > 0:
        residual = scores_f32 - base_scores.float()
        loss_res = torch.mean(residual * residual)
    else:
        loss_res = zero_t

    loss_no_ans = torch.stack(no_ans_losses).mean() if no_ans_losses else zero_t

    total = (
        float(w_listwise) * loss_list
        + float(w_pairwise) * loss_pair
        + float(w_residual_reg) * loss_res
        + float(w_no_answer) * loss_no_ans
    )
    stats = {
        "total_loss": float(total.detach().item()),
        "loss_listwise": float(loss_list.detach().item()),
        "loss_pairwise": float(loss_pair.detach().item()),
        "loss_residual_reg": float(loss_res.detach().item()),
        "loss_no_answer": float(loss_no_ans.detach().item()),
        "num_valid_queries": float(valid_q),
        "num_zero_pos_queries": float(zero_pos_q),
    }
    return total, stats
