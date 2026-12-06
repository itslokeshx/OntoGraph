from __future__ import annotations

from functools import lru_cache
import importlib.metadata
from hashlib import sha256
from pathlib import Path
import logging
from typing import Any, Iterable

import tree_sitter
import tree_sitter_language_pack as tslp

from indexer.models import GrammarUnavailable

logger = logging.getLogger(__name__)


def installed_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for pkg in ("tree-sitter", "tree-sitter-language-pack"):
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            logger.debug("package metadata missing for %s", pkg)
            versions[pkg] = "unknown"
    return versions


@lru_cache(maxsize=128)
def _trusted_digest(path: Path, size: int, modified: int) -> str:
    return sha256(path.read_bytes()).hexdigest()


def analysis_fingerprint() -> str:
    # Raw source is always hashed. Metadata caching here concerns trusted installation files only.
    root = Path(__file__).parent
    libraries = Path(tslp.cache_dir())
    inputs = sorted((*root.glob("*.py"), *root.glob("*.cjs"), *root.glob("*.java"), *libraries.glob("*.so")))
    h = sha256()
    for path in inputs:
        st = path.stat()
        h.update(path.name.encode() + b"\0" + _trusted_digest(path, st.st_size, st.st_mtime_ns).encode())
    return h.hexdigest()


def grammar_cache_info() -> dict[str, Any]:
    return {
        "mode": "cache-only (doctor --prefetch installs grammars)",
        "cache_dir": str(tslp.cache_dir()),
        "downloaded": sorted(tslp.downloaded_languages()),
    }


def has_grammar(grammar: str) -> bool:
    try:
        return bool(tslp.has_language(grammar))
    except Exception as exc:
        logger.warning("has_language failed for %s: %s", grammar, exc)
        return False


@lru_cache(maxsize=64)
def get_language(grammar: str) -> tree_sitter.Language:
    try:
        return tslp.get_language_cache_only(grammar)
    except Exception as exc:
        logger.warning("failed loading language %s: %s", grammar, exc)
        raise GrammarUnavailable(f"{grammar}: {exc}") from exc


@lru_cache(maxsize=64)
def get_parser(grammar: str) -> tree_sitter.Parser:
    try:
        return tree_sitter.Parser(get_language(grammar))
    except Exception as exc:
        logger.warning("failed loading parser %s: %s", grammar, exc)
        raise GrammarUnavailable(f"{grammar}: {exc}") from exc


def parse_bytes(grammar: str, data: bytes) -> tree_sitter.Tree:
    parser = get_parser(grammar)
    try:
        return parser.parse(data)
    except Exception as exc:
        logger.warning("parse failed for grammar %s: %s", grammar, exc)
        raise GrammarUnavailable(f"parse failed for {grammar}: {exc}") from exc


def node_kind_exists(grammar: str, kind: str) -> bool:
    language = get_language(grammar)
    node_id = language.id_for_node_kind(kind, True)
    return node_id is not None and node_id > 0


def clear_parser_cache() -> None:
    get_parser.cache_clear()
    get_language.cache_clear()


def prefetch_grammars(grammars: Iterable[str]) -> dict[str, str | None]:
    unique = sorted(set(grammars))
    results: dict[str, str | None] = {}
    if unique:
        try:
            tslp.download(unique)
        except Exception as exc:
            logger.warning("bulk grammar download reported error: %s", exc)
    for grammar in unique:
        try:
            get_parser(grammar)
            results[grammar] = None
        except GrammarUnavailable as exc:
            results[grammar] = str(exc)
    return results
