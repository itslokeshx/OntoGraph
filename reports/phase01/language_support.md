# Phase 1 Language Support Matrix

- **Measurement Commit:** `875cea3d38ff73ee46e049e738b599fd27895bcd`
- **Source Registry:** [`src/ontograph/index/languages.py`](../../src/ontograph/index/languages.py) & [`src/ontograph/extractors/registry.py`](../../src/ontograph/extractors/registry.py)

## Explicit Capability Levels

| Level | Languages | Extensions | Parser Engine | Extracted Artifacts |
| --- | --- | --- | --- | --- |
| **A — Full Priority** | `javascript`, `jsx` | `.js`, `.mjs`, `.cjs`, `.jsx` | `tree-sitter` `0.27.0` + `tree-sitter-javascript` `0.25.0` (ABI 15, offline wheel) | Functions, arrows, classes, methods, constructors, ESM/CJS/re-exports, calls, JSX components/handlers, Axios/fetch, Express/Next.js routes, Prisma/Mongoose refs, identifiers & literals |
| **A — Full Priority** | `typescript`, `tsx` | `.ts`, `.mts`, `.cts`, `.tsx` | `tree-sitter` `0.27.0` + `tree-sitter-typescript` `0.23.2` (TS ABI 14, TSX ABI 14, offline wheel) | All JS constructs + TS type declarations/interfaces/typed bindings, React components/hooks, TSX JSX events, Next.js App/Pages routes |
| **A — Full Priority** | `python` | `.py`, `.pyi` | `tree-sitter` `0.27.0` + `tree-sitter-python` `0.25.0` (ABI 15, offline wheel) | Functions, async functions, classes, methods, decorators, relative/aliased imports, type annotations, class constructors, inheritance, FastAPI routes/routers, SQLAlchemy/SQL evidence |
| **B — Static Structural** | `json`, `jsonc`, `html`, `css`, `sql`, `yaml`, `toml`, `config` | `.json`, `.jsonc`, `.html`, `.htm`, `.css`, `.scss`, `.sql`, `.yml`, `.yaml`, `.toml`, `.ini`, `.cfg`, `.conf` (plus `tsconfig*.json`, `jsconfig*.json`, `package.json`, `.env.example`, `.env.sample`, `.env.template`) | Offline pure-Python parsers (`json`, comment-stripping JSONC, HTML/CSS/SQL/YAML/TOML pattern scanners) | Package roots, `tsconfig`/`jsconfig` aliases, SQL `FROM`/`JOIN`/`INTO`/`UPDATE` tables (`DATA_ENTITY`), config/YAML/TOML key names (never secret values), FTS5 identifiers & literals |
| **C — Lexical Search** | `markdown`, `text`, `shell`, `go`, `java`, `rust`, `c`, `cpp`, `csharp`, `php`, `ruby`, `kotlin`, `swift`, `dart`, `other` | `.md`, `.txt`, `.sh`, `.go`, `.java`, `.rs`, `.c`, `.h`, `.cpp`, `.hpp`, `.cs`, `.php`, `.rb`, `.kt`, `.swift`, `.dart`, etc. | Identifier/literal tokenizer + encoding observer (`utf-8` / BOM / latin-1 fallback flag) | Byte-exact CAS archival (`100.0%` recovery) + weighted FTS5 lexical indexing (`path`, `identifiers`, `literals`, `body`); no speculative semantic edges fabricated |

## Verified Real-Repository Language Breakdown (`extraction_metrics.json`)

| Repository | Indexed + Partial | Level A (JS/JSX/TS/TSX/Py) | Level B (JSON/JSONC/HTML/CSS/YAML/TOML/Cfg) | Level C (Markdown/Text/Shell) | Partial Files | Failed Files |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `express` | 209 | 142 (`142` JS) | 15 (`1` cfg, `4` css, `8` html, `1` json, `1` yaml) | 52 (`4` md, `48` txt) | 0 | 0 |
| `mocha` | 644 | 483 (`471` JS, `12` TS) | 39 (`3` cfg, `2` css, `2` html, `20` json, `5` jsonc, `2` toml, `5` yaml) | 122 (`83` md, `39` txt) | 4 | 0 |
| `zod` | 664 | 525 (`6` JS, `34` TSX, `485` TS) | 52 (`7` cfg, `2` css, `2` html, `25` json, `13` jsonc, `3` yaml) | 87 (`46` md, `1` sh, `40` txt) | 4 | 0 |
| `zustand` | 77 | 52 (`8` JS, `8` JSX, `13` TSX, `23` TS) | 16 (`2` cfg, `3` css, `2` html, `5` json, `2` jsonc, `2` yaml) | 9 (`4` md, `5` txt) | 5 | 0 |
| `cmdk` | 68 | 36 (`2` JS, `21` TSX, `13` TS) | 22 (`2` cfg, `9` css, `6` json, `3` jsonc, `2` yaml) | 10 (`4` md, `6` txt) | 0 | 0 |
| `click` | 165 | 91 (`91` Py) | 16 (`3` cfg, `11` toml, `2` yaml) | 58 (`40` md, `18` txt) | 0 | 0 |
| `fastapi` | 3075 | 1248 (`1244` Py, `4` JS) | 24 (`1` cfg, `3` css, `5` html, `1` toml, `14` yaml) | 1803 (`1737` md, `5` sh, `61` txt) | 0 | 0 |
| `cypress-realworld-app` | 210 | 168 (`5` JS, `69` TSX, `94` TS) | 18 (`1` cfg, `2` html, `11` json, `3` jsonc, `1` yaml) | 24 (`2` md, `22` txt) | 0 | 0 |

*(Note: `Partial Files` are counted separately from `INDEXED` in `inventory_audit.json` (`mocha`: 640 indexed + 4 partial; `zod`: 660 indexed + 4 partial; `zustand`: 72 indexed + 5 partial). Both `INDEXED` and `PARTIAL` files have CAS byte-exact archival and FTS5 lexical indexing.)*

## Offline Constraint Note
`tree-sitter-language-pack 2.2.0` exists in `.venv` metadata from dependency inspection, but is **never imported or invoked** during Phase 1 indexing because it performs on-demand HTTP grammar downloads at runtime. Adding another offline grammar in the future requires registering its bundled grammar loader and strategy class in `LanguageRegistry`.
