# Checkpoint 1 · Schema 3

The detached v0.1.0-indexer worktree passed all 95 tests. Main at 0c253c1 adds README and review evidence only. The development branch includes both commits. The raw test log, index JSON and benchmark JSON sit alongside this report.

The data flow runs from Git or filesystem discovery (merkle_sync), to size/mtime-based hash reuse, process-local Tree-sitter parsers (parsing), configured named-node traversal (languages, extractor), file/function and raw fact insertion (graph_store), import and call resolution (resolver), historical co-change (git_cochange), and summary or queries (cli, handcheck). Models are Python dataclasses. Indexer orchestrates these phases. The seven SQLite tables are meta, files, merkle_nodes, nodes, edges, raw_imports and raw_calls. Seven directed edge types cover definitions, imports, calls, their inverses and symmetric co-change. The eight full configurations share six language-specific import families plus JS/TS/TSX handling. Six definition-tier and four file-tier configurations have narrower semantics.

The resolver tracks hoisted and local bindings, import aliases, receiver types and package visibility. Re-resolution uses changed names, callers and importers. A process restart between file replacement and resolution can expose partial results. A same-size edit with restored mtime can reuse stale content. Hashing and parsing open the file separately. Configuration file readers access the live filesystem. A forced schema mismatch deletes SQLite artifacts. Index scope excludes oversized and NUL-containing files. Filtering and failed reads leave no durable path inventory. The parser can report success with ERROR children. It discards concrete syntax, anonymous tokens, whitespace and unrecognized calls. Stored callable text is decoded and capped. Relationship pair de-duplication loses exact sites and their individual outcomes. Surrogate filesystem paths lack SQLite text handling.

The fixture suite exercises eight languages, lexical and receiver regression examples, CLI queries, selected mutation equivalence, Git-base exclusion, limits and fail-soft behavior. The synthetic generator and bench_index implement the four historical scenarios. The tracked HTML is a project plan, with no indexer service or live backend binding. The empty downstream package entry points supply no evidence of analysis.

The archived verification_human_v3 files contain 89 yes records and one skip. The parallel verification_v3 set contains 80 yes records. They lack exact source hashes, reviewer identities and pinned checkout commits. Their overlapping records cannot be summed as independent observations. Historic repository counts, old DB integrity and original-site verdicts have no reproducible pinned database in this checkout. [Verification archive](archive/)

The 500-file run reproduced 1,500 functions and 8,936 directed edges. Schema 3 DB size was 1,875,968 bytes and SQLite integrity_check returned ok. Three-run medians were 671.88 ms full, 31.53 ms no-op, 119.32 ms edit and 115.03 ms rename. Historical wall times are environment dependent.

## Reproduction

Use Python 3.12.3, tree-sitter 0.27.0, tree-sitter-language-pack 1.29.0, pytest 9.2.0, SQLite via Python, x86_64 Linux 6.8.0-136-generic, Intel i5-1135G7 (8 logical CPUs), one worker. Start in a detached worktree at 35869e6 with an unused scratch directory. These commands used a fixed Git timestamp and synthetic seed. The resulting target commit was 6d87e406ab9cbab8bd9ae0508a847ac139545b5d.

```bash
export GIT_AUTHOR_DATE=2020-01-01T00:00:00Z GIT_COMMITTER_DATE=2020-01-01T00:00:00Z
python -m pytest -q
python -m scripts.make_synthetic_repo ../synthetic --files 500 --seed 1
python -m scripts.bench_index ../synthetic --runs 3 --json
python -m indexer index ../synthetic --db ../v3.db --json
```
