# Phase P — Unseen Held-Out Bug Generalization Plan (P.18)

## 1. Purpose & Anti-Overfitting Separation

Because Drizzle ORM tasks `T1` (`parsePgArray`) and `T2` (`inlineParams` / `escapeString`) served as diagnostic traces during Phase P root-cause analysis, **Drizzle ORM results cannot independently prove generalization**. This document defines a separate, frozen, multi-language, multi-scale **Held-Out Generalization Suite (Stage 2)** to be executed **only after explicit user quota approval**.

- **Live trials executed on this held-out suite so far:** **0** (per P.18 quota gate).
- **Threshold tuning isolation:** All Phase P design choices and constants were locked **before** curating or executing any held-out repo bugs; held-out acceptance patches remain sealed from the optimization process.

---

## 2. Training, Validation & Evaluation Exposure Audit

All candidate repositories were audited against OntoGraph's local datasets and manifests (`Corpus/OntoGraph-20K-v1.0/*.parquet`, `Corpus/OntoGraph-20K-v1.1/*.parquet`, `data/phase03/eligibility/eligible_cases.jsonl`, `Corpus/archive/filtered/fullstack_rejections.jsonl`, `benchmarks/` exclusions, and `reports/phase01–09/`).

| Repository | Scale | Primary Languages | OntoGraph-20K v1.0/v1.1 Train/Val/Test | Owner Overlap | Prior OntoGraph Eval | Audit Status | Host Runnable Today? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **`marimo-team/marimo`** | Small–Medium | Python + TypeScript | `0` (`eligible_cases.jsonl` / `fullstack_rejections.jsonl`) | `0` | None | `PARTIAL_JSONL_VERIFIED` (parquet re-check required before live run) | Yes (Python 3.12 + Node v26) |
| **`vitest-dev/vitest`** | Medium | TypeScript | **`0` across all 8 parquets** (verified in `stage01-gitea/training_overlap_audit.json`) | **`0`** | None | **`VERIFIED_ZERO_OVERLAP`** | Yes (Node v26 + pnpm) |
| **`mermaid-js/mermaid`** | Medium | TypeScript | **`0` across all 8 parquets** (verified in `stage01-gitea/training_overlap_audit.json`) | **`0`** | None | **`VERIFIED_ZERO_OVERLAP`** | Yes (Node v26 + pnpm) |
| **`streamlit/streamlit`** | Medium–Large | Python + TypeScript/React | **`0` across all 8 parquets** (verified in `stage01-gitea/training_overlap_audit.json`) | **`0`** | None | **`VERIFIED_ZERO_OVERLAP`** | Yes (Python 3.12 + Node v26) |
| **`pocketbase/pocketbase`** | Medium | Go + JavaScript | **`0` across all 8 parquets** (verified in `stage01-gitea/training_overlap_audit.json`) | **`0`** | None | **`VERIFIED_ZERO_OVERLAP`** | Requires Go toolchain |
| **`zed-industries/zed`** | Large | Rust | `0` (`eligible_cases.jsonl` / `fullstack_rejections.jsonl`) | `0` | None | `PARTIAL_JSONL_VERIFIED` (parquet re-check + Rust toolchain required) | Requires Rust toolchain |

### Explicitly Excluded Repositories (Audit Failed)
- **`encode/httpx`:** Excluded — **DIRECT_OVERLAP_TRAIN** (4 cases in OntoGraph-20K v1.1 `train.parquet` / `shard_train_0333`, 10 cases in v1.0 train, plus Phase 1 generalization/dev18 evals).
- **`go-gitea/gitea`:** Excluded — **DIRECT_OVERLAP_TRAIN** (`go-gitea__gitea-35692` in v1.0 & v1.1 `train.parquet` / `shard_train_0000`, plus upstream ancestor `gogs/gogs` in `shard_train_0506`).
- **`grafana/grafana`:** Excluded for clean generalization — direct repo rejected for AGPL-3.0, **but** 8 sibling `grafana/*` repos appear in OntoGraph-20K v1.0/v1.1 splits.
- **`honojs/hono`:** Excluded — present in `shard_train_0264`.
- **`litestar-org/litestar` & `astral-sh/uv`:** Excluded — owner overlap in `eligible_cases.jsonl` / `fullstack_rejections.jsonl`.

> **LLM Pretraining Disclosure:** All public open-source repositories above may appear in DeepSeek V4.1 Flash's own pretraining corpus. We make **zero claim** that any public repository is unseen by the LLM; the audit strictly certifies zero overlap with OntoGraph's GNN training, validation, and model-selection data.

---

## 3. Frozen Held-Out Task Archetypes (7 Tasks — Sealed Pre-Fix Protocol)

Before running Stage 2 live trials, each slot below will be pinned to a real historical pre-fix commit SHA (post-cutoff where available, or verified independent bug reproduction) with: (1) a deterministic baseline failing test, (2) an independent sealed acceptance test, (3) an existing regression suite, and (4) SHA-256 frozen prompts untouched across all arms.

| Slot | Target Repo (Verified Clean) | Bug Archetype (P.18) | Primary Stress Test |
| --- | --- | --- | --- |
| **G1** | `vitest-dev/vitest` (TS) | **Simple localized defect** | Confirms zero overhead regression when bug lives in one compact module; tests `[COMPLETE FILE]` delivery. |
| **G2** | `mermaid-js/mermaid` (TS) | **Ambiguous similarly named implementation defect** | Parser vs renderer/serializer inverse-verb disambiguation (`parse*` vs `format*`/`render*`) and `<anon>` callback avoidance. |
| **G3** | `streamlit/streamlit` (Python) | **Stack-trace-driven defect** | Validates fast stack-frame routing, line-anchor precision, and avoiding unnecessary graph sprawl. |
| **G4** | `streamlit/streamlit` (Python + TS) | **Cross-module behavioral defect** | Cross-layer Python backend + TypeScript frontend state serialization mismatch. |
| **G5** | `vitest-dev/vitest` (TS) | **Vague symptom-only defect** | No symbol names in prompt; tests Rel-GATv2 GNN + lifted PPR structural localization directly. |
| **G6** | `mermaid-js/mermaid` (TS) | **Multi-file defect requiring related implementation comparison** | Divergent behavior across multiple diagram parsers/adapters (tests submodular multi-aspect diversification). |
| **G7** | `pocketbase/pocketbase` (Go) *(or `marimo-team/marimo` Python if Go absent)* | **Terminal-heavy / multi-language defect** | Validates non-TS tree-sitter language-pack symbol selection and conservative terminal preservation on `go test` / `pytest` + `git diff`. |

---

## 4. Planned Execution Protocol (Pending Separate Quota Approval)

1. **Confirmation Matrix on Drizzle ORM (P.17, 12 additional sessions → 18 total):**
   - Complete Reps 2 and 3 (`T1: B-C-A, C-A-B`; `T2: C-A-B, A-B-C`) across Native (`A`), Published v2.1.0 (`B`), and Optimized (`C`) to establish variance intervals (`n=3` per cell) and separate provider KV-cache eviction noise from architectural deltas.
2. **Held-Out Generalization Pilot (Stage 2, 21 sessions):**
   - 7 unseen tasks (`G1–G7`) × 3 arms (`A` Native, `B` v2.1.0, `C` Optimized) × 1 counterbalanced rep (`A-B-C`, `B-C-A`, `C-A-B` rotated).
   - Identical isolation (`worktree` + `--standalone` XDG + fresh warm index copy), identical 3-way verified token accounting, and strict separation of Drizzle regression metrics from unseen generalization metrics in all published scorecards.
3. **Offline Generalization Completed in Phase P:**
   - 18 independent polyglot fixtures across **8 languages** (Python, TypeScript, JavaScript, TSX, Go, Java, Rust, C++) were already evaluated offline across `V0–V5` in [`phase_p_offline_ablations.json`](file:///home/loki/Code/OntoGraph/reports/phase_p/phase_p_offline_ablations.json) (`File Hit@1 = 1.000`, `Symbol Hit@1: 0.944 → 1.000`, `Wrong-Symbol Rate: 0.056 → 0.000`, `Terminal False Compressions: 15 → 0`).
