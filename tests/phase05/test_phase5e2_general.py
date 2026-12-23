"""Generalized cross-codebase regression tests for Phase 5E.2 hardening."""

from __future__ import annotations

from pathlib import Path

from ontograph.api import SyncOptions, find_symbol, pin_snapshot, sync
from ontograph.context_packing.selection import _expand_enclosing_block, _strip_inline_comment
from ontograph.mcp.workspace_resolver import _looks_like_project_root
from ontograph.retrieval.baseline import merge_candidate_channels, rank_candidates
from ontograph.retrieval.contracts import QueryRegime, RetrievalProfile
from ontograph.retrieval.lexical import LexicalHit


def test_strip_inline_comment_preserves_python_floor_div_and_urls() -> None:
    assert _strip_inline_comment("mid = total // 2  # midpoint", hash_comments=True) == (
        "mid = total // 2  "
    )
    assert (
        _strip_inline_comment('url = "http://example.com/a"  # note', hash_comments=True)
        == 'url = "http://example.com/a"  '
    )
    assert (
        _strip_inline_comment(
            'const url = "https://example.com/x"; // comment',
            hash_comments=False,
        )
        == 'const url = "https://example.com/x"; '
    )


def test_expand_enclosing_block_recovers_brace_and_python_functions() -> None:
    java_lines = [
        "package com.example;",
        "class Router {",
        "    String select(String hdr) {",
        "        String a = hdr.trim();",
        "        if (a.isEmpty()) {",
        '            return "default";',
        "        }",
        '        return "ok";',
        "    }",
        "}",
    ]
    s, e = _expand_enclosing_block(java_lines, 6, hash_comments=False)
    assert s <= 5 and e >= 7

    py_lines = [
        "def compute_total(items):",
        "    subtotal = 0",
        "    for item in items:",
        "        subtotal += item",
        "    return subtotal",
        "",
        "def other():",
        "    return 0",
    ]
    ps, pe = _expand_enclosing_block(py_lines, 4, hash_comments=True)
    assert ps == 1 and pe == 5


def test_factory_scope_js_member_assignment_extracted(tmp_path: Path) -> None:
    root, cache = tmp_path / "repo", tmp_path / "cache"
    root.mkdir()
    (root / "factory.js").write_text(
        "function createClient() {\n"
        "  const client = {};\n"
        "  client.dispatch = function (payload) {\n"
        "    return payload;\n"
        "  };\n"
        "  return client;\n"
        "}\n",
        encoding="utf-8",
    )
    sync(root, SyncOptions(cache_dir=cache))
    with pin_snapshot(root, cache_dir=cache) as snap:
        matches = find_symbol(snap, "dispatch")
        assert len(matches) == 1
        assert matches[0].qualname == "createClient.client.dispatch"


def test_examples_and_vendor_ranked_below_primary_source() -> None:
    hits = [
        LexicalHit(
            1, "examples/demo/app.js", "javascript", "s1", "PARSED", -20.0, 1, 1.0,
            ("body",), ("binary",),
        ),
        LexicalHit(
            2, "vendor/lib/buf.js", "javascript", "s2", "PARSED", -19.0, 2, 0.9,
            ("body",), ("binary",),
        ),
        LexicalHit(
            3, "lib/writer.js", "javascript", "s3", "PARSED", -12.0, 3, 0.5,
            ("body",), ("binary",),
        ),
    ]
    pool = merge_candidate_channels(
        exact_matches=[],
        lexical_hits=hits,
        recovery_hits=[],
        semantic_hits=[],
        graph_hits=[],
        corpus_bm25_extra={},
    )
    ranked = rank_candidates(
        pool,
        profile=RetrievalProfile.DEFAULT,
        regime=QueryRegime.ORDINARY_NL,
    )
    assert ranked[0].path == "lib/writer.js"
    assert {c.path for c in ranked[1:]} == {"examples/demo/app.js", "vendor/lib/buf.js"}

    # Explicit mention of "example" keeps example files eligible in primary band.
    hits_exp = [
        LexicalHit(
            1,
            "examples/demo/app.js",
            "javascript",
            "s1",
            "PARSED",
            -20.0,
            1,
            1.0,
            ("path",),
            ("example", "binary"),
        ),
        LexicalHit(
            2, "lib/writer.js", "javascript", "s2", "PARSED", -12.0, 2, 0.5,
            ("body",), ("binary",),
        ),
    ]
    pool_exp = merge_candidate_channels(
        exact_matches=[],
        lexical_hits=hits_exp,
        recovery_hits=[],
        semantic_hits=[],
        graph_hits=[],
        corpus_bm25_extra={},
    )
    ranked_exp = rank_candidates(
        pool_exp,
        profile=RetrievalProfile.DEFAULT,
        regime=QueryRegime.ORDINARY_NL,
    )
    assert ranked_exp[0].path == "examples/demo/app.js"


def test_project_root_marker_check(tmp_path: Path) -> None:
    container = tmp_path / "allowed"
    container.mkdir()
    assert _looks_like_project_root(container) is False

    non_git_proj = container / "pkg"
    non_git_proj.mkdir()
    (non_git_proj / "package.json").write_text("{}", encoding="utf-8")
    assert _looks_like_project_root(non_git_proj) is True


def test_short_file_complete_and_prefix_recovery_excerpt(tmp_path: Path) -> None:
    from ontograph.context_packing.selection import select_spans

    root, cache = tmp_path / "repo", tmp_path / "cache"
    root.mkdir()
    src = (
        "const store = new Map();\n"
        "export function firstFn(k) {\n"
        "  const v = store.get(k) ?? 0;\n"
        "  store.set(k, v + 1);\n"
        "  return v + 1;\n"
        "}\n"
        + "\n".join(f"// filler {i}" for i in range(6))
        + "\nexport function secondFn(k) {\n"
        "  return store.get(k);\n"
        "}\n"
    )
    (root / "svc.js").write_text(src, encoding="utf-8")
    (root / "Router.java").write_text(
        "class Router {\n  String pick(String h) {\n    return h;\n  }\n}\n",
        encoding="utf-8",
    )
    sync(root, SyncOptions(cache_dir=cache))
    with pin_snapshot(root, cache_dir=cache) as snap:
        spans = select_spans(snap, ["svc.js"], {"secondFn"}, {})
        assert len(spans) == 1
        ls, le, text, _red, complete, whole = spans[0].render(
            3000, expand_short_lines=25, expand_short_bytes=900
        )
        assert ls == 1 and le == len(src.splitlines())
        assert "firstFn" in text and "secondFn" in text
        assert complete is True and whole is True

        # Prefix-recovery fallback returns Router.java instead of empty excerpt.
        assert select_spans(snap, ["Router.java"], {"routed"}, {}) == []
        fb_spans = select_spans(
            snap,
            ["Router.java"],
            {"routed"},
            {},
            fallback_paths={"Router.java"},
            recovery_prefixes=("rout",),
        )
        assert len(fb_spans) == 1
        _ls, _le, fb_text, _r, fb_complete, fb_whole = fb_spans[0].render(
            2000, expand_short_lines=25, expand_short_bytes=900
        )
        assert "class Router" in fb_text and fb_complete is True and fb_whole is True
