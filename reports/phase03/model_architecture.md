# OntoGraph Phase 3D–3F — Model Architecture & Tensor Contracts

> **Notice:** No CUDA GPU is present locally (`COLAB_GPU_RUNTIME_NOT_YET_VERIFIED`). All trainable parameter counts, shapes, gradients, permutation consistency, checkpoint recovery, and pickle-free CPU reload parity were verified on CPU (`torch 2.16.0+cpu`, `lightgbm 4.7.0`, `safetensors 0.8.0`). Full-scale training happens on Google Colab (CPU for LightGBM, NVIDIA T4 GPU for GNN).

## 1. End-to-End Shared Pipeline

```mermaid
flowchart LR
    S["Phase 3C Release Shards\n(607 .tar.gz, SHA256SUMS)"] --> V["verify_release_checksums\n+ safe tar reader"]
    V --> C["CSR-Packed Cache\n(451.8 MB .npy, mmap)"]
    C --> L["LightGBM (Arm C)\nRaw features-v1 (40)\nQuery-grouped LambdaMART"]
    C --> P["FeaturePreprocessor\n(fit on train ONLY;\nslots 16-21, 39 = 0)"]
    P --> B["Disconnected Graph Batch\n(node/edge offsets,\n0 cross-case edges)"]
    B --> G["RelGATv2Reranker\nCompact 126K (Arm E)\nPrimary 1.07M (Arm F)"]
    B --> M["FeatureOnlyMLP\n529K Control (Arm D)"]
    G --> R["Residual Score:\nbase + eta * gate * tanh(delta)"]
    M --> R
```

## 2. Exact Frozen Data & Ontology Contracts

| Contract | Value |
| --- | --- |
| Feature Schema | `features-v1`, `(N, 40)` `float32`, digest `1347d8e6ea62edae0af02394c5b8e55cfff2b26488c85db3ce6ce3fb95552bb2` |
| Active / Disabled Slots | `33` active slots; `7` disabled slots `(16, 17, 18, 19, 20, 21, 39)` forced `0.0` |
| Ontology Hash | `9e4fbd6ff8a04394a55fc75d82e427ba8aed631e9998970db72043affbed1ebc` |
| Persistent Node Kinds (`6`) | `PACKAGE (0)`, `FILE (1)`, `SYMBOL (2)`, `ROUTE (3)`, `DATA_ENTITY (4)`, `UNRESOLVED (5)` |
| Directional Relations (`18`) | Forward `0–8` (`CONTAINS`, `IMPORTS`, `CALLS`, `INHERITS`, `UI_LINK`, `HTTP_LINK`, `ACCESSES_DATA`, `TESTS`, `CO_CHANGE`); Reverse `9–17` (`family + 9`) |
| Disabled Relations | `CO_CHANGE (8)`, `REV_CO_CHANGE (17)` (not present in v1 graphs) |
| Graph Caps | `MAX_PROJECTION_NODES=512`, `MAX_PROJECTION_EDGES=8192` |
| Packed Cache Size | `451,797,645` bytes (`15,178` cases, `1,504,762` candidates, `3,514,960` nodes, `11,767,462` edges) |
| Held-Out Test Split | Strictly blocked by `validate_split_allowed()` (`test_split_included=False`) |

## 3. Exact `C1` Baseline Score Contract (Critical Discovery)

On real Phase 3C validation (`n=1,955`, `4` failures as misses):
- Naive `2.0 * slot8 + 0.25 * slot13 + slot0 + 0.05 * slot1` scored **`nDCG@10 = 0.5296`**, **`MRR = 0.5576`**, **`Hit@1 = 0.4092`** (`-0.0266` below real `C1`, because `C1` uses RRF in `ordinary_nl`/`vague` regimes).
- Production-aligned `compute_c1_baseline_score(features)`:
  ```text
  base_score[i] = 2.0 * is_direct_anchor[i] + 1.0 / (1.0 + 0.1 * c1_rank[i])
  ```
  where `c1_rank[i] = i + 1` is Phase 2's deterministic pre-label candidate order.
- Verified exact parity with saved Phase 3C `C1` validation metrics:
  **`nDCG@10 = 0.5562`, `MRR = 0.5834`, `Hit@1 = 0.4399`, `Hit@5 = 0.7693`, `Hit@10 = 0.8588`**.
- Direct anchors (`slot 8 == 1`) sit in a `+2.0` band strictly above every non-anchor (`max <= 0.909`).

## 4. `RelGATv2Reranker` Components & Parameter Counts

Implemented in pure PyTorch sparse edge ops (`scatter_reduce_(reduce="amax")` + `scatter_add_`) with **forced FP32** dynamic attention logits and segmented softmax for NVIDIA T4 FP16 AMP stability and zero `torch-scatter`/`torch-sparse` C++ wheel fragility.

### Components
1. **File Feature Encoder (`40 -> H`):** `Linear(40, H) -> LayerNorm -> GELU -> Dropout -> Linear(H, H) -> LayerNorm -> GELU`.
2. **Context & Structural Node Encoder:** `Embedding(6, H)` (`NodeKind`) + `Linear(4, H) -> LayerNorm -> GELU -> Linear(H, H) -> LayerNorm` over 4 purely structural non-label graph attributes: `[is_file_node, log1p(in_deg)/log1p(64), log1p(out_deg)/log1p(64), is_isolated]`.
   - Candidate 40-feature embeddings are added **strictly** into mapped file nodes (`node_to_cand[m] >= 0`). Context nodes (`file_mask == 0`) never receive candidate feature rows.
3. **Relation Encoder:** Shared `Embedding(18, H)` distinguishing all 9 forward IDs from their 9 reverse IDs, projected per layer by `rel_k_proj` and `rel_v_proj` (avoids replicating `18×` dense matrices).
4. **Sparse Typed GATv2 Block (`L` layers, `4` heads):**
   - `z_e = LeakyReLU(W_q(h)[dst] + W_k(h)[src] + rel_k_proj(rel_emb[rel]), 0.2)`
   - `logit_e = sum(z_e * a_h) + conf_weight * log(clamp(edge_conf, 1e-3, 1.0))` *(optional, ablatable)*
   - FP32 segmented softmax grouped by `(dst, head)` — strictly NaN-free for isolated nodes and `0`-edge graphs
   - Gated residual message update + `LayerNorm` + `2H` GELU FFN + `LayerNorm`
5. **Candidate-Only Residual Scoring Head:**
   - Gathers `h_graph` onto candidate files (`zeros` when truncated outside `512`-node cap).
   - Input `[cand_emb, h_graph, h_graph - cand_emb, base_score, in_graph]` (`3H + 2`) → `delta` + sigmoid `gate`.
   - `final_score = base_score + eta * gate * tanh(delta)` (initial `eta = 0.25`, `max_residual = 1.5`, anchor-protected cap `±0.9` when `protect_direct_anchors=True`).

### Exact Verified Parameter Counts

| Variant | Hidden `H` | Layers `L` | Heads | Trainable Params | `.npz` Size | Target Range |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `compact` (Arm E) | `64` | `2` | `4` | **`126,151`** | `511.6 KB` | `~125K` |
| `primary` (Arm F) | `160` | `3` | `4` | **`1,070,088`** | `4.11 MB` | `900K–1.1M` |
| `mlp_control` (Arm D) | `192` | `3` | — | **`528,964`** | `2.03 MB` | Feature-only residual control |

Per-module breakdown (`primary`, `1,070,088` total): `file_encoder=32,960`, `node_kind_emb=960`, `struct_encoder=27,200`, `rel_emb=2,880`, `layers=927,843`, `score_head=77,761`, `gate_head=483`, `eta_raw=1`.

## 5. Ranking Loss & Preprocessing

- **Loss (`src/ontograph/training/losses.py`):** Per-query normalized **multi-positive listwise cross-entropy** (`w=1.0`, uniform over gold files) + **hard-negative pairwise softplus margin** (`w=0.2`, `margin=0.2`, top `16` hard negatives) + **L2 residual regularization** (`w=0.005`) + optional zero-positive abstention (`w=0.0` default). Zero-positive queries (`319` across train/val) are cleanly skipped from positive-dependent loss terms and kept in evaluation.
- **Preprocessing (`src/ontograph/training/features.py`):** LightGBM uses raw unscaled features (`identity`). GNN & MLP fit `mean`/`std` strictly on `train` candidate rows (`1,360,688` rows) over active non-binary slots only, leaving binary flags unmodified and disabled slots `(16–21, 39)` strictly `0.0`, clipped to `[-6.0, 6.0]`.
- **Deployment safety:** Weights export as pickle-free `.npz` (`allow_pickle=False`) and `.safetensors`, with verified `0.00e+00` max abs diff on CPU reload.
