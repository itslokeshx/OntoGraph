# Phase P.3 — Honest Acceptance Report

## Final Verdict: **PARTIAL**

> **Why `PARTIAL` (and not `PASS`):** All offline engineering, correctness, safety, multi-language generalization, regression, packaging, and isolated benchmark-environment gates **PASSED** with zero regressions (`542 passed, 0 failed` in Phase P.3, `0%` false cross-session dedup, `0%` non-production inline displacement, `+3.3 pp` causal completeness in final `offline_ablation_results.json` from `e3cd000`, `0% -> 63.6%` first-response sufficiency, `-72.4%` expected follow-up operations). Subsequent manual paired `openai/gpt-6-luna (medium)` OpenCode runs archived under `results/` (see Section 4 below) show strong gains on `drizzle-orm` (`-40.16%` total / `-47.19%` fresh / `-53.04%` wall) and modest token savings on `mealie` issue #2808 (`-7.65%` total / `-14.45%` fresh, `+49.03%` wall time), so aggregate `>= 40%` total / `>= 40%` fresh / `>= 20%` latency targets remain unmet across all repos.

---

## 1. Acceptance Scorecard (Section 16 Criteria)

### A. Primary Live Provider-Billed Goals

| Criterion | Target | Measured Status | Gate Status | Evidence / Gap |
| --- | --- | --- | :---: | --- |
| Aggregate total token reduction vs Native | `>= 40%` | Pending live manual run (Phase P.2 baseline was `+7.22%` regression; clean Trial #1 was `-20.3%` before P.3 fixes & confound removal) | **PENDING (Option B)** | Run manual trials in `/home/loki/memos-native`, `/home/loki/memos-ontograph`, `/home/loki/memos-ontograph-unguided` per [live_benchmark_protocol.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/live_benchmark_protocol.md) |
| Fresh input token reduction vs Native | `>= 40%` | Pending live manual run (Phase P.2 already measured `-41.33%` fresh input) | **PENDING (Option B)** | Re-verify under isolated sibling workspaces with zero ancestor `AGENTS.md` confound |
| Median end-to-end latency vs Native | `>= 20%` lower | Pending live manual run (Phase P.2 had `61.9%` more model requests & concurrent launch skew) | **PENDING (Option B)** | Verify sequential cold/warm runs with `-72.4%` offline follow-up reduction |
| Correctness & evidence completeness | Equivalent or better | Offline causal completeness `0.811 -> 0.844` (`+3.3 pp` in `e3cd000`), Symbol Acc `1.000`, Recall@3/5 `1.000`; archived live `results/` suites all `outcome=succeeded` | **OFFLINE PASS / LIVE PARTIAL** | Live 5-point rubric frozen in [live_benchmark_protocol.md](live_benchmark_protocol.md) |

### B. Supporting Technical & Regression Goals (Memos + Universal 5-Language Corpus)

| Criterion | Target | Measured Result | Gate Status | Source Receipt |
| --- | --- | --- | :---: | --- |
| Zero false cross-session deduplication | `0%` in fresh conversations | **`0.0%`** (`0/11` across all repos; `0` in live STDIO probe on `/home/loki/memos-ontograph`; down from `90.9%` in `V0`) | **PASS** | [session_isolation_audit.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/session_isolation_audit.md), [offline_ablation_results.json](file:///home/loki/Code/OntoGraph/reports/phase_p3/offline_ablation_results.json) |
| No production source displaced by misclassified tests | `0%` non-production inline displacement | **`0.0%`** (down from `8.7%` in `V0`; 12 languages & 9 categories verified including Go `*_test.go`, `*.pb.go`, `*_pb.ts`, Java `*Test.java`/`*IT.java`) | **PASS** | [source_classification_audit.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/source_classification_audit.md) |
| Correct symbol & path-hint resolution | Zero silent `path_hint` drop, Go struct dedup, unique production inline | **`100%`** (`11/11` symbol probes + unit tests; `CreateIdentityProvider` auto-inlined in live STDIO) | **PASS** | [mcp_efficiency_audit.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/mcp_efficiency_audit.md) |
| Substantially fewer expected follow-ups & forced calls | Major reduction in follow-up ops & blind probing | Expected follow-ups **`2.636 -> 0.727` (`-72.4%`)**; first-response sufficiency **`0.0% -> 63.6%` (`7/11`)**; labeled handles + 6-handle batching + `0` false dedup | **PASS (Offline)** | [offline_ablation_results.json](offline_ablation_results.json) |
| Median first sufficient evidence in 1–3 model requests & `<= 7–8` avg model requests | Live session target | Offline: `7/11` sufficient on Request #1; Memos delivers `oauth2.go:66-100` + `CreateIdentityProviderDialog.tsx` + labeled handles for `auth_service_sso.go` & `idp_service.go` on Request #1 | **PENDING (Live)** | Verified structurally; live turn count pending manual execution |

### C. All 9 User Corrections & Non-Negotiable Engineering Invariants

| Requirement | Verification Result | Status |
| --- | --- | :---: |
| **Correction #1:** Strict conversation identity verification (bare STDIO & bare HTTP `mcp-session-id` fail open) | `_extract_verified_conversation_id()` rejects bare STDIO, connection IDs, and bare `mcp-session-id`; verified in unit tests & live STDIO handshake | **PASS** |
| **Correction #2:** Independently verify & eliminate inherited `/home/loki/Code/OntoGraph/AGENTS.md` confound | Forensic audit confirmed `+6,655 chars (~1,606 tok/turn)` ancestor bleed; eliminated via sibling workspaces `/home/loki/memos-native`, `/home/loki/memos-ontograph`, `/home/loki/memos-ontograph-unguided` (`memos-ontograph-unguided/AGENTS.md` byte-identical to `memos-native/AGENTS.md`) | **PASS** |
| **Correction #3:** Preserve frozen GNN weights, 40-slot feature schema, ontology hash, `reports/phase03/`, `website/` | `git diff --name-only` on all frozen paths = **`0` files** during PR #13; `doctor --gnn`: `APPLIED (ok=True)`, `torch_loaded=False`, `compact_gnn` beats `light_c1` on V7 (`+1.59 pp` causal, `-11.1%` follow-ups) | **PASS** |
| **Correction #4:** Selectively demote irrelevant callback noise while preserving cross-file/query-relevant/UI edges | Implemented in `graph_evidence.py` & `symbols.py`; `<onChange@...>` same-file noise demoted without deleting real cross-file/UI links | **PASS** |
| **Correction #5:** Strict secret redaction (no broad expression exemptions) | `_is_safe_code_member_access()` exempts ONLY unquoted symmetric dotted code copies; 10 negative credential/env/JWT/hash/ambiguous tests strictly redacted | **PASS** |
| **Correction #6:** Budget changes validated via controlled ablations | Controlled `minimal` / `balanced` / `deep` ablation confirmed `balanced` (`4,800 B` ceiling) matches `deep` first-response sufficiency (`63.6%`) at `44.6%` fewer bytes (`4,638 B` vs `8,378 B`) | **PASS** |
| **Correction #7:** Zero-overlap permissive-license Java repo | `commonmark/commonmark-java` (BSD-2-Clause, `.git` stripped, `0` hits across 23,731 text/JSON files & 30 parquets): `0.928` causal completeness, `66.7%` (2/3) first-response sufficient, `0.33` follow-ups, `0%` false dedup in `V7` | **PASS** |
| **Correction #8:** Full regression, typing, lint, packaging & archive hygiene | `uv lock --check`, `ruff check`, strict `mypy`, full `pytest -q`, `uv build`, archive hygiene, `install_manifest.json` parity all **PASS** | **PASS** |
| **Correction #9:** Preserve global `v2.1.0` & do not merge/push/tag/publish | `/home/loki/.local/bin/ontograph --version` = `ontograph 2.1.0 (ontograph-mcp==2.1.0)` untouched; working on `perf/bug-localization-efficiency` only | **PASS** |

---

## 2. Quantified Path to `>= 40%` Total Token Reduction in Live Testing

From the Phase P.2 forensic audit ([root_cause_audit.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/root_cause_audit.md), [session_forensics.json](file:///home/loki/Code/OntoGraph/reports/phase_p3/session_forensics.json)):

- **Native baseline (`5` trials, `usememos/memos`):** `211,399` mean total tokens (`8.4` model requests/trial).
- **Phase P.2 mean (`5` trials):** `226,670` total tokens (`+7.22%` regression vs Native), of which:
  - **Clean Trial #1 (unpoisoned):** `168,526` tokens (`-20.3%` vs Native even *with* the `+1,606 tok/turn` ancestor `AGENTS.md` confound and Phase P.2's fragmented evidence!).
  - **Poisoned Trials #2–#5:** `240,538` mean tokens (`180,639` directly wasted tokens across `11` dead cross-session dedup turns + `44` `force=true` retries).
- **Expected live Phase P.3 drivers (to be measured, not claimed):**
  1. Eliminating cross-session dedup removes the `~36k–72k tok/trial` poisoning penalty (`0` false `"Already in context"`).
  2. Eliminating the ancestor `/home/loki/Code/OntoGraph/AGENTS.md` bleed saves `~1,606 tok/turn` (`~11k–15k tok/trial`).
  3. Delivering both `oauth2.go:66-100 [COMPLETE]` and `CreateIdentityProviderDialog.tsx` (`clientSecret` check) plus labeled handles for `auth_service_sso.go` & `idp_service.go` on Turn 1 — plus 6-handle batched `expand_context` and unique-production auto-inlining on `inspect_symbol` — is designed to compress a typical 10–14 request Phase P.2 investigation down to **3–5 model requests** (`~85k–120k` total tokens vs Native `211k`, corresponding to the `>= 40%` acceptance target).

## 3. Next Action to Promote `PARTIAL` -> `PASS`

Execute the frozen sequential manual trial protocol in [live_benchmark_protocol.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/live_benchmark_protocol.md) across:
- `/home/loki/memos-native` (Native baseline)
- `/home/loki/memos-ontograph` (Phase P.3 guided)
- `/home/loki/memos-ontograph-unguided` (Phase P.3 unguided)

Record the exact OpenCode provider-reported token receipts into [live_benchmark_results.json](live_benchmark_results.json), evaluate against the `>= 40%` total token reduction, `>= 40%` fresh-input reduction, `>= 20%` latency reduction, and `5/5` correctness rubric, and update this verdict accordingly.

## 4. Post-Merge Archived Paired Live Receipts (`results/`, `openai/gpt-6-luna (medium)`)

Computed directly from session JSON files archived under `results/` (PR #13 merge `b2f007f`; all trials report `outcome = "succeeded"`):

| Repository (Cohort) | Runs | Total Tokens (Nat -> OG) | Fresh Input (Nat -> OG) | Mean Requests (Nat -> OG) | Mean Duration (Nat -> OG) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `drizzle-orm` | 4v4 | `238,875.0 -> 142,953.5` (**`-40.16%`**) | `27,641.8 -> 14,598.0` (**`-47.19%`**) | `14.0 -> 12.0` (`-14.29%`) | `252.2 s -> 118.4 s` (**`-53.04%`**) |
| `usememos/memos` *(Phase P.2 baseline)* | 5v5 | `211,399.2 -> 226,670.0` (`+7.22%`) | `34,365.6 -> 20,162.8` (**`-41.33%`**) | `8.4 -> 13.6` (`+61.90%`) | `81.8 s -> 187.6 s` (`+129.29%`) |
| `mealie` issue #2808 *(Phase P.3, `results/mealine/`)* | 5v5 | `208,218.4 -> 192,289.0` (**`-7.65%`**) | `25,076.6 -> 21,454.0` (`-14.45%`) | `12.0 -> 12.8` (`+6.67%`) | `68.3 s -> 101.8 s` (`+49.03%`) |

*(Following PR #13, commit `ac39e76` landed Stage 1 fixes for isolated symbol/stale/expand/classifier defects and added `scripts/eval_ontograph.py` with unit tests.)*
