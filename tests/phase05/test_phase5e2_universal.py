from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.expansion import BudgetedExpansionStore
from ontograph.context_packing.selection import select_spans
from ontograph.intelligence.symbols import find_symbols_detailed
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_expand_context, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import ExpandContextArgs, LocateBugArgs
from ontograph.retrieval.lexical import tokenize_query_terms


def _doc_from_result(res: Any) -> dict[str, Any]:
    if isinstance(res.structured_content, dict):
        return res.structured_content
    first = res.content[0]
    return dict(json.loads(str(getattr(first, "text", "{}"))))


def test_selection_prefers_behavioral_function_over_stub_and_wide_container(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    lines = [
        "class PaymentDeclinedError(RuntimeError):",
        '    """Raised when a charge fails."""',
        "    pass",
        "",
        "class GatewayClient:",
    ]
    for i in range(65):
        lines.append(f"    def helper_{i}(self):")
        lines.append(f"        return {i}")
    lines.extend(
        [
            "    def charge_card(self, amount, token):",
            "        if amount <= 0:",
            "            raise PaymentDeclinedError('invalid amount')",
            "        return self._send(token, amount)",
            "",
        ]
    )
    (repo / "gateway.py").write_text("\n".join(lines), encoding="utf-8")
    (repo / "only_stub.py").write_text(
        "class OrphanError(Exception):\n    pass\n", encoding="utf-8"
    )
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

    with pin_snapshot(repo, cache_dir=cache) as snap:
        q_terms = set(
            tokenize_query_terms("PaymentDeclinedError invalid amount charge failed")
        )
        sels = select_spans(snap, ["gateway.py"], q_terms, {})
        assert sels
        assert sels[0].name == "GatewayClient.charge_card"
        assert not sels[0].trivial_stub
        assert not sels[0].wide_container

        stub_sels = select_spans(snap, ["only_stub.py"], {"orphanerror"}, {})
        assert stub_sels and stub_sels[0].name == "OrphanError"


def test_selection_respects_file_rank_and_qualname(tmp_path: Path) -> None:
    repo = tmp_path / "repo2"
    cache = tmp_path / "cache2"
    repo.mkdir()
    (repo / "core.py").write_text(
        "class LeaseGuard:\n"
        "    def __exit__(self, exc_type, exc_val, tb):\n"
        "        if exc_type is not None:\n"
        "            self.release_flag = True\n"
        "        return False\n",
        encoding="utf-8",
    )
    (repo / "unrelated.py").write_text(
        "class Runner:\n"
        "    def execute(self, cmd):\n"
        "        if not cmd:\n"
        "            return None\n"
        "        return cmd\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

    with pin_snapshot(repo, cache_dir=cache) as snap:
        terms = set(tokenize_query_terms("LeaseGuard execute release flag"))
        sels = select_spans(
            snap,
            ["core.py", "unrelated.py"],
            terms,
            {},
            ranks={"core.py": 1, "unrelated.py": 3},
        )
        assert sels[0].path == "core.py"
        assert sels[0].name == "LeaseGuard.__exit__"


def test_expand_context_blocks_slice_and_force_storms(tmp_path: Path) -> None:
    repo = tmp_path / "big"
    cache = tmp_path / "big_cache"
    repo.mkdir()
    body = "\n".join(f"line_{i} = {i}" for i in range(1, 601)) + "\n"
    (repo / "large.py").write_text(body, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

    store = BudgetedExpansionStore(max_handles=32, ttl_s=300.0)
    with pin_snapshot(repo, cache_dir=cache) as snap:
        h = store.register(
            workspace_id="ws1",
            snapshot_id=snap.snapshot_id,
            generation=snap.generation,
            target_kind="file_detail",
            target_key="large.py",
            meta={"line_start": 1, "line_end": 40},
        )
        for s in (1, 81, 161, 241):
            r = store.expand(
                snap,
                token=h.token,
                workspace_id="ws1",
                line_start=s,
                line_end=s + 40,
            )
            assert r.status == "OK"
        blocked_slice = store.expand(
            snap,
            token=h.token,
            workspace_id="ws1",
            line_start=321,
            line_end=360,
        )
        assert blocked_slice.status == "BUDGET_EXCEEDED"
        assert blocked_slice.payload["limit_reason"] == "file_slice_loop_blocked"

        h2 = store.register(
            workspace_id="ws2",
            snapshot_id=snap.snapshot_id,
            generation=snap.generation,
            target_kind="file_detail",
            target_key="large.py",
            meta={"line_start": 1, "line_end": 40},
        )
        for _ in range(3):
            ok_f = store.expand(
                snap,
                token=h2.token,
                workspace_id="ws2",
                line_start=1,
                line_end=40,
                force=True,
            )
            assert ok_f.status == "OK"
        blocked_force = store.expand(
            snap,
            token=h2.token,
            workspace_id="ws2",
            line_start=1,
            line_end=40,
            force=True,
        )
        assert blocked_force.status == "BUDGET_EXCEEDED"
        assert blocked_force.payload["limit_reason"] == "force_expansion_storm_blocked"

    cfg = MCPServerConfig(
        workspace=repo, cache_dir=cache, auto_index=False, live_sync=False
    )
    st = MCPAppState(cfg)
    try:
        with pin_snapshot(repo, cache_dir=cache) as snap:
            tok = st.expansions.register(
                workspace_id=st.workspace_id,
                snapshot_id=snap.snapshot_id,
                generation=snap.generation,
                target_kind="file_detail",
                target_key="large.py",
                meta={"line_start": 1, "line_end": 20},
            ).token
        for s in (1, 50, 100, 150):
            res = handle_expand_context(
                st,
                ExpandContextArgs(handle=tok, line_start=s, line_end=s + 10),
                protocol_version="2025-06-18",
            )
            assert not res.is_error
        err_res = handle_expand_context(
            st,
            ExpandContextArgs(handle=tok, line_start=200, line_end=210),
            protocol_version="2025-06-18",
        )
        assert err_res.is_error
        doc = _doc_from_result(err_res)
        assert doc["st"] == "BUDGET_EXCEEDED"
    finally:
        st.close()


def test_find_symbol_no_false_level_c_note_on_python_with_assets(tmp_path: Path) -> None:
    repo = tmp_path / "py_assets"
    cache = tmp_path / "py_cache"
    repo.mkdir()
    (repo / "service.py").write_text(
        "class Worker:\n    def run(self):\n        self.state_flag = True\n",
        encoding="utf-8",
    )
    (repo / "style.css").write_text("body { color: #111; }\n", encoding="utf-8")
    (repo / "config.yaml").write_text("debug: false\n", encoding="utf-8")
    (repo / "page.html").write_text("<html><body>ok</body></html>\n", encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))

    with pin_snapshot(repo, cache_dir=cache) as snap:
        res = find_symbols_detailed(snap, "state_flag", workspace_id="py_ws", freshness="verified")
        assert not res.matches
        assert "level_c_lexical_only_check_native_search" not in res.coverage_notes
        assert "not_a_top_level_symbol_may_be_attribute_or_local" in res.coverage_notes


def test_locate_bug_filters_test_edges_and_ranks_active_calls(tmp_path: Path) -> None:
    repo = tmp_path / "edges_repo"
    cache = tmp_path / "edges_cache"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "pkg" / "errors.py").write_text(
        "class LedgerError(Exception):\n    pass\n\ndef mark_invalid(entry):\n"
        "    if entry is None:\n        raise LedgerError('missing')\n    entry['bad'] = True\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "api.py").write_text(
        "from pkg.errors import LedgerError, mark_invalid\n\n"
        "def submit_entry(entry):\n"
        "    if not entry:\n"
        "        raise LedgerError('empty')\n"
        "    return mark_invalid(entry)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_api.py").write_text(
        "from pkg.api import submit_entry\n\n"
        "def test_submit():\n"
        "    submit_entry({'ok': True})\n",
        encoding="utf-8",
    )
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    cfg = MCPServerConfig(
        workspace=repo, cache_dir=cache, auto_index=False, live_sync=False, default_bug_mode="light"
    )
    st = MCPAppState(cfg)
    try:
        res = handle_locate_bug(
            st,
            LocateBugArgs(query="LedgerError submit_entry mark_invalid missing", budget="deep"),
            protocol_version="2025-06-18",
        )
        doc = _doc_from_result(res)
        edges = doc.get("edges") or []
        paths = doc.get("paths") or []
        assert all("tests/" not in paths[e[4]] for e in edges)
        assert any(e[2] in ("CALLS", "REV_CALLS") for e in edges)
    finally:
        st.close()
