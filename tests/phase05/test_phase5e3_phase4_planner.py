from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.context_packing.budget import estimate_tokens_conservative, serialize_compact_json
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs


def _doc(res: Any) -> dict[str, Any]:
    if isinstance(res.structured_content, dict):
        return dict(res.structured_content)
    return dict(json.loads(str(getattr(res.content[0], "text", "{}"))))


def _assert_budget(doc: dict[str, Any]) -> None:
    raw = serialize_compact_json(doc)
    tok = doc["tok"]
    assert tok["b"] == len(raw) <= tok["bcap"]
    assert tok["t"] == estimate_tokens_conservative(raw) <= tok["tcap"]


def _make_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_planner_marginal_utility_beats_ordered_greedy_on_multifile_contract() -> None:
    from ontograph.context_packing.excerpts import EvidenceSpan
    from ontograph.context_packing.planner import (
        PlanCandidate,
        compare_planner_variants,
        plan_evidence_bundle,
    )

    cands = [
        PlanCandidate(
            key="client.ts:sendCoupon",
            path="client.ts",
            span=EvidenceSpan(
                path="client.ts",
                qualname="sendCoupon",
                line_start=1,
                line_end=10,
                text=(
                    "export function sendCoupon(code) {\n"
                    "  return fetch('/api/coupon', { body: JSON.stringify({ couponCode: code }) });"
                    "\n}"
                ),
                complete=True,
            ),
            concepts=frozenset({"coupon", "checkout", "send"}),
            file_rank=1,
            connected=True,
            is_primary=True,
        ),
        PlanCandidate(
            key="client.ts:formatHelper",
            path="client.ts",
            span=EvidenceSpan(
                path="client.ts",
                qualname="formatHelper",
                line_start=20,
                line_end=50,
                text=(
                    "export function formatHelper(x) {\n"
                    + ("  const pad = 'coupon checkout';\n" * 4)
                    + "  return x;\n}"
                ),
                complete=True,
            ),
            concepts=frozenset({"coupon", "checkout"}),
            file_rank=1,
            connected=False,
        ),
        PlanCandidate(
            key="route.ts:POST",
            path="route.ts",
            span=EvidenceSpan(
                path="route.ts",
                qualname="POST",
                line_start=1,
                line_end=12,
                text=(
                    "export async function POST(req) {\n"
                    "  const body = await req.json();\n"
                    "  const disc = body.coupon_code ? 10 : 0;\n"
                    "  return { discount: disc };\n}"
                ),
                complete=True,
            ),
            concepts=frozenset({"coupon", "discount", "zero"}),
            file_rank=3,
            connected=True,
        ),
    ]
    plan = plan_evidence_bundle(cands, max_evidence_bytes=450)
    selected_keys = [c.key for c in plan.selected_spans]
    assert "client.ts:sendCoupon" in selected_keys
    assert "route.ts:POST" in selected_keys
    assert "client.ts:formatHelper" not in selected_keys

    cmp = compare_planner_variants(cands, max_evidence_bytes=450)
    assert cmp["marginal"]["covered_concepts"] > cmp["ordered_greedy"]["covered_concepts"]


def test_conditional_outline_omitted_on_simple_case_and_present_when_unseen_remain(
    tmp_path: Path,
) -> None:
    repo_simple, cache_simple = _make_repo(
        tmp_path,
        "simple_p4",
        {
            "math_only.py": (
                "def divide_safe(a: float, b: float) -> float:\n"
                "    if b == 0:\n"
                "        raise ZeroDivisionError('zero_divisor_error')\n"
                "    return a / b\n"
            )
        },
    )
    st_s = MCPAppState(
        MCPServerConfig(
            workspace=repo_simple,
            cache_dir=cache_simple,
            auto_index=False,
            live_sync=False,
            default_bug_mode="light",
        )
    )
    try:
        d_s = _doc(
            handle_locate_bug(
                st_s, LocateBugArgs(query="zero_divisor_error divide_safe", mode="light")
            )
        )
        _assert_budget(d_s)
        assert "outline" not in d_s
    finally:
        st_s.close()

    many_fns = [
        "def tx_primary_guard(conn):",
        "    if conn.broken_tx:",
        "        raise RuntimeError('broken_tx_block')",
        "    return True",
        "",
    ]
    for i in range(1, 8):
        many_fns.extend(
            [
                f"def tx_helper_{i}(conn):",
                "    if conn.broken_tx:",
                f"        conn.log_{i} = 'broken_tx_block_detail_{i}_' + ('x' * 120)",
                f"        conn.state_{i} = 'rollback_{i}_' + ('y' * 120)",
                "        return False",
                "    return True",
                "",
            ]
        )
    repo_complex, cache_complex = _make_repo(
        tmp_path,
        "complex_p4",
        {
            "db/tx.py": "\n".join(many_fns) + "\n",
            "db/block.py": (
                "from db.tx import tx_primary_guard\n\n"
                "def run_atomic_block(conn):\n"
                "    if not tx_primary_guard(conn):\n"
                "        conn.needs_rollback = True\n"
                "    return conn\n\n"
                "def exit_atomic_block(conn, exc):\n"
                "    if exc is not None:\n"
                "        conn.needs_rollback = True\n"
                "    return False\n"
            ),
        },
    )
    st_c = MCPAppState(
        MCPServerConfig(
            workspace=repo_complex,
            cache_dir=cache_complex,
            auto_index=False,
            live_sync=False,
            default_bug_mode="light",
        )
    )
    try:
        d_bal = _doc(
            handle_locate_bug(
                st_c,
                LocateBugArgs(
                    query="broken_tx_block needs_rollback exit_atomic_block tx_helper",
                    mode="light",
                    budget="balanced",
                ),
            )
        )
        _assert_budget(d_bal)
        outline = d_bal.get("outline") or []
        assert 2 <= len(outline) <= 6
        outline_bytes = len(serialize_compact_json({"outline": outline}))
        assert outline_bytes <= 480

        delivered_ranges: set[tuple[int, int, int]] = set()
        for it in d_bal["items"]:
            if "ex" in it and it.get("complete"):
                delivered_ranges.add((it["p"], it["ls"], it["le"]))
        for rec in outline:
            assert (rec[0], rec[2], rec[3]) not in delivered_ranges

        d_min = _doc(
            handle_locate_bug(
                st_c,
                LocateBugArgs(
                    query="broken_tx_block needs_rollback exit_atomic_block tx_helper",
                    mode="light",
                    budget="minimal",
                ),
            )
        )
        _assert_budget(d_min)
        d_deep = _doc(
            handle_locate_bug(
                st_c,
                LocateBugArgs(
                    query="broken_tx_block needs_rollback exit_atomic_block tx_helper",
                    mode="light",
                    budget="deep",
                ),
            )
        )
        _assert_budget(d_deep)

        prim_deep = next(d_deep["paths"][it["p"]] for it in d_deep["items"] if it.get("primary"))
        prim_min = next(d_min["paths"][it["p"]] for it in d_min["items"] if it.get("primary"))
        assert prim_deep == prim_min

        d_bal2 = _doc(
            handle_locate_bug(
                st_c,
                LocateBugArgs(
                    query="broken_tx_block needs_rollback exit_atomic_block tx_helper",
                    mode="light",
                    budget="balanced",
                ),
            )
        )
        strip_a = {k: v for k, v in d_bal.items() if k not in ("cont", "tok")}
        strip_b = {k: v for k, v in d_bal2.items() if k not in ("cont", "tok")}
        assert strip_a == strip_b

        d_tiny = _doc(
            handle_locate_bug(
                st_c,
                LocateBugArgs(
                    query="broken_tx_block needs_rollback exit_atomic_block tx_helper",
                    mode="light",
                    budget=140,
                ),
            )
        )
        _assert_budget(d_tiny)
    finally:
        st_c.close()
