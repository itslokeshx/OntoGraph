# Phase P.3.3 & P.3.4 — Causal Evidence Retrieval and Request-Cost-Aware Planner Design

## 1. Measured Problem

In Phase P.2, Memos trials required a median of **10 model requests** to retrieve both critical buggy excerpts (vs **4–5** for Native), averaging **13.6 requests** (`+61.9%` vs Native's `8.4`). Even on clean Trial #1, the initial `locate_bug` response returned only partial/single-layer context, triggering a serial chain of `inspect_symbol` and `expand_context` follow-up turns where each turn replayed `14K–25K` tokens of cached context.

## 2. Source-Level Root Causes

1. **Narrow candidate & graph seeding** ([handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py)):
   - `raw_paths` capped at `rank <= 5`; multi-file bugs whose secondary layer ranked `#6–#10` never reached `select_spans()`.
   - Graph traversal seeded from only `choices[:2]` (`top_paths[:2]`) and `pool_paths=set(paths[:5])`.
   - Cross-file graph neighbors were capped at `1` (`balanced`) / `2` (`deep`) and rejected unless already in `pool_paths`, dropping true 1-hop callees/callers located outside top-K lexical hits.
2. **Same-file anonymous UI callback noise** ([graph_evidence.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/graph_evidence.py)):
   - Only checked literal `"<anon"`, missing tree-sitter synthesized callbacks such as `<onChange@123>`, `<onClick@244>`, `<useEffect@80>`, allowing same-file boilerplate callbacks to crowd out cross-file causal edges.
3. **Aggressive `high_confidence` single-file locking** ([handlers.py](file:///home/loki/Code/OntoGraph/src/ontograph/mcp/handlers.py), [planner.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/planner.py)):
   - `cand_dom` (`1.35×` score ratio) locked `eff_budget` down to `4,000 B` and blocked cross-file spans even when a second architectural layer or connected callee added novel non-generic query concepts.
4. **Local-byte-only planner utility** ([planner.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/planner.py)):
   - Optimized immediate response compactness without modeling the quadratic prefix-replay cost of omitting a connected causal hop or second matched architectural subtree (each forced follow-up turn replays `H ≈ 10K–25K` tokens).
5. **False credential redaction of symmetric code expressions** ([diagnostics.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/diagnostics.py), [security.py](file:///home/loki/Code/OntoGraph/src/ontograph/inputs/security.py)):
   - Unquoted code field mappings (`clientSecret: sso.config.oauth2Config.clientSecret`, `ClientSecret: oauth2Config.ClientSecret`) were redacted to `[REDACTED]`, marking files as degraded and forcing follow-up reads.

## 3. Generalized Architecture & Mathematical Objective

### 3.1 Request-Cost-Aware Evidence Objective (Zero External LLMs, Zero Extra ML Models)

For a candidate evidence bundle $S$ under response byte ceiling $B$:

$$\text{Expected Session Cost}(S) \approx \text{tokens}(S) + E[\Delta R(S)] \cdot (H_{\text{replay}} + C_{\text{recovery}})$$

Because $H_{\text{replay}} \gg \Delta\text{tokens}(c)$ for a single substantive function (`~200–600` tokens vs `~10,000–25,000` tokens replayed per turn), the planner maximizes marginal follow-up avoidance utility per sublinear byte cost (`u / max(cost, min_denom)^0.35`) using purely structural, language-agnostic proxies:

- **Uncovered non-generic query concepts** (`+4.5 * novel_concepts`): missing query concepts strongly predict follow-up searches.
- **Confirmed cross-file causal hops** (`+6.0` for `is_callee_of_primary` / `is_caller_of_primary` with novel concepts or cross-file neighbor link; `+3.5` for cross-file `connected`): omitting a directly called/calling implementation forces an extra `inspect_symbol` / `expand_context` turn.
- **Uncovered matched architectural subtree** (`+5.5` for non-folded `PRODUCTION` spans in a distinct `structural_subtree_key(path)` covering novel query concepts): prevents cross-layer blind spots (e.g., frontend + backend, parser + renderer, API + provider) without hardcoding any folder names.
- **Completeness bonus vs fold penalty** (`+2.5` for complete original spans; `-5.5` for folded fragments): prefers complete functions over fragments requiring recovery turns.
- **Non-production suppression** (`-10.0` for unanchored `generated`/`fixture_mock`/`vendor`/`example_tutorial`/`docs`; `-9.0` for passive type definitions).
- **Dynamic file cap within existing byte ceiling:** allows up to `max_files + 1` files (`4` in balanced, `5` in deep) *only* when the additional file is a non-folded substantive production causal hop or uncovered matched subtree, while keeping `MAX_INLINE_MARKDOWN_BYTES = 9,800 B` disciplined (no arbitrary response bloat).
- **Targeted `high_confidence` guard:** disables single-file `high_confidence` lock whenever a distinct production subtree or 1-hop cross-file causal neighbor adds novel non-generic query concepts; preserves lean `<= 4,000 B` single-file precision on genuine single-file bugs.

### 3.2 Selective Demotion of Graph Noise (Correction #4)

In [graph_evidence.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/graph_evidence.py) and [symbols.py](file:///home/loki/Code/OntoGraph/src/ontograph/intelligence/symbols.py):
- Synthesized callback regex `_SYNTH_CALLBACK_RE = re.compile(r"<[A-Za-z_][A-Za-z0-9_]*@\d+>")`.
- **Selective demotion, not deletion:** same-file synthetic callbacks with zero query-term overlap and non-UI/HTTP relation are demoted (`-8.0`), while cross-file callbacks, query-relevant callbacks, and `UI_LINK` / `HTTP_LINK` relationships are preserved.
- Added `direct_callees` alongside `direct_callers` on `GraphEvidenceBundle`, raised internal graph edge examination from `8` to `12`, widened candidate seeding to `rank <= 10` and `choices[:4]`, and allowed confirmed (`ev == "c"`) production 1-hop cross-file neighbors even when outside top-K lexical `pool_paths`.

### 3.3 Strict Secret Redaction Preservation (Correction #5)

In [diagnostics.py](file:///home/loki/Code/OntoGraph/src/ontograph/retrieval/diagnostics.py) (`_is_safe_code_member_access`) and [security.py](file:///home/loki/Code/OntoGraph/src/ontograph/inputs/security.py):
- Exempts **only** strictly unquoted dotted member-access code paths (`^[A-Za-z_][A-Za-z0-9_]{0,28}(?:\.[A-Za-z_][A-Za-z0-9_]{1,32}){1,5}(?:\(\))?$`) where:
  1. LHS key is **not** ALL_CAPS env-style (`DB_PASSWORD=`, `CLIENT_SECRET=` are ALWAYS redacted).
  2. Zero quotes, zero JWT/provider prefixes (`eyJ`, `AKIA`, `ghp_`, `sk_`, `xox`, `glpat`, `AIza`), `<= 2` digits per segment, `<= 3` total digits, zero hex-hash segments.
  3. Final RHS property/getter stem matches normalized LHS key stem (`clientSecret` == `clientSecret`, `GetAccessToken()` == `access_token`), AND syntax exhibits code structure (camelCase transition, `()` call, or known code receiver root like `self`/`this`/`config`/`req`).
- Real credentials, quoted strings, env assignments, ambiguous lowercase pairs (`password: my.password`, `secret: a.b.secret`), and mismatched fields (`password: config.hunter2`) remain strictly redacted.

## 4. Controlled Ablation Support

Added lightweight ContextVar policy [p3_policy.py](file:///home/loki/Code/OntoGraph/src/ontograph/context_packing/p3_policy.py) (`PhaseP3Policy`, all flags `True` in production) enabling reproducible `V0`–`V7` ablations and budget-profile sweeps (`minimal`, `balanced`, `deep`) reported in [offline_ablation_results.json](file:///home/loki/Code/OntoGraph/reports/phase_p3/offline_ablation_results.json).
