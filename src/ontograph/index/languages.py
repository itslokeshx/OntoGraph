"""Language support registry (Level A P0, Level B static, Level C lexical)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tree_sitter
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript


@dataclass(frozen=True)
class LanguageSpec:
    """Declarative language registration and capability contract."""

    language_id: str
    support_level: str  # "A" | "B" | "C"
    extensions: tuple[str, ...]
    filenames: tuple[str, ...] = ()
    parser_strategy: str = "lexical"  # "tree_sitter" | "static" | "lexical"
    symbol_strategy: str = "none"
    import_strategy: str = "none"
    call_strategy: str = "none"
    frameworks: tuple[str, ...] = ()
    fallback_behavior: str = "fts_only"
    grammar_loader: Callable[[], tree_sitter.Language] | None = None
    parser_version: str = "builtin"
    tags_language: str | None = None


def _js_lang() -> tree_sitter.Language:
    return tree_sitter.Language(tree_sitter_javascript.language())


def _ts_lang() -> tree_sitter.Language:
    return tree_sitter.Language(tree_sitter_typescript.language_typescript())


def _tsx_lang() -> tree_sitter.Language:
    return tree_sitter.Language(tree_sitter_typescript.language_tsx())


def _py_lang() -> tree_sitter.Language:
    return tree_sitter.Language(tree_sitter_python.language())


LANGUAGE_SPECS: tuple[LanguageSpec, ...] = (
    # LEVEL A — FULL PRIORITY
    LanguageSpec(
        language_id="javascript",
        support_level="A",
        extensions=(".js", ".mjs", ".cjs"),
        parser_strategy="tree_sitter",
        symbol_strategy="js_ts_ast",
        import_strategy="esm_cjs_tsconfig",
        call_strategy="scope_receiver_v1",
        frameworks=("express", "react", "nextjs"),
        fallback_behavior="fts_and_partial_facts",
        grammar_loader=_js_lang,
        parser_version="tree-sitter-javascript@0.25.0+members2",
    ),
    LanguageSpec(
        language_id="jsx",
        support_level="A",
        extensions=(".jsx",),
        parser_strategy="tree_sitter",
        symbol_strategy="js_ts_ast",
        import_strategy="esm_cjs_tsconfig",
        call_strategy="scope_receiver_v1",
        frameworks=("react", "nextjs"),
        fallback_behavior="fts_and_partial_facts",
        grammar_loader=_js_lang,
        parser_version="tree-sitter-javascript@0.25.0+members2",
    ),
    LanguageSpec(
        language_id="typescript",
        support_level="A",
        extensions=(".ts", ".mts", ".cts"),
        parser_strategy="tree_sitter",
        symbol_strategy="js_ts_ast",
        import_strategy="esm_cjs_tsconfig",
        call_strategy="scope_receiver_v1",
        frameworks=("express", "nextjs", "prisma"),
        fallback_behavior="fts_and_partial_facts",
        grammar_loader=_ts_lang,
        parser_version="tree-sitter-typescript@0.23.2+members2",
    ),
    LanguageSpec(
        language_id="tsx",
        support_level="A",
        extensions=(".tsx",),
        parser_strategy="tree_sitter",
        symbol_strategy="js_ts_ast",
        import_strategy="esm_cjs_tsconfig",
        call_strategy="scope_receiver_v1",
        frameworks=("react", "nextjs"),
        fallback_behavior="fts_and_partial_facts",
        grammar_loader=_tsx_lang,
        parser_version="tree-sitter-typescript@0.23.2+members2",
    ),
    LanguageSpec(
        language_id="python",
        support_level="A",
        extensions=(".py", ".pyi"),
        parser_strategy="tree_sitter",
        symbol_strategy="python_ast",
        import_strategy="python_pkg_import",
        call_strategy="scope_receiver_v1",
        frameworks=("fastapi", "sqlalchemy"),
        fallback_behavior="fts_and_partial_facts",
        grammar_loader=_py_lang,
        parser_version="tree-sitter-python@0.25.0",
    ),
    # LEVEL B — STATIC STRUCTURAL EVIDENCE (zero-network pure Python parsers)
    LanguageSpec(
        language_id="jsonc",
        support_level="B",
        extensions=(".jsonc",),
        filenames=("tsconfig.json", "jsconfig.json"),
        parser_strategy="static",
        symbol_strategy="config_keys",
        import_strategy="alias_config",
        frameworks=("tsconfig",),
        fallback_behavior="fts_only",
        parser_version="stdlib+jsonc",
    ),
    LanguageSpec(
        language_id="json",
        support_level="B",
        extensions=(".json",),
        parser_strategy="static",
        symbol_strategy="package_manifest_and_keys",
        frameworks=("npm", "prisma"),
        fallback_behavior="fts_only",
        parser_version="stdlib",
    ),
    LanguageSpec(
        language_id="html",
        support_level="B",
        extensions=(".html", ".htm"),
        parser_strategy="static",
        symbol_strategy="dom_ids_and_handlers",
        fallback_behavior="fts_only",
        parser_version="stdlib-html",
    ),
    LanguageSpec(
        language_id="css",
        support_level="B",
        extensions=(".css", ".scss"),
        parser_strategy="static",
        symbol_strategy="css_selectors",
        fallback_behavior="fts_only",
        parser_version="static-css",
    ),
    LanguageSpec(
        language_id="sql",
        support_level="B",
        extensions=(".sql",),
        parser_strategy="static",
        symbol_strategy="sql_tables",
        fallback_behavior="fts_only",
        parser_version="static-sql",
    ),
    LanguageSpec(
        language_id="yaml",
        support_level="B",
        extensions=(".yaml", ".yml"),
        parser_strategy="static",
        symbol_strategy="config_keys",
        fallback_behavior="fts_only",
        parser_version="static-yaml",
    ),
    LanguageSpec(
        language_id="toml",
        support_level="B",
        extensions=(".toml",),
        parser_strategy="static",
        symbol_strategy="config_keys",
        fallback_behavior="fts_only",
        parser_version="stdlib-tomllib",
    ),
    LanguageSpec(
        language_id="config",
        support_level="B",
        extensions=(".ini", ".cfg", ".conf", ".prisma"),
        filenames=(".env.example", ".env.sample", ".env.template", ".gitignore"),
        parser_strategy="static",
        symbol_strategy="config_keys",
        fallback_behavior="fts_only",
        parser_version="static-config",
    ),
    # LEVEL C IN CORE — UPGRADED TO EFFECTIVE LEVEL "T" WHEN OPTIONAL [grammars] IS INSTALLED
    LanguageSpec(
        "java", "C", (".java",), parser_version="tslp-tags-v1", tags_language="java"
    ),
    LanguageSpec("go", "C", (".go",), parser_version="tslp-tags-v1", tags_language="go"),
    LanguageSpec("rust", "C", (".rs",), parser_version="tslp-tags-v1", tags_language="rust"),
    LanguageSpec("c", "C", (".c", ".h"), parser_version="tslp-tags-v1", tags_language="c"),
    LanguageSpec(
        "cpp",
        "C",
        (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"),
        parser_version="tslp-tags-v1",
        tags_language="cpp",
    ),
    LanguageSpec("csharp", "C", (".cs",), parser_version="tslp-tags-v1", tags_language="csharp"),
    LanguageSpec("php", "C", (".php",), parser_version="tslp-tags-v1", tags_language="php"),
    LanguageSpec("ruby", "C", (".rb",), parser_version="tslp-tags-v1", tags_language="ruby"),
    LanguageSpec(
        "kotlin", "C", (".kt", ".kts"), parser_version="tslp-tags-v1", tags_language="kotlin"
    ),
    LanguageSpec(
        "swift", "C", (".swift",), parser_version="tslp-tags-v1", tags_language="swift"
    ),
    LanguageSpec("dart", "C", (".dart",), parser_version="tslp-tags-v1", tags_language="dart"),
    LanguageSpec("shell", "C", (".sh", ".bash", ".zsh")),
    LanguageSpec("markdown", "C", (".md", ".mdx", ".rst")),
    LanguageSpec(
        "text",
        "C",
        (".txt", ".csv", ".tsv", ".xml", ".svg"),
        filenames=("README", "LICENSE", "Makefile", "Dockerfile"),
    ),
)


class LanguageRegistry:
    """Registry mapping extensions and filenames to language specs and Tree-sitter parsers."""

    def __init__(self, specs: tuple[LanguageSpec, ...] = LANGUAGE_SPECS) -> None:
        self._by_id: dict[str, LanguageSpec] = {spec.language_id: spec for spec in specs}
        self._by_ext: dict[str, LanguageSpec] = {}
        self._by_name: dict[str, LanguageSpec] = {}
        for spec in specs:
            for ext in spec.extensions:
                self._by_ext[ext.lower()] = spec
            for name in spec.filenames:
                self._by_name[name.lower()] = spec
        self._languages: dict[str, tree_sitter.Language] = {}

    def get(self, language_id: str) -> LanguageSpec | None:
        return self._by_id.get(language_id)

    def all_specs(self) -> tuple[LanguageSpec, ...]:
        return tuple(self._by_id.values())

    def detect(self, rel_path: str) -> LanguageSpec | None:
        """Detect language from normalized relative path (filenames take precedence over suffix)."""
        p = Path(rel_path)
        name = p.name.lower()
        if name in self._by_name:
            return self._by_name[name]
        # Handle multi-part suffixes such as .d.ts
        if name.endswith(".d.ts"):
            return self._by_id["typescript"]
        suffix = p.suffix.lower()
        if suffix in self._by_ext:
            return self._by_ext[suffix]
        return None

    def load_tree_sitter_language(self, language_id: str) -> tree_sitter.Language:
        """Load and cache a compiled offline Tree-sitter Language object."""
        if language_id in self._languages:
            return self._languages[language_id]
        spec = self._by_id.get(language_id)
        if spec is None or spec.grammar_loader is None:
            raise ValueError(f"No bundled Tree-sitter grammar for {language_id!r}")
        lang = spec.grammar_loader()
        self._languages[language_id] = lang
        return lang

    def doctor_capabilities(self) -> list[dict[str, Any]]:
        """Verify ABI compatibility and parse smoke tests for registered languages."""
        smoke_samples = {
            "javascript": b"export function ok(x) { return x + 1; }\n",
            "jsx": (
                b"export function Btn({onClick}) "
                b"{ return <button onClick={onClick}>Go</button>; }\n"
            ),
            "typescript": b"export function ok(x: number): number { return x + 1; }\n",
            "tsx": (
                b"export const Btn = ({onClick}: {onClick: () => void}) => "
                b"<button onClick={onClick}>Go</button>;\n"
            ),
            "python": b"def ok(x: int) -> int:\n    return x + 1\n",
        }
        report: list[dict[str, Any]] = []
        for spec in self._by_id.values():
            entry: dict[str, Any] = {
                "language_id": spec.language_id,
                "support_level": spec.support_level,
                "parser_strategy": spec.parser_strategy,
                "parser_version": spec.parser_version,
                "extensions": list(spec.extensions),
                "frameworks": list(spec.frameworks),
            }
            if spec.grammar_loader is not None:
                try:
                    lang = self.load_tree_sitter_language(spec.language_id)
                    parser = tree_sitter.Parser(lang)
                    sample = smoke_samples.get(spec.language_id, b"")
                    tree = parser.parse(sample)
                    entry["abi_version"] = lang.abi_version
                    entry["smoke_ok"] = not tree.root_node.has_error
                    entry["root_kind"] = tree.root_node.type
                except Exception as exc:  # pragma: no cover - defensive
                    entry["smoke_ok"] = False
                    entry["error"] = str(exc)
            elif spec.tags_language is not None:
                from ontograph.extractors.universal_tags import probe_tags_language

                probe = probe_tags_language(spec.tags_language)
                entry.update(probe)
                entry["effective_support_level"] = "T" if probe.get("tags_available") else "C"
                entry["smoke_ok"] = True
            else:
                entry["smoke_ok"] = True
            report.append(entry)
        return report


DEFAULT_REGISTRY = LanguageRegistry()
