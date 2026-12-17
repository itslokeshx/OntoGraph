# CLI reference

Exit codes are `0` for success, `1` for a handled error, `2` for incorrect CLI usage, `5` for failed audit validation, `6` for partial analysis and `7` for a handled semantic provider failure.

### `ontograph index`

Index a repository or incrementally update its SQLite graph (default database: `<repo>/.cache.db`).

```bash
ontograph index /path/to/repo
ontograph index /path/to/repo --db /tmp/repo.db --force --jobs 4 --json
ontograph index /path/to/repo --base-commit abc1234 --refresh-cochange
ontograph index /path/to/repo --no-cochange
```

### `ontograph stats`

Show node/edge counts, file breakdown by language and tier, parse failures, and consistently defined import/call-site and distinct-edge metrics (without dividing distinct directed `CALLS` edges by raw call-site counts).

```bash
ontograph stats /path/to/repo
ontograph stats /path/to/repo --db /tmp/repo.db --json
```

### `ontograph query`

Inspect graph relationships with `path:line` locations. By default, `callers` and `callees` return the **trusted graph** (`confidence >= 0.5`). Pass `--include-speculative` to include lower-confidence candidates (`unique_global`, `member_guess`). When a function name is ambiguous, all matches are listed with 1-based indices for `--pick N`.

```bash
ontograph query /path/to/repo callers clean
ontograph query /path/to/repo callees process --pick 1
ontograph query /path/to/repo callees process --include-speculative
ontograph query /path/to/repo functions-in app.py
ontograph query /path/to/repo imports-of app.py
ontograph query /path/to/repo importers-of utils.py
ontograph query /path/to/repo cochange app.py
```

### `ontograph sample-edges`

Print deterministic random `CALLS` edges for spot-checking. Defaults to trusted edges (`confidence >= 0.5`); pass `--include-guesses` (or `--experimental`) to include speculative candidates (`< 0.5`).

```bash
ontograph sample-edges /path/to/repo --n 10 --seed 1
ontograph sample-edges /path/to/repo --language python --tier imported --min-confidence 0.8
ontograph sample-edges /path/to/repo --include-guesses --n 10 --seed 3
```

### `ontograph handcheck`

Interactive verifier displaying source context around the call site and the start of the callee, appending verdicts (`yes` / `no` / `skip`) to a resumable JSON file and printing per-language and per-tier accuracy on quit or completion. Defaults to trusted edges (`confidence >= 0.5`); pass `--include-guesses` (or `--experimental`) to inspect speculative candidates as well.

```bash
ontograph handcheck /path/to/repo --n 10 --seed 1 --out handcheck_results.json
ontograph handcheck /path/to/repo --language python --n 10
```

When `--language` is omitted, up to `--n` unjudged edges are drawn per `full`-tier language present in the database.

### `ontograph doctor`

Check Python, `tree-sitter`, `tree-sitter-language-pack`, `git`, and validate every configured grammar and AST node type. Exits `1` if any `full`-tier language fails.

```bash
ontograph doctor
ontograph doctor --prefetch
```

### AST Explorer (`indexer.inspect_trees`)

```bash
python -m indexer.inspect_trees path/to/file.py --fields --max-depth 5
python -m indexer.inspect_trees path/to/file.rs --summary
```

### Archive inspection

```bash
ontograph inventory /path/to/repo --db /tmp/repo.db
ontograph audit /path/to/repo --db /tmp/repo.db --reparse
ontograph verify-source /path/to/repo --db /tmp/repo.db
ontograph verify-graph /path/to/repo --db /tmp/repo.db
ontograph inspect /path/to/repo path/to/file.py --db /tmp/repo.db --syntax
ontograph source /path/to/repo path/to/file.py --db /tmp/repo.db > /tmp/recovered.py
ontograph export /path/to/repo --db /tmp/repo.db
ontograph export /path/to/repo --db /tmp/repo.db --canonical > /tmp/snapshot.jsonl
```

`source --snapshot ID` recovers a file from a historical source manifest. The default export emits the current graph projection. Canonical export streams the current snapshot, including archived content and evidence. The optional `index --typescript-compiler /path/outside/repo/typescript.js` enables compiler declarations for JS, TS, TSX and JSX component references. Use `index --java-executable /path/outside/repo/java` with a JDK to record Java declarations selected by the compiler, including inherited and overloaded methods. The query command reports the compact structural graph. Inspect or export shows compiler declaration evidence.
