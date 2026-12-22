"""Phase 5A regression tests: traversal purity, cycles, shared handles, canonical IDs, perf."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from ontograph.api import IndexPolicy, SyncOptions, get_index_status, pin_snapshot, sync
from ontograph.context_packing.budget import (
    estimate_tokens_conservative,
    serialize_compact_json,
)
from ontograph.context_packing.expansion import SUPPORTED_EXPANSION_KINDS, BudgetedExpansionStore
from ontograph.graph.ontology import RelationFamily
from ontograph.intelligence.service import CodebaseIntelligenceService
from ontograph.intelligence.symbols import trace_dependencies_detailed
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_find_symbol,
    handle_get_codebase_context,
    handle_get_task_context,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import (
    CodebaseContextArgs,
    ExpandContextArgs,
    FindSymbolArgs,
    LocateBugArgs,
    TaskContextArgs,
    TraceDependenciesArgs,
)
from ontograph.mcp.server import SERVER_INSTRUCTIONS, TOOL_DESCRIPTIONS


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


def _extract(res: Any) -> dict[str, Any]:
    if res.structured_content is not None:
        return dict(res.structured_content)
    return dict(json.loads(res.content[0].text))


def _assert_budget_exact(doc: dict[str, Any]) -> None:
    raw = serialize_compact_json(doc)
    tok = doc["tok"]
    assert tok["b"] == len(raw) <= tok["bcap"]
    assert tok["t"] == estimate_tokens_conservative(raw) <= tok["tcap"]


def test_default_trace_excludes_containment_and_prevents_false_cycles(tmp_path: Path) -> None:
    # `isolated_fn` has NO callers/callees, alongside 25 unrelated sibling modules.
    files: dict[str, str] = {
        "svc_tags.py": "def isolated_fn(x, tags=[]):\n    tags.append(x)\n    return tags\n",
        "caller_a.py": "from callee_b import step_b\ndef step_a():\n    return step_b()\n",
        "callee_b.py": "def step_b():\n    return 42\n",
        "cyc_a.py": "from cyc_b import cb\ndef ca(n):\n    return cb(n - 1) if n > 0 else 0\n",
        "cyc_b.py": "from cyc_a import ca\ndef cb(n):\n    return ca(n - 1) if n > 0 else 1\n",
    }
    for i in range(25):
        files[f"unrelated_{i:02d}.py"] = f"def sib_{i}():\n    return {i}\n"
    repo, cache = _make_repo(tmp_path, "trav", files)

    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache))
    try:
        # 1. Default trace on isolated symbol returns zero containment edges & honest note.
        r_iso = handle_trace_dependencies(
            st,
            TraceDependenciesArgs(target="isolated_fn", direction="both", max_depth=3),
        )
        d_iso = _extract(r_iso)
        _assert_budget_exact(d_iso)
        assert d_iso["st"] == "OK"
        assert d_iso.get("edges", []) == []
        assert d_iso.get("cycles", []) == []
        assert d_iso.get("note") == "no_static_callers_found_not_proof_of_none"

        # 2. Explicit structural traversal (CONTAINS) still works when explicitly requested.
        with pin_snapshot(repo, cache_dir=cache) as snap:
            tr_struct = trace_dependencies_detailed(
                snap,
                "svc_tags.py",
                workspace_id=st.workspace_id,
                freshness="verified",
                direction="both",
                relations={RelationFamily.CONTAINS},
                max_depth=1,
            )
        assert any("CONTAINS" in e.relation for e in tr_struct.edges)
        # Containment edges must NOT create false 2-node cycles.
        assert tr_struct.cycles_detected == ()

        # 3. Single directional edge traversed with direction="both" must NOT be a fake cycle.
        r_edge = handle_trace_dependencies(
            st,
            TraceDependenciesArgs(target="step_a", direction="both", max_depth=2),
        )
        d_edge = _extract(r_edge)
        assert d_edge.get("edges")
        assert all("CONTAINS" not in e[2] for e in d_edge["edges"])
        assert d_edge.get("cycles", []) == []

        # 4. Genuine mutual dependency cycle MUST still be detected.
        r_cyc = handle_trace_dependencies(
            st,
            TraceDependenciesArgs(target="ca", direction="both", max_depth=3),
        )
        d_cyc = _extract(r_cyc)
        assert d_cyc.get("cycles"), f"Expected genuine cycle in {d_cyc}"
    finally:
        st.close()


def test_single_expansion_store_and_canonical_symbol_keys(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "exp_repo",
        {
            "pyproject.toml": '[project]\nname = "demo"\ndependencies = ["pytest"]\n',
            "app/service.py": (
                "from app.helper import compute\n"
                "def process_tags(items):\n"
                "    return compute(items)\n"
            ),
            "app/helper.py": "def compute(items):\n    return list(items)\n",
            "tests/test_service.py": (
                "from app.service import process_tags\n"
                "def test_ok():\n"
                "    assert process_tags([1]) == [1]\n"
            ),
        },
    )
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache))
    try:
        # Shared store invariant: MCPAppState and CodebaseIntelligenceService use the SAME object.
        assert st.intelligence._expansions is st.expansions

        # Every handle emitted by get_task_context (both items[*].exp and cont[*]) resolves OK.
        tc_doc = _extract(
            handle_get_task_context(
                st, TaskContextArgs(query="process_tags service tags", limit=10)
            )
        )
        _assert_budget_exact(tc_doc)
        tc_handles = [
            *(it["exp"] for it in tc_doc.get("items", []) if it.get("exp")),
            *tc_doc.get("cont", []),
        ]
        assert tc_handles
        for h in tc_handles:
            er = handle_expand_context(st, ExpandContextArgs(handle=h))
            ed = _extract(er)
            _assert_budget_exact(ed)
            assert er.is_error is False and ed["st"] == "OK", f"Handle {h} failed: {ed}"

        # find_symbol cont handle uses canonical symbol_key (never numeric SQLite node_id).
        sym_doc = _extract(handle_find_symbol(st, FindSymbolArgs(symbol="process_tags")))
        assert sym_doc["cont"]
        er_sym = handle_expand_context(st, ExpandContextArgs(handle=sym_doc["cont"][0]))
        ed_sym = _extract(er_sym)
        assert er_sym.is_error is False and ed_sym["st"] == "OK"
        assert ed_sym["kind"] == "symbol_neighbors"
        assert not str(ed_sym["key"]).isdigit(), f"Leaked numeric node_id: {ed_sym['key']}"
        assert "process_tags" in str(ed_sym["key"])
        # Semantic neighbor edge should include compute (CALLS), never CONTAINS.
        assert all("CONTAINS" not in e["r"] for e in ed_sym["data"]["edges"])

        # trace_dependencies cont handle also resolves via canonical symbol_key.
        tr_doc = _extract(
            handle_trace_dependencies(
                st, TraceDependenciesArgs(target="process_tags", direction="both")
            )
        )
        assert tr_doc["cont"]
        er_tr = handle_expand_context(st, ExpandContextArgs(handle=tr_doc["cont"][0]))
        ed_tr = _extract(er_tr)
        assert er_tr.is_error is False and ed_tr["st"] == "OK"
        assert ed_tr["kind"] == "dependency_edges"
        assert not str(ed_tr["key"]).isdigit()

        # locate_bug includes small redacted top-1 excerpt when budget allows & all cont resolve.
        lb_doc = _extract(
            handle_locate_bug(
                st, LocateBugArgs(query="process_tags fails", mode="light", budget="balanced")
            )
        )
        _assert_budget_exact(lb_doc)
        assert lb_doc["items"] and "ex" in lb_doc["items"][0]
        for h in lb_doc.get("cont", []):
            er_lb = handle_expand_context(st, ExpandContextArgs(handle=h))
            assert _extract(er_lb)["st"] == "OK"
    finally:
        st.close()


def test_all_six_expansion_kinds_concurrency_stale_ttl_and_isolation(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "all6",
        {
            "app/mod.py": "TOKEN = 'sk-P5A_SECRET_VALUE_1234567890'\ndef alpha():\n    return 1\n",
            "tests/test_mod.py": "from app.mod import alpha\ndef test_a(): assert alpha() == 1\n",
        },
    )
    status = get_index_status(repo, cache_dir=cache)
    ws_id = str(status["workspace_id"])
    store = BudgetedExpansionStore(max_handles=32, ttl_s=0.15)
    assert len(SUPPORTED_EXPANSION_KINDS) == 6

    with pin_snapshot(repo, cache_dir=cache) as snap:
        # Resolve canonical key + legacy numeric ID fallback for symbol_neighbors.
        sym_row = snap.conn.execute(
            "SELECT node_id, symbol_key FROM nodes WHERE short_name = 'alpha' LIMIT 1"
        ).fetchone()
        assert sym_row is not None
        num_id_str, canon_key = str(sym_row[0]), str(sym_row[1])

        handles = {
            "file_detail": store.register(
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="file_detail",
                target_key="app/mod.py",
                principal_id="alice",
            ),
            "source_excerpt": store.register(
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="source_excerpt",
                target_key="app/mod.py",
                principal_id="alice",
            ),
            "symbol_neighbors": store.register(
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="symbol_neighbors",
                target_key=canon_key,
                principal_id="alice",
            ),
            "dependency_edges": store.register(
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="dependency_edges",
                target_key=num_id_str,  # legacy numeric fallback must still normalize
                principal_id="alice",
            ),
            "related_tests": store.register(
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="related_tests",
                target_key="app/mod.py",
                principal_id="alice",
            ),
            "diagnostic_evidence": store.register(
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="diagnostic_evidence",
                target_key="diag:0",
                principal_id="alice",
                meta={"evidence": {"err": "Boom", "k": "sk-P5A_DIAG_999999999999"}},
            ),
        }
        assert set(handles.keys()) == SUPPORTED_EXPANSION_KINDS

        # Sequential & concurrent verification across all 6 kinds (per-thread snapshot).
        def _expand_one(item: tuple[str, Any]) -> None:
            k, h = item
            with pin_snapshot(repo, cache_dir=cache) as tsnap:
                r = store.expand(tsnap, token=h.token, workspace_id=ws_id, principal_id="alice")
            assert r.status == "OK", f"{k} failed: {r}"
            assert "sk-P5A_SECRET_" not in json.dumps(r.payload)
            assert "sk-P5A_DIAG_" not in json.dumps(r.payload)
            if k == "dependency_edges":
                assert r.target_key == canon_key

        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(_expand_one, handles.items()))

        # Cross-principal & cross-workspace rejected.
        bad_p = store.expand(
            snap, token=handles["file_detail"].token, workspace_id=ws_id, principal_id="bob"
        )
        assert bad_p.status == "INVALID_HANDLE"
        bad_ws = store.expand(
            snap, token=handles["file_detail"].token, workspace_id="other_ws", principal_id="alice"
        )
        assert bad_ws.status == "INVALID_HANDLE"

        # Invalid path rejected at registration.
        with pytest.raises(ValueError, match="Unsafe expansion"):
            store.register(
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="source_excerpt",
                target_key="../../etc/passwd",
            )

        # Wait for TTL expiration -> INVALID_HANDLE.
        time.sleep(0.2)
        exp_res = store.expand(
            snap, token=handles["file_detail"].token, workspace_id=ws_id, principal_id="alice"
        )
        assert exp_res.status == "INVALID_HANDLE"

    # Stale handle after generation bump -> STALE_HANDLE.
    store2 = BudgetedExpansionStore(max_handles=16, ttl_s=60.0)
    with pin_snapshot(repo, cache_dir=cache) as snap1:
        h_old = store2.register(
            workspace_id=ws_id,
            generation=snap1.generation,
            snapshot_id=snap1.snapshot_id,
            target_kind="file_detail",
            target_key="app/mod.py",
        )
    (repo / "app/mod.py").write_text("def alpha():\n    return 2\n", encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    with pin_snapshot(repo, cache_dir=cache) as snap2:
        stale_r = store2.expand(snap2, token=h_old.token, workspace_id=ws_id)
        assert stale_r.status == "STALE_HANDLE"


def test_progressive_guidance_cache_invalidation_and_zero_ml(tmp_path: Path) -> None:
    assert "balanced" in SERVER_INSTRUCTIONS.lower()
    assert "minimal" in SERVER_INSTRUCTIONS.lower()
    assert "deep" in SERVER_INSTRUCTIONS.lower()
    assert "expand_context" in SERVER_INSTRUCTIONS
    assert "contains" in TOOL_DESCRIPTIONS["trace_dependencies"].lower()

    repo, cache = _make_repo(tmp_path, "cache_ws", {"a.py": "def compute_alpha(): return 1\n"})
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache))
    try:
        d1 = _extract(handle_get_codebase_context(st, CodebaseContextArgs()))
        assert d1["snap"].startswith("gen:1:")
        (repo / "a.py").write_text("def compute_alpha(): return 99\n", encoding="utf-8")
        d_stale = _extract(handle_get_codebase_context(st, CodebaseContextArgs(check_live=True)))
        assert d_stale.get("fresh") == "stale"
        sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
        d2 = _extract(handle_get_codebase_context(st, CodebaseContextArgs()))
        assert d2["gen"] == 2
        assert d2["snap"] != d1["snap"]
    finally:
        st.close()

    # Subprocess confirms zero ML imports for non-bug workflows.
    probe = f"""
import sys
from pathlib import Path
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.handlers import (
    handle_get_codebase_context, handle_get_task_context,
    handle_find_symbol, handle_trace_dependencies,
)
from ontograph.mcp.schemas import (
    CodebaseContextArgs, TaskContextArgs, FindSymbolArgs, TraceDependenciesArgs,
)
st = MCPAppState(MCPServerConfig(workspace=Path({str(repo)!r}), cache_dir=Path({str(cache)!r})))
handle_get_codebase_context(st, CodebaseContextArgs())
handle_get_task_context(st, TaskContextArgs(query="find compute_alpha"))
handle_find_symbol(st, FindSymbolArgs(symbol="compute_alpha"))
handle_trace_dependencies(st, TraceDependenciesArgs(target="compute_alpha"))
st.close()
assert "torch" not in sys.modules
assert "lightgbm" not in sys.modules
print("OK")
"""
    r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr

    # Standalone CodebaseIntelligenceService backward compatibility without injected store.
    svc = CodebaseIntelligenceService()
    tc = svc.get_task_context(repo, "find compute_alpha", cache_dir=cache)
    assert tc.items and tc.items[0].expansion_token
    er = svc.expand_context(repo, tc.items[0].expansion_token, cache_dir=cache)
    assert er.status == "OK"
