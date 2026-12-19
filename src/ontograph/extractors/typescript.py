"""TypeScript / TSX Tree-sitter adapter reusing the shared JS/TS CST extractor."""

from __future__ import annotations

import tree_sitter

from ontograph.extractors.base import ExtractionResult
from ontograph.extractors.javascript import extract_js_ts_tree


def extract_typescript_tree(
    source_bytes: bytes,
    language_id: str,
    rel_path: str,
    ts_lang: tree_sitter.Language,
) -> ExtractionResult:
    """Extract structural facts for TypeScript and TSX using their dedicated ABI 14 grammars."""
    return extract_js_ts_tree(source_bytes, language_id, rel_path, ts_lang)
