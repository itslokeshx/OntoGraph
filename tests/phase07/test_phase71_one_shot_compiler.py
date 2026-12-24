from __future__ import annotations

import json
from pathlib import Path

from ontograph.config import IndexPolicy
from ontograph.context_packing.excerpts import EvidenceSpan, fold_oversized_function
from ontograph.context_packing.planner import PlanCandidate, plan_evidence_bundle
from ontograph.context_packing.selection import build_file_skeleton, select_spans
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.retrieval.lexical import tokenize_query_terms
from ontograph.snapshots import pin_snapshot


def test_passive_interface_loses_to_behavioral_function(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "queueLogic.ts").write_text(
        "\n".join(
            [
                "export interface QueueLogicValues {",
                "  queueMetrics: string[];",
                "  queueOffset: number;",
                "  queueHasMore: boolean;",
                "  queueCursor: string;",
                "}",
                "",
                "export function loadMoreQueueRows(offset: number, cursor: string) {",
                "  const nextOffset = offset + 50;",
                "  if (!cursor) {",
                "    return { queueMetrics: [], queueHasMore: false };",
                "  }",
                "  const rows = fetchQueuePage(nextOffset, cursor);",
                "  return { queueMetrics: rows, queueOffset: nextOffset,",
                "    queueHasMore: rows.length > 0 };",
                "}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "generatedTypes.ts").write_text(
        "// @generated DO NOT EDIT\n"
        + "\n".join(
            [
                "export interface QueueMetricsRow { queueOffset: number; queueCursor: string; }",
                "export interface QueueMetricsResponse { queueMetrics: QueueMetricsRow[]; }",
                "export interface QueuePageFilter { queueOffset: number; queueHasMore: boolean; }",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cache = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    snap = pin_snapshot(repo, cache_dir=cache)
    try:
        q = "queue pagination offset cursor drops rows when loading more queue metrics"
        q_terms = {t.lower() for t in tokenize_query_terms(q)}
        by_file: dict[str, list[object]] = {}
        choices = select_spans(
            snap,
            ["generatedTypes.ts", "queueLogic.ts"],
            q_terms,
            {},
            ranks={"generatedTypes.ts": 1, "queueLogic.ts": 2},
            by_file_out=by_file,
        )
        assert choices
        assert choices[0].path == "queueLogic.ts"
        assert choices[0].name == "loadMoreQueueRows"
        assert not choices[0].passive_type
        assert all(getattr(s, "passive_type", False) is False for s in by_file["queueLogic.ts"])
    finally:
        snap.close()


def test_progressive_fold_handles_stopwords_and_tight_caps() -> None:
    lines = ["export function renderMetricsPanel(rows: MetricRow[], offset: number) {"]
    lines.append("  if (!rows || rows.length === 0) { return null; }")
    for i in range(1, 55):
        lines.append(f"  const layoutPadding{i} = computeSpacing({i}, 'in', 'on', 'id', 'is');")
    lines.append("  const paginated = rows.slice(offset, offset + 25);")
    lines.append("  if (paginated.length === 0) { throw new Error('empty page'); }")
    for i in range(55, 115):
        lines.append(f"  const themeColor{i} = resolvePaletteToken({i}, 'or', 'to');")
    lines.append("  return renderTable(paginated);")
    lines.append("}")

    ls, le, folded, _red, did_fold = fold_oversized_function(
        lines,
        1,
        len(lines),
        cap_bytes=950,
        focus=57,
        query_terms={"in", "on", "id", "is", "or", "to", "paginated", "offset", "empty", "rows"},
        hash_comments=False,
    )
    assert did_fold is True
    assert ls == 1 and le == len(lines)
    assert len(folded.encode("utf-8")) <= 950
    assert "... folded L" in folded
    assert "paginated" in folded


def test_concave_knapsack_prefers_behavioral_function_and_fills_budget() -> None:
    prim = PlanCandidate(
        key="a.ts:main:1",
        path="a.ts",
        span=EvidenceSpan(
            path="a.ts", line_start=1, line_end=10, qualname="main", kind="function",
            text="function main() {\n  return init();\n}\n", complete=True,
        ),
        concepts=frozenset({"queue"}),
        file_rank=1,
        is_primary=True,
        base_score=100.0,
    )
    passive_iface = PlanCandidate(
        key="a.ts:QueueValues:20",
        path="a.ts",
        span=EvidenceSpan(
            path="a.ts", line_start=20, line_end=28, qualname="QueueValues", kind="interface",
            text="interface QueueValues {\n  rows: any[];\n  offset: number;\n}\n", complete=True,
        ),
        concepts=frozenset({"queue", "offset"}),
        file_rank=1,
        base_score=85.0,
    )
    real_fn_1 = PlanCandidate(
        key="a.ts:loadMoreRows:40",
        path="a.ts",
        span=EvidenceSpan(
            path="a.ts", line_start=40, line_end=64, qualname="loadMoreRows", kind="function",
            text="\n".join(f"  const step{i} = processOffset(offset, {i});" for i in range(24)),
            complete=True,
        ),
        concepts=frozenset({"queue", "offset"}),
        file_rank=1,
        base_score=94.0,
    )
    real_fn_2 = PlanCandidate(
        key="a.ts:resetPagination:70",
        path="a.ts",
        span=EvidenceSpan(
            path="a.ts", line_start=70, line_end=88, qualname="resetPagination", kind="function",
            text="\n".join(f"  state.cursor{i} = resetCursor({i});" for i in range(16)),
            complete=True,
        ),
        concepts=frozenset({"queue"}),
        file_rank=1,
        base_score=78.0,
    )
    planned = plan_evidence_bundle(
        [prim, passive_iface, real_fn_1, real_fn_2],
        max_evidence_bytes=4500,
        max_files=3,
        max_spans_per_file=3,
    )
    names = [c.span.qualname for c in planned.selected_spans]
    assert names[0] == "main"
    assert "loadMoreRows" in names
    assert "resetPagination" in names
    assert names.index("loadMoreRows") < (
        names.index("QueueValues") if "QueueValues" in names else 999
    )


def test_file_skeleton_and_whole_file_deep_delivery(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "compact_service.py").write_text(
        "\n".join(
            [
                "def normalize_key(raw: str) -> str:",
                "    return raw.strip().lower()",
                "",
                "def compute_quota(user_id: str, limit: int) -> int:",
                "    key = normalize_key(user_id)",
                "    if limit <= 0:",
                "        raise ValueError('quota limit must be positive')",
                "    return len(key) + limit",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    large_lines = ["def helper_a():\n    return 1\n"]
    for i in range(1, 22):
        large_lines.append(
            f"def handler_{i}(payload):\n"
            + "".join(f"    v{j} = payload.get('k{j}', {j})\n" for j in range(10))
            + f"    return v0 + {i}\n"
        )
    (repo / "large_router.py").write_text("\n".join(large_lines), encoding="utf-8")
    cache = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    snap = pin_snapshot(repo, cache_dir=cache)
    try:
        skel = build_file_skeleton(snap, "large_router.py", max_items=10)
        assert len(skel) == 10
        assert skel[0][0].endswith("helper_a")
    finally:
        snap.close()

    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        default_bug_mode="light",
    )
    state = MCPAppState(cfg)
    try:
        res = handle_locate_bug(
            state,
            LocateBugArgs(query="quota limit must be positive compute_quota", budget="deep"),
        )
        doc = json.loads(res.content[0].text)
        it0 = next(it for it in doc["items"] if it.get("ex"))
        assert it0.get("complete") is True
        assert it0.get("whole") is True
        assert it0.get("ls") == 1
    finally:
        state.close()
