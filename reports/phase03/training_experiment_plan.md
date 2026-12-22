# OntoGraph Phase 3D–3F — Training Experiment Plan & Acceptance Policy

## 1. Frozen Validation Reference Baselines (Reproduced Exactly)

| Arm | Scope | Any-Gold | All-Gold | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR | nDCG@10 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **A: Weighted BM25** | Succeeded (`1,951`) | `0.9800` | `0.8913` | `0.4408` | `0.6776` | `0.7719` | `0.8596` | `0.5845` | `0.5568` |
| **A: Weighted BM25** | E2E (`1,955`) | `0.9780` | `0.8895` | `0.4399` | `0.6762` | `0.7703` | `0.8578` | `0.5833` | `0.5557` |
| **B: Graph-Assisted (`C1`)** | Succeeded (`1,951`) | `0.9862` | `0.9216` | `0.4408` | `0.6771` | `0.7709` | `0.8606` | `0.5846` | `0.5574` |
| **B: Graph-Assisted (`C1`)** | E2E (`1,955`) | `0.9841` | `0.9197` | `0.4399` | `0.6757` | `0.7693` | `0.8588` | `0.5834` | `0.5562` |

*4 validation failures are always counted as zero-credit misses in end-to-end denominators (`1,955`).*

## 2. Controlled Experimental Arms (Identical Pools & Labels)

| Arm | Model / Setting | Config | Runtime | Purpose |
| --- | --- | --- | --- | --- |
| **A** | Frozen Weighted BM25 | Saved Phase 3C ranks | Done | Lexical baseline |
| **B** | Frozen Graph-Assisted (`C1`) | Saved Phase 3C ranks | Done | Deterministic floor + candidate pool |
| **C** | LightGBM LambdaMART | `configs/phase03/lightgbm.yaml` | Colab CPU | Classical ML baseline & fallback |
| **D** | Feature-Only Residual MLP (`529K`) | `configs/phase03/mlp_control.yaml` | Colab T4 | Neural control with zero graph edges |
| **E** | Compact Rel-GATv2 (`126K`) | `configs/phase03/gnn_compact.yaml` | Colab T4 | Capacity ablation |
| **F** | Primary Rel-GATv2 (`1.07M`) | `configs/phase03/gnn_primary.yaml` | Colab T4 | Main relational GNN candidate |
| **G** | Primary Rel-GATv2 (`disable_graph=True`) | Post-training toggle | Colab T4 | Inference-time message-passing ablation |
| **H** | Primary Rel-GATv2 (`relation_mode="homogenized"`) | Separate train run | Colab T4 | Tests whether typed edges beat untyped edges |

## 3. Execution Order & Multi-Seed Plan

1. **Smoke tests first** (`SMOKE_TEST=True`) on both notebooks before full training.
2. **Arm C (LightGBM, seed 42):** Run default config, optionally the 3-point bounded search in `lightgbm.yaml`. Do not over-tune on validation.
3. **Arm D (`mlp_control`, seed 42):** Establishes whether gains come from neural feature fusion alone.
4. **Arm E (`compact`, seed 42):** Measures throughput, memory, and baseline GNN gain.
5. **Arm F (`primary`, seed 42):** Full T4 training (`50` epochs, early stopping patience `8`, primary metric `ndcg@10`, tie-break `mrr > hit@1 > -val_loss`).
6. **Arm G (inference ablation on Arm F checkpoint):** Measures graph message-passing drop immediately.
7. **Arm H (`primary`, `RELATION_MODE="homogenized"`, seed 42):** Optional controlled relation-typing test.
8. **Multi-seed confirmation (seeds `43`, `44`):** Run only for the winning configuration(s); report mean & variance.

## 4. Generalization Slices & Statistical Uncertainty

All evaluations compute paired **repository-family-clustered bootstrap 95% CIs** (`n_resamples=2000`) and slice reports over: language, frontend/backend frameworks & databases (with `low_sample_warning` when `n < 20`), cross-stack vs single-stack, multi-file vs single-file, query regime, direct-anchor presence, repo role, verification tier, statement origin, graph density, and candidate pool size.

## 5. Honest Model Acceptance Policy (Gate G3 Preview)

- Compare every learned model against **Arms A, B, C, D, E** on identical validation pools.
- Reject any model that degrades verified direct-anchor hits substantially for marginal aggregate gains.
- Promote **Primary `C3` GNN** only if paired clustered 95% CI shows reliable improvement over **LightGBM (`C4`)**, **MLP (`D`)**, and **graph-disabled / homogenized ablations (`G`/`H`)** at acceptable CPU inference cost.
- If LightGBM wins → ship LightGBM. If Compact GNN wins → ship Compact GNN. If none reliably beat BM25/`C1` → retain `C1` and diagnose error slices.
- **Held-out `1,892` test split** stays sealed until final architecture, preprocessing, and checkpoint selection are frozen.
