# Phase 4D Context Packaging & Progressive Delivery Contract (`ontograph-pack-v1`)

Status: Implemented on branch `phase4` (client-independent; reused directly by Phase 4E MCP).

## Budget Engine & Reference Token Accounting

Package: `src/ontograph/context_packing/` (`__init__.py`, `budget.py`, `contracts.py`, `excerpts.py`, `expansion.py`, `packers.py`).

### Standard Profiles

| Profile | Reference Token Cap | Default Hard UTF-8 Byte Ceiling |
| --- | ---: | ---: |
| `minimal` | `800` | `2,400 B` |
| `balanced` *(default)* | `1,600` | `4,800 B` |
| `deep` | `3,200` | `9,600 B` |
| `custom` (`int` in `[128, 16384]`) | caller-supplied | `min(65536, tokens * 3)` or explicit `--budget-bytes` in `[384, 65536]` |

### Offline Estimator Disclosure

No external tokenizer (`tiktoken`, `tokenizers`, `transformers`) is installed in the lean offline core runtime. Therefore, default accounting uses:
- **`m = "est_utf8_div3"`**: `ceil(len(serialized_utf8_bytes) / 3)`
- **`x = false`**: explicitly labeled **conservative estimate**, NOT an exact LLM token count, and NOT a universal guarantee across arbitrary model tokenizers.
- **Self-consistent accounting**: `finalize_with_accounting()` iterates up to 4 times so `tok.t` and `tok.b` match the **exact final serialized UTF-8 JSON bytes**, including metadata, warnings, continuation handles, escaping, and JSON syntax.
- Callers may inject a custom `TokenEstimator(name=..., exact=True, fn=...)` in Python without altering packers.

## Universal Envelope & Epistemic Codes

Every packed response uses compact UTF-8 JSON (`ensure_ascii=False, separators=(",", ":")`) with zero null/empty field spam and optional integer-indexed `"paths": [...]` reference tables:

- `v`: `"ontograph-pack-v1"`
- `type`: `codebase_context | task_context | bug_localization | symbol_lookup | dependency_trace | change_impact | expansion | status_error`
- `prof`: `minimal | balanced | deep | custom`
- `st`: `OK | NO_MATCH | PARTIAL | INVALID_INPUT | BUDGET_EXCEEDED | ...`
- `ws`, `snap`, `gen`, `fresh` (omitted when `"verified"`), `dirty` (when non-zero)
- `untrusted`: `true` on repository/log evidence responses (data, never system instructions)
- `trunc`: `true` when any coherent unit or upstream field was shed
- `drop`: explicit counts per shed category (never silent!)
- `cont`: bounded list of opaque `ExpansionHandle` tokens for progressive expansion
- `tok`: `{"m":"est_utf8_div3","x":false,"t":<est>,"tcap":<cap>,"b":<bytes>,"bcap":<bcap>}`

Epistemic codes (`ev`):
- `"v"`: `verified_fact`
- `"h"`: `inferred_heuristic`
- `"u"`: `user_assertion`
- `"c"`: `confirmed_edge`
- `"i"`: `inferred_edge`
- `"?"`: `unresolved_or_unknown`

## Evidence Priority & Coherent Shedding

- **`bug_localization`**: primary errors & failing tests → stack frames & nested causes → ranked suspect files → metadata/HTTP.
- **`feature_implementation`**: routes/controllers/services → models/UI components → supporting modules/configs → tests.
- **`architecture_understanding`**: languages & manifest-verified frameworks → entry points & modules → boundaries & cross-module relationships → integration points/unknowns.
- **`refactoring` / `change_impact`**: direct dependents → affected routes/data → tests → transitive dependents.
- **`dependency_analysis`**: confirmed edges → cycles → inferred/unresolved refs.
- **Safety guarantee**: coherent units are shed cleanly (never slicing JSON strings or UTF-8 code points). If even the minimum payload cannot fit, a compact valid `BUDGET_EXCEEDED` JSON envelope is emitted (raising `BudgetExceededError` only for invalid/impossible budget configs).

## Progressive Expansion (`BudgetedExpansionStore`)

- Supports 6 targeted kinds: `file_detail`, `symbol_neighbors`, `related_tests`, `source_excerpt`, `dependency_edges`, `diagnostic_evidence`.
- Enforces TTL, bounded handle count, workspace/snapshot/generation isolation (`INVALID_HANDLE` / `STALE_HANDLE`), optional `principal_id` isolation (ready for Phase 4E remote authentication), redaction via Phase 4B `ProductionRedactor`, and zero arbitrary filesystem traversal.
- Note: handles are **process-local** and do not persist across independent CLI invocations.

## Opt-In CLI Budget Flags

Legacy unbudgeted CLI output is unchanged when `--budget` / `--budget-bytes` are omitted:

```bash
ontograph context . --budget 800 --json
ontograph task-context . --query "Add Google authentication" --budget 1600 --json
ontograph locate . --query "Authentication fails" --log-stdin --budget 1600 --json
ontograph find-symbol . --symbol authenticateUser --budget minimal --json
ontograph trace . --symbol authenticateUser --budget 3200 --json
ontograph impact . --target server/services/authService.ts --budget balanced --json
ontograph stats . --budget minimal --json
```

Canonical example payloads ready for Phase 4E live under `docs/contracts/examples/phase04d/`.

## Limitations

- Conservative byte-based estimation is not an exact BPE token count.
- Reduced serialized bytes do **not** establish end-to-end LLM token savings or coding-task completion improvements (measured in Phase 5).
- Process-local expansion handles require a long-lived server (Phase 4E MCP) for cross-call progressive expansion.
