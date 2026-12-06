# Language capabilities

All 18 configurations use independent inventory, exact source storage and a cached grammar where available. Lossless syntax covers parser output, including recovery nodes. Each listed resolver uses partial language-specific evidence.

| Tier and language | Extraction and resolution coverage | Material gaps |
|---|---|---|
| Full Python | Functions, classes, lambdas, common parameters and assignments, imports and lexical bindings | Attributes across scopes, decorators, star imports, inheritance and dynamic dispatch |
| Full JavaScript | Functions, methods, arrows, callbacks, bindings, module and require evidence. Optional compiler checker | Runtime exports, dynamic properties, decorators and computed bindings |
| Full TypeScript | JS-family structure, type and interface syntax, alias mapping and optional compiler checker | Project references, conditional exports, inherited implementation and overload mapping in the heuristic graph |
| Full TSX | TS-family structure with JSX parsing and optional compiler evidence for component value declarations | JSX factory choice, component injection and React runtime semantics |
| Full Java | Classes, interfaces, records, constructors, methods, typed receivers and constructor arity filtering. Optional javac declaration evidence handles inherited and overloaded calls with available types | External classpath, build profiles, compiler-generated calls and runtime virtual dispatch |
| Full Go | Functions, methods, common variable and parameter lists, package and import resolution | Build tags, interface dispatch, type analysis and workspace overlays |
| Full C++ | Function definitions, namespaces, classes, includes and lexical/member heuristics | Preprocessing context, build flags, templates, overload resolution and pointer dispatch |
| Full Rust | Modules, structs, traits, impls, definitions, closures, use paths and ownership patterns | Expansion, feature flags, crate graph, trait/generic dispatch and procedural macros |
| Definition tier C, C#, Kotlin, PHP, Ruby and Swift | Configured grammar, CST archive and selected callable/import/call facts | Partial declarations, binding and package semantics. Full-tier acceptance evidence applies to the eight rows above |
| File tier CSS, HTML, R and SQL | File preservation and full available grammar syntax | Semantic entity and relationship coverage is unverified |

The TypeScript helper consumes archived sources in a virtual compiler host. The optional Java provider reuses the javac evaluation helper with an empty project classpath and annotation processing disabled. Go and C++ compiler tools serve as evaluation oracles. CPython AST and Rust Syn provide intentionally narrow source-first evaluators. Oracle populations and their exclusions are documented in [semantic backend comparison](semantic_backend_comparison.md).
