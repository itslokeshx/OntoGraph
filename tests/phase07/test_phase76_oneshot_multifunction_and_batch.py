from __future__ import annotations

import asyncio
import json
from pathlib import Path

from mcp.client import Client

from ontograph.context_packing.excerpts import compact_verbose_docstrings
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import build_mcp_server


def test_compact_verbose_docstrings_python_and_ts() -> None:
    py_src = "\n".join(
        [
            "def compute_rate(x: int) -> int:",
            '    """Compute billing rate with tiered discounts.',
            "    Line 2 of verbose docs.",
            "    Line 3 of verbose docs.",
            "    Line 4 of verbose docs.",
            "    Line 5 of verbose docs.",
            "    Line 6 of verbose docs.",
            '    """',
            "    if x <= 0:",
            "        return 0",
            "    return x * 2",
        ]
    )
    comp_py = compact_verbose_docstrings(py_src, line_start=10, hash_comments=True)
    assert "# ... doc L11-L17 (7 lines):" in comp_py
    assert "if x <= 0:" in comp_py
    assert "return x * 2" in comp_py

    ts_src = "\n".join(
        [
            "export function routeOrder(a: string, b: string): number {",
            "  /**",
            "   * Compares route specificity.",
            "   * Extra explanation line 1.",
            "   * Extra explanation line 2.",
            "   * Extra explanation line 3.",
            "   * Extra explanation line 4.",
            "   */",
            "  if (a === b) return 0;",
            "  return a.length - b.length;",
            "}",
        ]
    )
    comp_ts = compact_verbose_docstrings(ts_src, line_start=20, hash_comments=False)
    assert "/* ... doc L21-L27 (7 lines):" in comp_ts
    assert "if (a === b) return 0;" in comp_ts
    assert "return a.length - b.length;" in comp_ts


def test_markdown_omits_tests_when_disabled_and_batches_inspect_symbol(tmp_path: Path) -> None:
    repo = tmp_path / "app"
    repo.mkdir()
    (repo / "pricing.py").write_text(
        "\n".join(
            [
                "def normalize_coupon(code: str) -> str:",
                "    return code.strip().upper()",
                "",
                "def apply_coupon_discount(amount: int, code: str) -> int:",
                "    norm = normalize_coupon(code)",
                "    if norm == 'HALF':",
                "        return amount // 2",
                "    return amount",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "checkout.py").write_text(
        "\n".join(
            [
                "from pricing import apply_coupon_discount",
                "",
                "def finalize_order_total(amount: int, code: str) -> int:",
                "    if amount < 0:",
                "        raise ValueError('negative amount')",
                "    return apply_coupon_discount(amount, code)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    tdir = repo / "tests"
    tdir.mkdir()
    (tdir / "test_pricing.py").write_text(
        "\n".join(
            [
                "from pricing import apply_coupon_discount",
                "",
                "def test_apply_coupon_discount():",
                "    assert apply_coupon_discount(100, 'half') == 50",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cdir = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cdir))

    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cdir,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="fast",
        default_budget="deep",
    )
    srv, state = build_mcp_server(cfg)

    async def _run() -> None:
        async with Client(srv) as client:
            tools = await client.list_tools()
            schema_bytes = sum(
                len(json.dumps(t.input_schema, separators=(",", ":")))
                + len(t.description or "")
                for t in tools.tools
            )
            assert schema_bytes < 2500

            r_bug = await client.call_tool(
                "locate_bug",
                {
                    "query": "apply_coupon_discount returns wrong total during checkout",
                    "include_tests": False,
                    "budget": "deep",
                },
            )
            txt = r_bug.content[0].text
            assert "## Tests" not in txt
            assert "test_pricing.py" not in txt
            assert "apply_coupon_discount" in txt

            r_batch = await client.call_tool(
                "inspect_symbol",
                {"symbols": ["normalize_coupon", "finalize_order_total"], "include_deps": True},
            )
            btxt = r_batch.content[0].text
            assert "normalize_coupon" in btxt
            assert "finalize_order_total" in btxt
            assert len(txt.encode("utf-8")) <= 9_800

    try:
        asyncio.run(_run())
    finally:
        state.close()


def test_markdown_inline_cap_prevents_client_spill() -> None:
    from ontograph.context_packing.markdown_renderer import (
        MAX_INLINE_MARKDOWN_BYTES,
        render_pack_markdown,
    )

    big_span = "\n".join(f"    x_{i} = compute_step_{i}(payload, state)" for i in range(120))
    doc = {
        "v": "ontograph-pack-v1",
        "type": "bug_localization",
        "st": "OK",
        "ranker": "compact_gnn",
        "paths": ["a.py", "b.py"],
        "items": [
            {
                "rk": 1,
                "p": 0,
                "ls": 1,
                "le": 120,
                "primary": True,
                "complete": True,
                "ex": big_span,
                "spans": [
                    {"ls": 130, "le": 250, "sym": "helper_1", "complete": True, "ex": big_span},
                    {"ls": 260, "le": 380, "sym": "helper_2", "complete": True, "ex": big_span},
                ],
            },
            {
                "rk": 2,
                "p": 1,
                "ls": 1,
                "le": 120,
                "complete": True,
                "ex": big_span,
            },
        ],
        "outline": [[0, f"fn_{i}", i * 10, i * 10 + 5] for i in range(20)],
    }
    rendered = render_pack_markdown(doc, omit_tests=True)
    assert len(rendered.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
    assert "a.py:1-120 [PRIMARY, COMPLETE]" in rendered
