from __future__ import annotations

from pathlib import Path

from ontograph.config import IndexPolicy
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.retrieval.lexical import (
    _extract_doc_tokens,
    _field_mask,
    expand_query_morph_variants,
)


def test_fast_field_mask_bit_identical_parity_on_large_docs() -> None:
    filler = "\n".join(f"const fillerVariable{i} = computeSomething({i});" for i in range(180))
    doc = (
        filler
        + "\n"
        + "def getHTTPResponse(event_filter_tree, userId, parseJSONObject):\n"
        + "    deadLetterQueueMetrics = load_more_rows(offset_cursor)\n"
        + "    unmatched_superstring = 'myfiltervalue'\n"
        + "    return deadLetterQueueMetrics\n"
    )
    assert len(doc) > 2048
    terms = (
        "http",
        "response",
        "filter",
        "tree",
        "user",
        "json",
        "object",
        "letter",
        "queue",
        "metrics",
        "offset",
        "cursor",
        "myfilter",
        "nonexistent",
        "rows",
    )
    variants = [(t, tuple(v.lower() for v in expand_query_morph_variants(t))) for t in terms]
    expected_tokens = _extract_doc_tokens(doc)
    expected_mask = sum(
        1 << i for i, (_, vs) in enumerate(variants) if any(v in expected_tokens for v in vs)
    )
    actual_mask = _field_mask(doc, variants, b"parity_scope")
    assert actual_mask == expected_mask


def test_bug_engine_reuses_cached_graph_across_calls(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def handle_payment(x):\n    return x + 1\n", encoding="utf-8")
    cache = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        default_bug_mode="light",
    )
    st = MCPAppState(cfg)
    try:
        assert st._cached_graph is None
        handle_locate_bug(st, LocateBugArgs(query="handle_payment"))
        first_graph = st._cached_graph
        assert first_graph is not None
        handle_locate_bug(st, LocateBugArgs(query="handle_payment"))
        assert st._cached_graph is first_graph
    finally:
        st.close()
