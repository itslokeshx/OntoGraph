"""Public structural extraction entry point dispatching Level A, B, and C files."""

from __future__ import annotations

from ontograph.extractors.base import ExtractionResult
from ontograph.extractors.javascript import extract_js_ts_tree
from ontograph.extractors.python import extract_python_tree
from ontograph.extractors.typescript import extract_typescript_tree
from ontograph.extractors.web import extract_level_b
from ontograph.index.inventory import ParseStatus
from ontograph.index.languages import DEFAULT_REGISTRY, LanguageRegistry


def parse(
    source_bytes: bytes,
    language: str,
    path: str,
    registry: LanguageRegistry = DEFAULT_REGISTRY,
) -> ExtractionResult:
    """Extract structural facts for any eligible file, degrading safely on syntax/unknown inputs."""
    spec = registry.get(language)
    if spec is None:
        return ExtractionResult(
            path=path,
            language=language,
            parse_status=ParseStatus.SKIPPED,
        )

    if spec.support_level == "C":
        if spec.tags_language is not None:
            from ontograph.extractors.universal_tags import (
                extract_universal_tags,
                is_universal_tags_available,
            )

            if is_universal_tags_available():
                return extract_universal_tags(source_bytes, language, path, spec.tags_language)
        return ExtractionResult(
            path=path,
            language=language,
            parse_status=ParseStatus.SKIPPED,
        )

    if spec.support_level == "B":
        return extract_level_b(source_bytes, language, path)

    ts_lang = registry.load_tree_sitter_language(language)
    if language in ("javascript", "jsx"):
        return extract_js_ts_tree(source_bytes, language, path, ts_lang)
    if language in ("typescript", "tsx"):
        return extract_typescript_tree(source_bytes, language, path, ts_lang)
    if language == "python":
        return extract_python_tree(source_bytes, path, ts_lang)

    return ExtractionResult(path=path, language=language, parse_status=ParseStatus.SKIPPED)
