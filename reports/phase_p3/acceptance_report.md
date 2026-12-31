# Phase P.3 — Honest Acceptance Report

## Final Verdict: **PARTIAL**

> **Why `PARTIAL` (and not `PASS`):** All offline engineering, correctness, safety, multi-language generalization, regression, packaging, and isolated benchmark-environment gates **PASSED** with zero regressions (`542 passed, 0 failed`, `0%` false cross-session dedup, `0%` non-production inline displacement, `+5.3 pp` causal completeness, `0% -> 63.6%` first-response sufficiency, `-75.9%` expected follow-up operations). However, per explicit user instruction (**Option B**), zero live `GPT-6 Luna Medium` API trials were executed during implementation. Because the primary acceptance gates (`>= 40%` aggregate total token reduction, `>= 40%` fresh-input reduction, `>= 20%` lower median end-to-end latency on provider-billed sessions) can **only** be demonstrated by real provider-billed live sessions — never inferred from offline proxies — the honest verdict is **`PARTIAL`** until manual live validation is completed and recorded in [live_benchmark_results.json](file:///home/loki/Code/OntoGraph/reports/phase_p3/live_benchmark_results.json).

---

## 1. Acceptance Scorecard (Section 16 Criteria)

### A. Primary Live Provider-Billed Goals

| Criterion | Target | Measured Status | Gate Status | Evidence / Gap |
| --- | --- | --- | :---: | --- |
| Aggregate total token reduction vs Native | `>= 40%` | Pending live manual run (Phase P.2 baseline was `+7.22%` regression; clean Trial #1 was `-20.3%` before P.3 fixes & confound removal) | **PENDING (Option B)** | Run manual trials in `/home/loki/memos-native`, `/home/loki/memos-ontograph`, `/home/loki/memos-ontograph-unguided` per [live_benchmark_protocol.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/live_benchmark_protocol.md) |
| Fresh input token reduction vs Native | `>= 40%` | Pending live manual run (Phase P.2 already measured `-41.33%` fresh input) | **PENDING (Option B)** | Re-verify under isolated sibling workspaces with zero ancestor `AGENTS.md` confound |
| Median end-to-end latency vs Native | `>= 20%` lower | Pending live manual run (Phase P.2 had `61.9%` more model requests & concurrent launch skew) | **PENDING (Option B)** | Verify sequential cold/warm runs with `-75.9%` offline follow-up reduction |
| Correctness & evidence completeness | Equivalent or better | Offline causal completeness `0.811 -> 0.864` (`+5.3 pp`), Symbol Acc `1.000`, Recall@3/5 `1.000`; live `5/5` rubric pending | **OFFLINE PASS / LIVE PENDING** | Live 5-point rubric frozen in [live_benchmark_protocol.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/live_benchmark_protocol.md) |

### B. Supporting Technical & Regression Goals (Memos + Universal 5-Language Corpus)

| Criterion | Target | Measured Result | Gate Status | Source Receipt |
| --- | --- | --- | :---: | --- |
| Zero false cross-session deduplication | `0%` in fresh conversations | **`0.0%`** (`0/11` across all repos; `0` in live STDIO probe on `/home/loki/memos-ontograph`; down from `90.9%` in `V0`) | **PASS** | [session_isolation_audit.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/session_isolation_audit.md), [offline_ablation_results.json](file:///home/loki/Code/OntoGraph/reports/phase_p3/offline_ablation_results.json) |
| No production source displaced by misclassified tests | `0%` non-production inline displacement | **`0.0%`** (down from `8.7%` in `V0`; 12 languages & 9 categories verified including Go `*_test.go`, `*.pb.go`, `*_pb.ts`, Java `*Test.java`/`*IT.java`) | **PASS** | [source_classification_audit.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/source_classification_audit.md) |
| Correct symbol & path-hint resolution | Zero silent `path_hint` drop, Go struct dedup, unique production inline | **`100%`** (`11/11` symbol probes + unit tests; `CreateIdentityProvider` auto-inlined in live STDIO) | **PASS** | [mcp_efficiency_audit.md](file:///home/loki/Code/OntoGraph/reports/phase_p3/mcp_efficiency_audit.md) |
| Substantially fewer expected follow-ups & forced calls | Major reduction in follow-up ops & blind probing | Expected follow-ups **`2.636 -> 0.636` (`-75.9%`)**; first-response sufficiency **`0.0% -> 63.6%` (`7/11`)**; labeled handles + 6-handle batching + `0` false dedup | **PASS (Offline)** | [offline_ablation_results.json](file:///home/loki/Code/OntoGraph/reports/phase_p3/offline_ablation_results.json) |
| Median first sufficient evidence in 1–3 model requests & `<= 7–8` avg model requests | Live session target | Offline: `7/11` sufficient on Request #1; Memos delivers `oauth2.go:66-100` + `CreateIdentityProviderDialog.tsx` + labeled handles for `auth_service_sso.go` & `idp_service.go` on Request #1 | **PENDING (Live)** | Verified structurally; live turn count pending manual execution |

### C. All 9 User Corrections & Non-Negotiable Engineering Invariants

| Requirement | Verification Result | Status |
| --- | --- | :---: |
| **Correction #1:** Strict conversation identity verification (bare STDIO & bare HTTP `mcp-session-id` fail open) | `_extract_verified_conversation_id()` rejects bare STDIO, connection IDs, and bare `mcp-session-id`; verified in unit tests & live STDIO handshake | **PASS** |
| **Correction #2:** Independently verify & eliminate inherited `/home/loki/Code/OntoGraph/AGENTS.md` confound | Forensic audit confirmed `+6,655 chars (~1,606 tok/turn)` ancestor bleed; eliminated via sibling workspaces `/home/loki/memos-native`, `/home/loki/memos-ontograph`, `/home/loki/memos-ontograph-unguided` (`memos-ontograph-unguided/AGENTS.md` byte-identical to `memos-native/AGENTS.md`) | **PASS** |
| **Correction #3:** Preserve frozen GNN weights, 40-slot feature schema, ontology hash, `reports/phase03/`, `website/` | `git diff --name-only` on all frozen paths = **`0` files**; `doctor --gnn`: `APPLIED (ok=True)`, `torch_loaded=False`, `compact_gnn` beats `light_c1` on V7 (`+1.59 pp` causal, `-12.5%` follow-ups) | **PASS** |
| **Correction #4:** Selectively demote irrelevant callback noise while preserving cross-file/query-relevant/UI edges | Implemented in `graph_evidence.py` & `symbols.py`; `<onChange@...>` same-file noise demoted without deleting real cross-file/UI links | **PASS** |
| **Correction #5:** Strict secret redaction (no broad expression exemptions) | `_is_safe_code_member_access()` exempts ONLY unquoted symmetric dotted code copies; 10 negative credential/env/JWT/hash/ambiguous tests strictly redacted | **PASS** |
| **Correction #6:** Budget changes validated via controlled ablations | Controlled `minimal` / `balanced` / `deep` ablation confirmed `balanced` (`4,800 B` ceiling) matches `deep` first-response sufficiency (`63.6%`) at `45.6%` fewer bytes | **PASS** |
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

Record the exact OpenCode provider-reported token receipts into [live_benchmark_results.json](file:///home/loki/Code/OntoGraph/reports/phase_p3/live_benchmark_results.json), evaluate against the `>= 40%` total token reduction, `>= 40%` fresh-input reduction, `>= 20%` latency reduction, and `5/5` correctness rubric, and update this verdict accordingly.
