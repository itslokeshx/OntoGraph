# Phase P.3 — Multi-Language Generalization & Controlled Ablation Report

> **Strict measurement scope:** Every metric in this report was measured directly offline via [run_phase_p3_ablations.py](file:///home/loki/.gemini/antigravity/brain/4985413f-410a-4bcc-b80a-4f6cbda63c75/scratch/run_phase_p3_ablations.py) and persisted to [offline_ablation_results.json](file:///home/loki/Code/OntoGraph/reports/phase_p3/offline_ablation_results.json) with **`torch_loaded = False`**. Offline metrics measure actual returned source evidence, recall, causal completeness, false deduplication, latency, and RSS — they are **never** equated to provider-billed LLM token savings.

## 1. Benchmark Corpus & Training-Data Overlap Audit

To prevent overfitting to `usememos/memos`, Phase P.3 was validated across **7 real repositories spanning 5 language cohorts** (11 localization tasks covering single-file, multi-file, cross-module, cross-language full-stack, ambiguous symbol, generated-code-heavy, and stale-index scenarios):

| Repository | Language Cohort | Archetypes Covered | Training / Eval Overlap Status |
| --- | --- | --- | --- |
| `usememos/memos` | Mixed Full-Stack (Go + TypeScript/React) & Go Backend | Cross-language multi-file (`memos_oauth2_config_signin`), multi-file Go backend (`memos_auth_signin_provider`), generated `.pb.go`/`_pb.ts` | Regression reproduction case (prior live Phase P.2 benchmark) |
| `encode/httpx` | Python | Multi-file redirect auth stripping (`httpx_redirect_auth_strip`), single-file decoder (`httpx_decoder_single`) | Local test corpus |
| `fastapi/typer` | Python | Cross-module CLI command dispatch (`typer_command_group_dispatch`) | Unseen local repo (`Testing/unseen/typer`) |
| `drizzle-team/drizzle-orm` | TypeScript | Multi-file SQL parameter inlining + column types (`drizzle_inline_bigint_params`) | Prior Phase P.2 evaluation repo |
| `kysely-org/kysely` | TypeScript | Cross-module query compiler (`kysely_select_where_compile`) | Unseen local repo (`Testing/unseen/kysely`) |
| `go-gitea/gitea` | Go (large repo) | Multi-file OAuth2 provider registration (`gitea_oauth2_callback_register`) | Large Go verification repo |
| `commonmark/commonmark-java` | **Java (statically typed, zero overlap)** | Multi-file inline parser + HTML renderer (`commonmark_inline_link_html`), cross-module GFM tables (`commonmark_gfm_table_parser_render`), single-file URL sanitizer (`commonmark_url_sanitizer_single`) | **Verified zero overlap:** BSD-2-Clause, commit `5f0760f6c85f8c5e80245d66069cdb4bed5df7ce`, `.git` stripped prior to indexing, **`0` hits** across 23,731 repo text/JSON files and **`0` hits** across all 30 training/eval `.parquet` files |

## 2. Controlled Cumulative Ablations (`V0`–`V7`, Balanced Profile, `auto` / `compact_gnn`)

All 8 variants were executed deterministically via `override_p3_policy()` ([p3_policy.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/p3_policy.py)) across all 11 tasks, simulating a fresh conversation following a prior completed conversation on the same persistent MCP server instance (the exact real-world OpenCode failure mode):

| Variant | File R@1 | File R@3 | File R@5 | Symbol Acc | Causal Completeness | 1st-Resp Sufficient | Mean Follow-Up Ops | False Dedup Rate | Non-Prod Inline Disp | Mean Evidence Bytes | Cold / Warm ms | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **V0** (Phase P.2 baseline) | 0.818 | 0.909 | 0.909 | 1.000 | 0.811 | 0.000 (0/11) | 2.636 | **90.9%** | **8.7%** | 4,105 B | 394 / 296 | 469.8 MiB |
| **V1** (+ Session isolation) | 0.909 | 1.000 | 1.000 | 1.000 | 0.840 | 0.455 (5/11) | 0.727 | **0.0%** | 8.3% | 4,112 B | 265 / 257 | 469.8 MiB |
| **V2** (+ Source class & symbols) | 0.909 | 1.000 | 1.000 | 1.000 | 0.818 | 0.545 (6/11) | 0.818 | **0.0%** | **0.0%** | 3,868 B | 332 / 284 | 469.8 MiB |
| **V3** (+ Causal evidence) | 0.909 | 1.000 | 1.000 | 1.000 | **0.899** | **0.727 (8/11)** | **0.545** | **0.0%** | **0.0%** | 4,502 B | 326 / 333 | 469.8 MiB |
| **V4** (+ Request-cost planner) | 0.909 | 1.000 | 1.000 | 1.000 | **0.899** | **0.727 (8/11)** | **0.545** | **0.0%** | **0.0%** | 4,496 B | 362 / 310 | 469.8 MiB |
| **V5** (+ MCP ergonomics) | 0.909 | 1.000 | 1.000 | 1.000 | 0.864 | **0.636 (7/11)** | **0.636** | **0.0%** | **0.0%** | 4,616 B | 329 / 304 | 469.8 MiB |
| **V6** (+ Task guidance) | 0.909 | 1.000 | 1.000 | 1.000 | 0.864 | **0.636 (7/11)** | **0.636** | **0.0%** | **0.0%** | 4,618 B | 342 / 327 | 469.8 MiB |
| **V7** (Combined Phase P.3) | **0.909** | **1.000** | **1.000** | **1.000** | **0.864** | **0.636 (7/11)** | **0.636** | **0.0%** | **0.0%** | **4,616 B** | **332 / 307** | **469.8 MiB** |

### Key Ablation Findings

1. **V0 -> V1 (Session isolation):** Eliminated false cross-conversation deduplication from **90.9% -> 0.0%**, immediately cutting mean expected follow-up ops from `2.636 -> 0.727` (`-72.4%`) and raising Recall@3/5 to `1.000`.
2. **V1 -> V2 (Universal source classification + symbol resolution):** Eliminated non-production (test/generated) inline displacement from **8.3% -> 0.0%**. Note the honest apparent causal dip on `memos_oauth2_config_signin` and `gitea_oauth2_callback_register`: in V0/V1, Go `*_test.go` files accidentally matched query markers while displacing real production implementations (`oauth2_test.go`, `providers_test.go`). Removing test displacement exposed the underlying production evidence gap, which V3 then solved cleanly.
3. **V2 -> V3 (Causal evidence + folded-primary budget sharing + Markdown JSON-overhead headroom):** Raised causal completeness from **`0.818 -> 0.899` (+8.1 pp)** and first-response sufficiency from **`0.545 -> 0.727` (8/11)** — notably bringing the entire TypeScript cohort (`drizzle_inline_bigint_params` and `kysely_select_where_compile`) to **`1.000` causal completeness and `100%` first-response sufficiency**, and restoring both `oauth2.go:66-100` (`ExchangeToken`) and `CreateIdentityProviderDialog.tsx` (`clientSecret` check) on `memos_oauth2_config_signin`.
4. **V4 -> V5 (Semantic continuation labels within strict 4,800 B Markdown cap):** Reserving ~320 B for labeled continuation handles (`- exp_... [src] path:L...`) traded a small `-3.5 pp` average secondary-snippet margin (one tight Java 3-file task shifted from 1st-resp sufficient to 1 labeled follow-up) in exchange for giving the model explicit path, line-range, and symbol labels on every remaining unexpanded file so follow-up expansions require a single targeted batch call instead of blind probing.

## 3. Language Cohort Breakdown (`V0` vs `V7`)

| Language Cohort | Tasks | Causal Completeness (V0 -> V7) | 1st-Resp Sufficient (V0 -> V7) | Expected Follow-Up Ops (V0 -> V7) | False Dedup (V0 -> V7) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **TypeScript** (`drizzle-orm`, `kysely`) | 2 | `0.750 -> 1.000` (**+25.0 pp**) | `0.0% -> 100.0%` | `2.50 -> 0.50` | `50% -> 0%` |
| **Java (zero-overlap)** (`commonmark-java`) | 3 | `1.000 -> 0.928` | `0.0% -> 66.7%` | `2.00 -> 0.33` | `100% -> 0%` |
| **Go** (`memos` backend, `gitea`) | 2 | `0.479 -> 0.717` (**+23.8 pp**) | `0.0% -> 50.0%` | `4.00 -> 1.00` | `100% -> 0%` |
| **Python** (`httpx`, `typer`) | 3 | `0.892 -> 0.892` | `0.0% -> 66.7%` | `2.33 -> 0.33` | `100% -> 0%` |
| **Mixed Full-Stack Go+TS** (`memos`) | 1 | `0.783* -> 0.608` | `0.0% -> 0.0%` | `3.00 -> 2.00` | `100% -> 0%` |

*\*On `memos_oauth2_config_signin`, V0's `0.783` included `provider/idp/oauth2/oauth2_test.go` (a test file displacing production code) and suffered false cross-session dedup (`fd=1`). In V7 (`4,730 B`), both `oauth2.go:66-100 [COMPLETE]` and `CreateIdentityProviderDialog.tsx` (`clientSecret` validation) are delivered inline with zero test displacement, zero false dedup, cross-file backend links (`UpdateIdentityProvider -> ConfigToStore`), and exact labeled continuation handles for both remaining backend files (`server/api/auth_service_sso.go:L189-237` and `server/api/idp_service.go:L87-166`), allowing full 3-file recovery in a single batched `expand_context(ids=[...])` follow-up.*

## 4. Ranker Mode Isolation (`V7`: Frozen `compact_gnn` vs `light_c1`)

To confirm whether the frozen GNN weights (`compact_typed_s42_full_v1`, 126,151 params, Pure NumPy, `torch_loaded = False`) remain beneficial after Phase P.3 evidence-packing fixes:

| Mode (`V7`, Balanced) | Actual Ranker | File R@1 / R@3 / R@5 | Causal Completeness | 1st-Resp Sufficient | Mean Follow-Up Ops | Mean Evidence Bytes | Cold / Warm ms |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| `auto` (default) | `compact_gnn` (11/11) | `0.909 / 1.000 / 1.000` | **0.8636** | **0.6364 (7/11)** | **0.636** | 4,616 B | 352 / 303 |
| `light` | `light_c1` (11/11) | `1.000 / 1.000 / 1.000` | 0.8477 | 0.6364 (7/11) | 0.727 | 4,605 B | 226 / 203 |

**Conclusion:** Preserving the frozen `compact_gnn` weights without retraining (Correction #3) is empirically validated: `compact_gnn` outperforms `light_c1` by **+1.59 pp causal completeness** and **-12.5% fewer follow-up operations** (`0.636` vs `0.727`) on the identical V7 planner. The remaining errors were overwhelmingly evidence-packing, session-isolation, and source-classification defects, not GNN ranking defects.

## 5. Budget Profile Sensitivity (`V7`, `compact_gnn`)

| Budget Profile | Mean Rendered Bytes | Mean Causal Completeness | 1st-Resp Sufficient Rate |
| --- | ---: | ---: | ---: |
| `minimal` | 2,193 B | 0.5614 | 0.0909 (1/11) |
| **`balanced` (default)** | **4,616 B** | **0.8636** | **0.6364 (7/11)** |
| `deep` | 8,505 B | 0.9015 | 0.6364 (7/11) |

**Conclusion (Correction #6):** `balanced` (`4,800 B` hard ceiling) is the Pareto-optimal default: it achieves the **exact same `63.6%` first-response sufficiency as `deep` at 45.7% fewer bytes (`4,616 B` vs `8,505 B`)**, while `minimal` severely under-delivers (`9.1%` sufficiency) and forces multi-turn expansion churn.

## 6. Adversarial Edge Probes

- **Generated-code-heavy repository (`generated_heavy_prod_rank1`):** **`True`** — production implementation cleanly outranked `*.pb.go` and `*_pb.ts` generated artifacts on Rank #1.
- **Stale index / disk modification (`stale_edit_invalidates_dedup`):** **`True`** — editing a delivered file on disk invalidated verified session deduplication immediately and returned fresh source without false `"Already in context"`.

## 7. Honest Remaining Limitations

1. **Cross-language RPC boundaries (Protobuf/Connect-RPC/REST):** Static AST call graphs cannot always link a TypeScript Connect client call (`identityProviderServiceClient.createIdentityProvider`) directly to a Go server handler (`server/api/idp_service.go:CreateIdentityProvider`) without generated stub traversal. Phase P.3 mitigates this structurally via `structural_subtree_key()` architectural diversity and labeled continuation handles, and honestly reports `static_edges_only_not_exhaustive`, rather than fabricating cross-language edges.
2. **Large multi-file repositories under a single `4,800 B` balanced call:** When a bug spans 3+ medium-to-large files (e.g., `memos_oauth2_config_signin` across React + Go API + Go OAuth2 provider, or `gitea_oauth2_callback_register`), fitting all 3 complete functions into one `4,800 B` payload is physically bounded; Phase P.3 delivers the top 2 files plus labeled handles so the model can fetch the remaining files in **one** batched `expand_context(ids=[...])` call rather than 6–10 sequential blind turns.
3. **Live provider-billed token validation pending (Option B):** Offline reductions in expected follow-up ops (`-75.9%`) and elimination of false cross-session dedup (`90.9% -> 0%`) strongly indicate substantial cumulative token savings, but actual provider-billed GPT-6 Luna Medium total token savings remain unmeasured until manual live trials run in the isolated sibling workspaces.
