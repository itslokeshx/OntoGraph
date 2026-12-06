# Schema 7 and export version 1

| Entity | Identity and scope | Evidence |
|---|---|---|
| Repository | Resolved checkout path | Git HEAD when available |
| Snapshot | SHA-256 over repository ID, analysis configuration, Git anchor and sorted inventory | Immutable manifest |
| Inventory entry | Snapshot and encoded repository-relative path | Category, disposition, reason, Git tracking flag, byte size and optional SHA-256 |
| Source object | SHA-256 of exact bytes | Original byte stream and encoding observation |
| Syntax tree | Source hash, language and analysis configuration | Preorder node stream, explicit gaps, parser error and missing-node flags |
| Syntax node | File-version identity plus preorder ordinal | Parent ordinal, Tree-sitter field, kind, half-open byte span and four flags |
| Symbol and lexical owner | Syntax identity through structural extraction | Grammar kind, name when available, declaration span, optional body and enclosing callable/type |
| Call site | Concrete syntax identity and byte span | Callee and argument spans, owner, outcome, optional receiver/scope/import evidence and Java argument count, rule, target and candidates |
| JSX component site | Concrete opening-tag syntax identity | Component tag span, structural outcome and optional TypeScript value declaration |
| Import site | Extraction span plus import specifier and kind | Internal path targets, unresolved outcome or heuristic external classification |
| Compiler declaration | Snapshot, source path and byte span | Target archive path and declaration span, declaration kind and optional TypeScript implementation span |
| Compact file/function | File path or function qualified name and start line inside the current projection | File digest and function declaration span |

Byte ranges are half-open. Syntax starts at row ordinal zero. Parent `-1` denotes the root. The syntax flags are named `1`, error `2`, missing `4` and extra `8`. Newlines in the source bytes support recovering byte columns and line locations. Encoding labels describe BOM detection or UTF-8 validity. Language-specific parsing still uses Tree-sitter's default input encoding.

The current graph and its source snapshot publish in one SQLite transaction. Past manifests and trees support source recovery. The current compact graph and resolver evidence are replaced by later publication. Source objects are deduplicated across paths and snapshots. Content changes, grammar changes and path moves can change semantic identities. Arbitrary entity correspondence across edits requires a separate matching policy.

Paths beginning with literal `~bytes~` and components with invalid UTF-8 are hex-encoded individually with that prefix. Archive and export use the encoded key. Inventory distinguishes available source, test source, unsupported extensions, configuration, manifests, documentation, build files, generated/vendor exclusions, symlinks, nested repositories and read errors. Tracked entries missing from the working tree are recorded as absent. The indexer covers the working tree using the current Git index and ignore rules. The selected Git anchor limits historical co-change calculation.

## Edges and trust

| Relationship | Allowed endpoints | Inverse and identity | Evidence |
|---|---|---|---|
| `DEFINES` | Compact file to function in that file | `DEFINED_BY`, one directed edge each | Extractor declaration and file ownership |
| `IMPORTS` | Compact file to distinct compact file | `IMPORTED_BY`, one directed edge each per pair | One or more import-site resolutions |
| `CALLS` | Compact function to compact function | `CALLED_BY`, one directed edge each per pair | Strongest ranked site for the pair, with site-level records retained |
| `GIT_CO_CHANGE` | Compact file to distinct compact file | Symmetric edge pair | Historical commit cooccurrence at the recorded anchor |
| Compiler declaration | Site to declaration | Directed by exact location | TypeScript checker signature or JSX symbol, or a javac-selected declaration. A TypeScript implementation span may also be present |

The structural resolver assigns one primary outcome from `internal`, `candidate`, `external`, `ambiguous`, `dynamic` and `unresolved`. `internal` means the existing rule qualifies for the trusted view. The numerical values rank heuristics. `external` is an inference from binding evidence or import policy. `candidate` preserves a weak match. `ambiguous` may have alternatives. `dynamic` covers some known non-direct bindings. `unresolved` includes syntactic sites without resolver evidence. Compiler declarations can identify a static signature and still leave runtime dispatch uncertain.

The compact projection filters by the existing rank threshold and includes an optional dedicated compiler declaration collection. Canonical JSON Lines includes original bytes, syntax, structural facts and site evidence for the current snapshot. The projected caller can be the enclosing named function. The canonical call fact retains the actual lexical owner and can resolve a module or callback site that lacks a compact caller. Such a site contributes to canonical outcomes without creating a function-to-function edge. The semantic projection omits files larger than 1 MiB, while the archive retains configured source bytes and syntax for those files.

Source indexes can contain sensitive repository data. Keep databases and canonical exports in an appropriate local location.
