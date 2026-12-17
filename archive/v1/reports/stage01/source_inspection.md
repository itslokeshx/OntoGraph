# AI-assisted source inspection

These cases identify causes of missed declarations and one oracle defect. The descriptions use the pinned checkouts from the repository manifest. Exact call spans and outcome records can be retrieved from the archived source using `inspect` and `source`. Independent human review remains open.

| Repository | Observed source and target | Finding |
| --- | --- | --- |
| pytest | `extra/get_issues.py:89` invokes the module-local entry point from the script guard. | The canonical call site is present. The compact resolver skips module-scope calls requiring a file-level caller. |
| Mocha | `bin/mocha.js:33` invokes a binding imported from `lib/cli/options.cjs` during module initialization. | The independent checker finds the imported function. Compact resolution leaves the top-level call unresolved. |
| Zod | `packages/bench/array.ts:4` calls the imported builder in `packages/bench/benchUtil.ts` from a top-level destructuring initializer. | The concrete call site survives, while the compact resolver leaves the module-level site unresolved. |
| Radix Primitives | `apps/storybook/stories/one-time-password-field.stories.tsx:208` calls a local helper from an interaction callback nested in a story object. | The source-first compiler resolves the helper. Canonical lexical ownership survives while compact caller evidence is incomplete. |
| Gson | `extras/src/main/java/com/google/gson/extras/examples/rawcollections/RawCollectionsExample.java:43` constructs a no-argument `Gson`. | The structural resolver records ambiguity among constructor declarations. The implemented arity guard rejects incompatible single targets but leaves overload selection open. |
| Echo | `bind.go:59` invokes `Wrap` on the package-level `ErrBadRequest` singleton. Its initializer declares the concrete receiver in `httperror.go:14`. | The source-first oracle resolves the package-level receiver. The structural resolver lacks that cross-file type binding. |
| Catch2 | `examples/301-Gen-MapTypeConversion.cpp:34` calls a namespaced symbol declared in `src/catch2/generators/catch_generators_throw.hpp:17`. | The resolver leaves the declaration unresolved. Build-context include and namespace lookup is incomplete. |
| clap | `clap_derive/src/utils/doc_comments.rs:59` invokes `parse_markdown`. One target is a local fallback and another is imported when the feature is enabled. | Source inspection invalidated the first Syn oracle’s unconditional local target. The oracle now excludes feature-conditioned definitions from its positive set. |

A separate inspection of the Gson mismatch in `gson/src/test/java/com/google/gson/functional/InheritanceTest.java:82` showed an inherited no-argument method and a same-name local class method requiring one argument. The arity guard removed the incompatible trusted prediction. Correct inherited-target selection remains open.
