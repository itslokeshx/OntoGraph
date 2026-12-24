from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.excerpts import EvidenceSpan
from ontograph.context_packing.graph_evidence import collect_graph_evidence
from ontograph.context_packing.planner import PlanCandidate, plan_evidence_bundle
from ontograph.context_packing.selection import _is_behavioral_call_handler, select_spans
from ontograph.extractors.web import extract_static_route_suffix, normalize_route
from ontograph.inference.config import DEFAULT_COMPACT_GNN_BUNDLE_REL, InferenceConfig
from ontograph.inference.contracts import CandidateGraphInputs
from ontograph.inference.gnn_ranker import CompactGNNRanker
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.resolve.literals import extract_call_arg_literals, find_shared_literal_links
from ontograph.training.schema import FEATURE_DIM

REPO_ROOT = Path(__file__).resolve().parents[2]
GNN_BUNDLE = REPO_ROOT / "artifacts" / "models" / DEFAULT_COMPACT_GNN_BUNDLE_REL


def _sample_graph() -> CandidateGraphInputs:
    rng = np.random.default_rng(7)
    return CandidateGraphInputs(
        query_id="q_p0",
        features=rng.normal(0.0, 1.0, size=(6, FEATURE_DIM)).astype(np.float32),
        file_ids=(1, 2, 3, 4, 5, 6),
        paths=tuple(f"mod_{i}.py" for i in range(6)),
        cand_to_node=np.array([0, 1, 2, 3, 4, 5], dtype=np.int32),
        node_kinds=np.array([1, 1, 1, 1, 1, 1, 2, 3], dtype=np.int8),
        node_file_mask=np.array([1, 1, 1, 1, 1, 1, 0, 0], dtype=np.int8),
        node_to_cand=np.array([0, 1, 2, 3, 4, 5, -1, -1], dtype=np.int32),
        edge_src=np.array([0, 1, 2, 3, 6, 7], dtype=np.int32),
        edge_dst=np.array([1, 2, 0, 6, 4, 5], dtype=np.int32),
        edge_rel=np.array([2, 11, 1, 3, 4, 13], dtype=np.int8),
        edge_conf=np.array([0.9, 0.8, 0.95, 0.7, 0.6, 0.85], dtype=np.float32),
    )


def test_numpy_gnn_runs_torch_free_in_mcp_locate_bug(tmp_path: Path) -> None:
    if not GNN_BUNDLE.is_dir():
        pytest.skip("Compact GNN bundle absent")
    repo = tmp_path / "ws"
    cache = tmp_path / "cache"
    repo.mkdir()
    (repo / "billing.py").write_text(
        "def compute_invoice(amount, tax_rate):\n"
        "    if amount < 0:\n"
        "        raise ValueError('negative')\n"
        "    return amount * (1.0 + tax_rate)\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

    models_dir = REPO_ROOT / "artifacts" / "models"
    probe = f"""
import json, sys
from pathlib import Path
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.schemas import LocateBugArgs
cfg = MCPServerConfig(
    workspace=Path({str(repo)!r}),
    cache_dir=Path({str(cache)!r}),
    model_root=Path({str(models_dir)!r}),
)
st = MCPAppState(cfg)
try:
    res = handle_locate_bug(st, LocateBugArgs(query="negative invoice tax_rate"))
    doc = (
        res.structured_content
        if res.structured_content is not None
        else json.loads(res.content[0].text)
    )
    assert doc["ranker"] == "compact_gnn", doc
    assert "torch" not in sys.modules, "torch was imported!"
    print("MCP_NUMPY_OK")
finally:
    st.close()
"""
    proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "MCP_NUMPY_OK" in proc.stdout


def test_numpy_gnn_matches_torch_backend_when_available() -> None:
    pytest.importorskip("torch")
    if not GNN_BUNDLE.is_dir():
        pytest.skip("Compact GNN bundle absent")
    sample = _sample_graph()
    cfg = InferenceConfig(compact_gnn_bundle_dir=GNN_BUNDLE)
    r_np = CompactGNNRanker(cfg, backend="numpy")
    r_th = CompactGNNRanker(cfg, backend="torch")
    s_np = r_np.score(sample)
    s_th = r_th.score(sample)
    max_diff = float(np.max(np.abs(s_np - s_th)))
    assert max_diff < 1e-5, f"NumPy vs Torch drift too large: {max_diff}"


def test_behavioral_anon_handler_vs_tiny_callback(tmp_path: Path) -> None:
    lines_handler = [
        "app.patch('/items/:id', async (req, res) => {",
        "  const items = req.body.ids;",
        "  if (!Array.isArray(items)) {",
        "    return res.status(400).json({ ok: false });",
        "  }",
        "  const next = items.filter(Boolean);",
        "  return res.json({ next });",
        "});",
    ]
    assert _is_behavioral_call_handler(lines_handler, 1, 8, hash_comments=False) is True

    lines_tiny = [
        "const out = items.map((x) => x.id);",
    ]
    assert _is_behavioral_call_handler(lines_tiny, 1, 1, hash_comments=False) is False

    repo = tmp_path / "cb_repo"
    cache = tmp_path / "cb_cache"
    repo.mkdir()
    (repo / "handler.js").write_text(
        "function formatLabel(x) {\n"
        "  return x.reorderLabel;\n"
        "}\n"
        "service.patch('/items/:id/reorder', async (req, res) => {\n"
        "  const payload = req.body.order;\n"
        "  if (!payload || payload.length === 0) {\n"
        "    return res.status(400).json({ err: 'empty' });\n"
        "  }\n"
        "  const out = applyReorderBatch(payload);\n"
        "  return res.json({ out });\n"
        "});\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    with pin_snapshot(repo, cache_dir=cache) as snap:
        sels = select_spans(snap, ["handler.js"], {"reorder", "payload", "empty"}, {})
        assert sels
        assert sels[0].start == 4
        assert "<anon@" in sels[0].name


def test_planner_bundles_compact_callee_and_demotes_tiny_filler() -> None:
    primary = PlanCandidate(
        key="a.py:handle:1",
        path="a.py",
        span=EvidenceSpan(
            path="a.py",
            line_start=1,
            line_end=10,
            qualname="handle",
            text=(
                "def handle(x):\n"
                "    y = clamp_val(x)\n"
                "    if y < 0:\n"
                "        return 0\n"
                "    return y\n"
            ),
            complete=True,
        ),
        concepts=frozenset({"handle"}),
        file_rank=1,
        connected=True,
        is_primary=True,
        base_score=10.0,
    )
    callee = PlanCandidate(
        key="a.py:clamp_val:20",
        path="a.py",
        span=EvidenceSpan(
            path="a.py",
            line_start=20,
            line_end=24,
            qualname="clamp_val",
            provenance="callee",
            text="def clamp_val(x):\n    return max(0, min(100, x))\n",
            complete=True,
        ),
        concepts=frozenset(),
        file_rank=1,
        connected=True,
        is_callee_of_primary=True,
        base_score=6.5,
    )
    filler = PlanCandidate(
        key="b.py:x:1",
        path="b.py",
        span=EvidenceSpan(
            path="b.py",
            line_start=1,
            line_end=1,
            qualname="tag",
            text="tag = 'handle'",
            complete=True,
        ),
        concepts=frozenset({"handle"}),
        file_rank=2,
        base_score=4.0,
    )
    real_peer = PlanCandidate(
        key="c.py:verify:1",
        path="c.py",
        span=EvidenceSpan(
            path="c.py",
            line_start=1,
            line_end=6,
            qualname="verify",
            text=(
                "def verify(v):\n"
                "    if v is None:\n"
                "        raise ValueError('bad')\n"
                "    return v\n"
            ),
            complete=True,
        ),
        concepts=frozenset({"verify"}),
        file_rank=3,
        connected=True,
        base_score=5.0,
    )
    bundle = plan_evidence_bundle(
        [primary, callee, filler, real_peer],
        max_evidence_bytes=3000,
        max_files=2,
        max_spans_per_file=2,
    )
    keys = [c.key for c in bundle.selected_spans]
    assert "a.py:clamp_val:20" in keys
    assert "c.py:verify:1" in keys
    assert "b.py:x:1" not in keys


def test_template_route_normalization_and_shared_literal_links(tmp_path: Path) -> None:
    assert normalize_route("/api/items/${itemId}/reorder") == "/api/items/:param/reorder"
    assert (
        extract_static_route_suffix("${API_BASE}/items/${itemId}/reorder")
        == "/items/:param/reorder"
    )
    assert extract_static_route_suffix("https://example.com/${id}") is None

    lits = extract_call_arg_literals(
        'bus.emit("order:rebalance", payload);\n'
        'logger.info("Order rebalancing started now");\n'
        'fetch("https://example.com/api");\n'
    )
    assert "order:rebalance" in lits
    assert all(" " not in x for x in lits)
    assert all("https://" not in x for x in lits)

    repo = tmp_path / "lit_repo"
    cache = tmp_path / "lit_cache"
    repo.mkdir()
    (repo / "producer.ts").write_text(
        'export function triggerSync(bus: any, payload: any) {\n'
        '  bus.publish("inventory:reconcile_v2", payload);\n'
        "}\n",
        encoding="utf-8",
    )
    (repo / "consumer.ts").write_text(
        'export function wireSync(bus: any) {\n'
        '  bus.subscribe("inventory:reconcile_v2", (msg: any) => msg);\n'
        "}\n",
        encoding="utf-8",
    )
    (repo / "noise.test.ts").write_text(
        'test("x", () => bus.publish("inventory:reconcile_v2", {}));\n',
        encoding="utf-8",
    )
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    with pin_snapshot(repo, cache_dir=cache) as snap:
        links = find_shared_literal_links(
            snap,
            seed_paths=["producer.ts"],
            pool_paths={"consumer.ts"},
        )
        assert any(
            rel == "SHARED_LITERAL"
            and src_p == "producer.ts"
            and dst_p == "consumer.ts"
            and ev == "i"
            for _sq, src_p, rel, _dq, dst_p, ev in links
        ), links
        f_row = snap.conn.execute(
            "SELECT node_id FROM nodes WHERE file_path = 'producer.ts' LIMIT 1"
        ).fetchone()
        assert f_row is not None
        gev = collect_graph_evidence(
            snap,
            seed_node_ids=[int(f_row[0])],
            query_terms={"reconcile"},
            pool_paths={"producer.ts", "consumer.ts"},
            mode="typed_bfs",
        )
        assert any(e[2] == "SHARED_LITERAL" and e[4] == "consumer.ts" for e in gev.edges)
        assert isinstance(
            MCPAppState(
                MCPServerConfig(workspace=repo, cache_dir=cache, auto_index=False, live_sync=False)
            ),
            MCPAppState,
        )
        assert json.dumps(list(gev.edges))


def test_mounted_router_and_dynamic_leading_url_matching(tmp_path: Path) -> None:
    repo = tmp_path / "web_repo"
    cache = tmp_path / "web_cache"
    (repo / "server").mkdir(parents=True)
    (repo / "client").mkdir(parents=True)
    (repo / "server" / "itemsRouter.js").write_text(
        "const express = require('express');\n"
        "const router = express.Router();\n"
        "router.patch('/:id/reorder', (req, res) => {\n"
        "  return res.json({ ok: true });\n"
        "});\n"
        "module.exports = router;\n",
        encoding="utf-8",
    )
    (repo / "server" / "app.js").write_text(
        "const express = require('express');\n"
        "const itemsRouter = require('./itemsRouter');\n"
        "const authMw = (req, res, next) => next();\n"
        "const app = express();\n"
        "app.use('/api/items', authMw, itemsRouter);\n",
        encoding="utf-8",
    )
    (repo / "client" / "api.js").write_text(
        "export function saveOrder(id, body) {\n"
        "  return fetch(`${API_BASE}/api/items/${id}/reorder`, { method: 'PATCH', body });\n"
        "}\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    with pin_snapshot(repo, cache_dir=cache) as snap:
        routes = snap.conn.execute(
            "SELECT qualname FROM nodes WHERE subtype = 'express'"
        ).fetchall()
        route_names = {str(r[0]) for r in routes}
        assert "PATCH /api/items/:param/reorder" in route_names, route_names
        req_edges = snap.conn.execute(
            "SELECT provenance FROM edges WHERE provenance LIKE '%route_match%'"
        ).fetchall()
        assert len(req_edges) >= 1, "Expected mounted route match for template URL"
