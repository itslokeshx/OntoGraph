# Stage 01 semantic follow-up

The Green Gate remains blocked. This run compares the `ca33909` baseline with engine commit `34ee8bb` on the same pinned source and oracle sites. SQLite schema 7 and the lossless source and concrete-syntax formats are used throughout.

## Root causes and fixes

| Priority | Evidence from the baseline | Change |
| --- | --- | --- |
| 1 | Missing compact callers accounted for 5,883 of 6,933 missed oracle-positive sites in Python, JavaScript, TypeScript and TSX. The resolver skipped those sites before examining the archived lexical binding. | Resolve ownerless canonical sites with lexical evidence, check recorded binding order for Python and JS-family sites and keep module and callback ownership distinct from function-to-function edges. |
| 2 | Among Gson’s misses, 1,316 constructor sites with recorded candidates were ambiguous. The existing Java arity guard checked only a target already selected. | Prune incompatible fixed-arity constructors within a recorded candidate set. Require one declaring owner and one remaining fixed signature. Preserve uncertainty for competing same-arity and variadic signatures. |
| 3 | The default Java `super` heuristic could select another class’s method. Receiver inheritance and applicable overloads require declaration and type information. | Remove that Java name fallback. Expose the existing javac analyzer as an opt-in provider with exact declaration spans. Reject call sites with compiler diagnostics covering the expression. Use an empty project classpath and disable annotation processing. |
| 4 | JSX tags were present as component sites without a declaration result. The TypeScript checker already knew imported aliases and member symbols. | Record TypeScript value-declaration evidence for JSX component sites, including aliased imports. Retain their source-span identity. |
| 5 | The C++ extractor put nested namespace segments in the short callee name. Catch2 also includes declaration-only and build-context-dependent cases outside the compact graph. | Split the qualifier and terminal name at the CST boundary. Resolve explicit qualified calls from the lexical namespace, current file and known direct includes. Leave invisible or ambiguous definitions unresolved. |

The compiler providers retain source-level declaration evidence, including javac-selected explicit constructor delegation. Compact edges retain structural evidence and keep their existing function endpoints. Provider receipts are reused when the input language’s archived sources and analysis configuration match, including after an unrelated documentation edit.

## Before and after

The denominator is the frozen, eligible oracle-positive declaration population. Conditional precision was **100.00% before and after** for every row. This metric covers trusted predictions made within that population. It excludes predictions the oracle did not adjudicate.

| Language | Eligible sites | Correct before | Correct after | Disagreements before → after | Missed after | Conditional recall before → after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Python | 1,017 | 1,007 | 1,017 | 0 → 0 | 0 | 99.02% → 100.00% |
| JavaScript | 2,427 | 718 | 1,528 | 0 → 0 | 899 | 29.58% → 62.96% |
| TypeScript | 7,298 | 2,601 | 5,005 | 0 → 0 | 2,293 | 35.64% → 68.58% |
| TSX | 736 | 219 | 458 | 0 → 0 | 278 | 29.76% → 62.23% |
| Java | 11,415 | 5,798 | 6,637 | 0 → 0 | 4,778 | 50.79% → 58.14% |
| Go | 3,869 | 2,245 | 2,252 | 0 → 0 | 1,617 | 58.03% → 58.21% |
| C++ | 228 | 54 | 55 | 0 → 0 | 173 | 23.68% → 24.12% |
| Rust | 425 | 425 | 425 | 0 → 0 | 0 | 100.00% → 100.00% |
| **Total** | **27,415** | **13,067** | **17,377** | **0 → 0** | **10,038** | **47.66% → 63.39%** |

There were 4,310 gains and zero previously correct sites lost. The net increase in internal predictions outside the frozen oracle populations was 716. C++, Java and JavaScript accounted for 699 of those net additional predictions. Review should prioritize those strata. [Raw before-and-after metrics](semantic_followup_metrics.json)

### Compiler receipts

- Gson produced **11,187** declaration receipts. **11,119 of 11,415** frozen Java oracle-positive sites matched the new compiler receipts at exact spans, with zero disagreements in that comparison.
- Radix Primitives gained **3,860** TSX component declaration receipts and retained **813** TSX explicit declaration receipts. The existing explicit compiler comparison still matched **736 of 736** frozen TSX oracle-positive sites.
- The Java and TSX receipt comparisons reuse the same compiler engines as the corresponding oracles. They measure integration and coverage. Hand-authored tests independently assert exact inheritance, overload, ambiguity, constructor and JSX alias cases. They cover neither population-wide precision nor virtual dispatch. [Validation data](semantic_followup_validation.json)

### Regression and lossless checks

The **112 baseline tests** passed. The updated run passed **120 tests**, including eight targeted new tests, with zero failures or skips when the existing optional compilers were configured. The new tests cover incremental equivalence after target removal, binding order, constructor ambiguity, unrelated-class rejection, inherited declaration selection, unchanged-input provider reuse, checkout executable confinement, JSX alias spans and C++ scoped lookup.

The comparison reused schema-7 SQLite snapshots for five repos. Fresh indexes were limited to Gson, Radix Primitives and Catch2, whose analysis changed at extraction or provider boundaries. Their manifests match the pinned baseline inventories. A replay reproduced **1,785,337** concrete syntax nodes across those three archives, with zero hash, range, foreign-key or inverse-edge failures. [Validation data](semantic_followup_validation.json)

## Minimum work to clear the gate

1. **D and J — Verify trusted predictions.** Independently review a stratified sample of the current graph, including newly resolved sites and outcomes outside the frozen oracle populations. Record the denominator, adjudications, uncertainty and provenance. The gate requires at least 95% trusted precision in this review. Prior schema-7 review queues have no independent human verdicts.
2. **C and D — Expand the controlled semantic manifests.** Add independently specified inheritance, same-arity and variadic overloads, alias and shadowing, virtual dispatch, indirect calls and compiler-generated calls across the supported languages. Require exact spans, correct declaration targets where statically knowable and explicit uncertainty elsewhere. Current targeted tests measure selected forms.
3. **D and J — Close the largest confirmed coverage gaps.** Use the existing Go analyzer’s package-level receiver evidence and libclang’s configured translation-unit declarations as the next focused evaluations. C++ needs include/build context and declaration-only targets. Java needs external classpath or explicit partial-analysis policy. JSX factory invocation, compiler-generated Java constructor delegation and runtime virtual dispatch still lack complete representation.
4. **Release validation.** Rerun the affected pinned populations and lossless, incremental and concurrency checks after those changes. Obtain project-owner approval of the gate and any explicit exceptions.

## Reproduction

To replay the checked-in oracle populations, use the corresponding preserved schema-7 baseline databases. They are the ones referenced by the frozen oracle snapshot IDs. The comparison validates those IDs, oracle checksums and before counts. For a clean environment, build the eight baseline databases in a detached `ca33909` worktree and generate its oracle receipts at that location using the [Stage 01 reproduction commands](reproduce.md). Pass the resulting oracle directory with `--oracles`.

```bash
ontograph index "$pinned_root/gson" --db "$updated_databases/gson.stage01.sqlite" \
  --no-cochange --java-executable "$(command -v java)"
ontograph index "$pinned_root/primitives" --db "$updated_databases/primitives.stage01.sqlite" \
  --no-cochange --typescript-compiler "$typescript_compiler"
ontograph index "$pinned_root/catch2" --db "$updated_databases/catch2.stage01.sqlite" --no-cochange
# TSX and C++ can return partial-analysis status 6 with their parser diagnostics.

# Compare the three fresh indexes and replay the five other archived indexes.
python -m scripts.replay_stage01_semantics "$baseline_databases" \
  --updated-databases "$updated_databases" --check-archive \
  --output /tmp/semantic_followup_metrics.json

ONTOGRAPH_TEST_TYPESCRIPT="$typescript_compiler" python -m pytest -q
```
