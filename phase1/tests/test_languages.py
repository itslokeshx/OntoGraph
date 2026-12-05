from __future__ import annotations

import pytest

from indexer.languages import LANGUAGE_CONFIGS, TEXT_LANGUAGE, language_for_path
from indexer.models import GrammarUnavailable
from indexer.parsing import get_parser, node_kind_exists


@pytest.mark.parametrize("lang_name", sorted(LANGUAGE_CONFIGS))
def test_configured_language_grammar_and_node_kinds(lang_name: str) -> None:
    cfg = LANGUAGE_CONFIGS[lang_name]
    if cfg.tier == "file":
        assert cfg.function_types == ()
        return

    try:
        parser = get_parser(cfg.grammar)
    except GrammarUnavailable:
        if cfg.tier == "full":
            pytest.fail(f"full-tier grammar unavailable: {cfg.grammar}")
        return

    assert parser is not None
    all_kinds = (
        cfg.function_types
        + cfg.class_types
        + cfg.import_types
        + cfg.call_types
        + cfg.binding_function_types
        + cfg.identifier_types
        + cfg.member_types
    )
    missing = [kind for kind in all_kinds if not node_kind_exists(cfg.grammar, kind)]
    assert missing == [], f"{lang_name} ({cfg.grammar}) invalid node kinds: {missing}"


def test_full_tier_languages_present() -> None:
    full = {name for name, cfg in LANGUAGE_CONFIGS.items() if cfg.tier == "full"}
    assert full == {
        "python",
        "javascript",
        "typescript",
        "tsx",
        "java",
        "go",
        "cpp",
        "rust",
    }


def test_extension_lookup_and_default() -> None:
    assert language_for_path("a/b/mod.py") is LANGUAGE_CONFIGS["python"]
    assert language_for_path("App.tsx") is LANGUAGE_CONFIGS["tsx"]
    assert language_for_path("Main.JAVA") is LANGUAGE_CONFIGS["java"]
    assert language_for_path("README.md") is None
    assert TEXT_LANGUAGE.name == "text"
    assert TEXT_LANGUAGE.tier == "file"
