from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.budget import estimate_tokens_conservative, serialize_compact_json
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_find_symbol,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import (
    ExpandContextArgs,
    FindSymbolArgs,
    LocateBugArgs,
    TraceDependenciesArgs,
)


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


def _build_phase3_fixture() -> dict[str, str]:
    big_cls = ["class PaymentProcessor:"]
    for i in range(1, 16):
        big_cls.extend(
            [
                f"    def stage_{i:02d}(self, amount):",
                f"        if amount < {i}:",
                "            return False",
                "        return True",
            ]
        )
    return {
        "pkg/ledger.py": (
            "def apply_credit(balance: int, credit: int) -> int:\n"
            "    if credit < 0:\n"
            "        raise ValueError('negative_credit')\n"
            "    return max(0, balance - credit)\n\n"
            "def isolated_leaf(v: int) -> int:\n"
            "    return v + 1\n\n"
            + "\n".join(f"EXTRA_PAD_{i} = {i}" for i in range(1, 50))
            + "\n"
        ),
        "pkg/processor.py": "\n".join(big_cls) + "\n",
        "pkg/ambig_a.py": (
            "class ServiceA:\n"
            "    def run(self, x):\n"
            "        return x + 1\n"
        ),
        "pkg/ambig_b.py": (
            "class ServiceB:\n"
            "    def run(self, x):\n"
            "        return x * 2\n"
        ),
        "pkg/cycle.py": (
            "def ping(n: int) -> int:\n"
            "    if n <= 0:\n"
            "        return 0\n"
            "    return pong(n - 1)\n\n"
            "def pong(n: int) -> int:\n"
            "    if n <= 0:\n"
            "        return 0\n"
            "    return ping(n - 1)\n"
        ),
        "pkg/unres.py": (
            "def call_many_external(x):\n"
            + "".join(
                f"    ext_call_{i}('Bearer sk-SECRET_UNRES_TOKEN_1234567890', x)\n"
                for i in range(1, 15)
            )
            + "    return x\n"
        ),
    }


def test_find_symbol_exact_body_large_class_and_ambiguous_handles(tmp_path: Path) -> None:
    repo, cache = _make_repo(tmp_path, "p3_sym", _build_phase3_fixture())
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo, cache_dir=cache, auto_index=False, live_sync=False
        )
    )
    try:
        exact = _doc(handle_find_symbol(st, FindSymbolArgs(symbol="apply_credit")))
        _assert_budget(exact)
        assert exact["st"] == "OK"
        assert len(exact["matches"]) == 1
        m0 = exact["matches"][0]
        assert "def apply_credit" in m0.get("ex", "")
        assert "negative_credit" in m0.get("ex", "")
        assert m0.get("complete") is True
        assert m0.get("src_exp") is None
        assert m0.get("refs_exp")

        cls_doc = _doc(handle_find_symbol(st, FindSymbolArgs(symbol="PaymentProcessor")))
        _assert_budget(cls_doc)
        cm = cls_doc["matches"][0]
        assert "ex" not in cm
        assert cm.get("methods") and len(cm["methods"]) >= 5
        assert cm.get("src_exp") and cm.get("refs_exp")
        src_r = _doc(handle_expand_context(st, ExpandContextArgs(handle=cm["src_exp"])))
        assert src_r["kind"] == "source_excerpt"
        ref_r = _doc(handle_expand_context(st, ExpandContextArgs(handle=cm["refs_exp"])))
        assert ref_r["kind"] == "symbol_neighbors"

        amb = _doc(handle_find_symbol(st, FindSymbolArgs(symbol="run")))
        _assert_budget(amb)
        assert amb.get("ambig") is True
        assert len(amb["matches"]) >= 2
        assert all("ex" not in m for m in amb["matches"])
        for m in amb["matches"]:
            assert m.get("src_exp") and m.get("refs_exp")
            assert m["src_exp"] != m["refs_exp"]
            sr = _doc(handle_expand_context(st, ExpandContextArgs(handle=m["src_exp"])))
            assert sr["kind"] == "source_excerpt"
    finally:
        st.close()


def test_trace_dependencies_cycle_dedup_short_name_and_compact_unres(tmp_path: Path) -> None:
    repo, cache = _make_repo(tmp_path, "p3_trace", _build_phase3_fixture())
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo, cache_dir=cache, auto_index=False, live_sync=False
        )
    )
    try:
        empty = _doc(
            handle_trace_dependencies(st, TraceDependenciesArgs(target="isolated_leaf"))
        )
        _assert_budget(empty)
        assert "not_proof_of_none" in empty.get("note", "")

        cyc = _doc(
            handle_trace_dependencies(
                st, TraceDependenciesArgs(target="ping", direction="both", max_depth=2)
            )
        )
        _assert_budget(cyc)
        edges = cyc.get("edges", [])
        fwd_pairs = {(e[0], e[2], e[3]) for e in edges}
        assert ("ping", "CALLS", "pong") in fwd_pairs
        assert ("pong", "CALLS", "ping") in fwd_pairs
        assert not any(
            e[2] == "REV_CALLS" and (e[3], "CALLS", e[0]) in fwd_pairs for e in edges
        )

        unr = _doc(
            handle_trace_dependencies(
                st, TraceDependenciesArgs(target="call_many_external", budget="balanced")
            )
        )
        _assert_budget(unr)
        assert "sk-SECRET_UNRES_TOKEN_" not in json.dumps(unr)
        if unr.get("unres"):
            assert len(unr["unres"]) <= 4
            assert unr.get("unres_cnt", 0) >= len(unr["unres"])
    finally:
        st.close()


def test_locate_bug_no_post_function_handle_and_expand_suppresses_ranged_symbols(
    tmp_path: Path,
) -> None:
    repo, cache = _make_repo(tmp_path, "p3_lb", _build_phase3_fixture())
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            default_bug_mode="light",
        )
    )
    try:
        lb = _doc(
            handle_locate_bug(
                st, LocateBugArgs(query="apply_credit negative_credit", mode="light")
            )
        )
        _assert_budget(lb)
        top = next(it for it in lb["items"] if lb["paths"][it["p"]] == "pkg/ledger.py")
        assert top.get("complete") is True
        assert top["ls"] == 1 and top["le"] == 4
        for h in lb.get("cont", []):
            ex_d = _doc(handle_expand_context(st, ExpandContextArgs(handle=h)))
            if ex_d.get("kind") == "source_excerpt" and ex_d.get("key") == "pkg/ledger.py":
                assert ex_d["data"].get("lines", [0])[0] != 5

        with pin_snapshot(repo, cache_dir=cache) as snap:
            h_fd = st.expansions.register(
                workspace_id=st.workspace_id,
                snapshot_id=snap.snapshot_id,
                generation=snap.generation,
                target_kind="file_detail",
                target_key="pkg/ledger.py",
            )
        ranged = _doc(
            handle_expand_context(
                st, ExpandContextArgs(handle=h_fd.token, line_start=6, line_end=10)
            )
        )
        assert "symbols" not in ranged["data"]
        overview = _doc(handle_expand_context(st, ExpandContextArgs(handle=h_fd.token)))
        assert overview["data"].get("symbols")
    finally:
        st.close()


def test_real_stdio_phase3_contracts_and_legacy_vs_modern_single_delivery(
    tmp_path: Path,
) -> None:
    repo, cache = _make_repo(tmp_path, "p3_stdio", _build_phase3_fixture())
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            str(repo),
            "--cache-dir",
            str(cache),
            "--transport",
            "stdio",
            "--tool-profile",
            "full",
            "--wire-format",
            "json",
            "--bug-mode",
            "light",
            "--no-auto-index",
            "--no-live-sync",
        ],
    )

    async def _run() -> None:
        async with Client(params, mode="auto") as client:
            tools_res = await client.list_tools()
            assert len(tools_res.tools) == 7

            r_sym = await client.call_tool("find_symbol", {"symbol": "apply_credit"})
            assert r_sym.structured_content is not None and len(r_sym.content) == 0
            d_sym = _doc(r_sym)
            _assert_budget(d_sym)
            assert "negative_credit" in d_sym["matches"][0]["ex"]

            r_cls = await client.call_tool("find_symbol", {"symbol": "PaymentProcessor"})
            d_cls = _doc(r_cls)
            assert d_cls["matches"][0].get("methods")

            r_amb = await client.call_tool("find_symbol", {"symbol": "run"})
            d_amb = _doc(r_amb)
            assert d_amb.get("ambig") is True and all("ex" not in m for m in d_amb["matches"])

            r_tr = await client.call_tool("trace_dependencies", {"target": "isolated_leaf"})
            assert "not_proof_of_none" in _doc(r_tr).get("note", "")

            r_log = await client.call_tool(
                "locate_bug",
                {
                    "query": "negative credit error",
                    "log": (
                        "Traceback (most recent call last):\n"
                        '  File "pkg/ledger.py", line 3, in apply_credit\n'
                        "ValueError: negative_credit\n"
                    ),
                },
            )
            d_log = _doc(r_log)
            _assert_budget(d_log)
            assert d_log["st"] == "OK"

            r_bad = await client.call_tool("find_symbol", {"symbol": "apply_credit", "bogus": 1})
            assert r_bad.is_error is True

            src_h = d_amb["matches"][0]["src_exp"]
            e1 = await client.call_tool(
                "expand_context", {"handle": src_h, "line_start": 1, "line_end": 3}
            )
            assert _doc(e1)["st"] == "OK" and "class Service" in _doc(e1)["data"]["excerpt"]
            e2 = await client.call_tool(
                "expand_context", {"handle": src_h, "line_start": 1, "line_end": 3}
            )
            assert _doc(e2)["data"].get("already_sent") is True
            e3 = await client.call_tool(
                "expand_context",
                {"handle": src_h, "line_start": 1, "line_end": 3, "force": True},
            )
            assert "class Service" in _doc(e3)["data"]["excerpt"]

            (repo / "pkg/ambig_a.py").write_text(
                "class ServiceA:\n    def run(self, x):\n        return x + 99\n",
                encoding="utf-8",
            )
            sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
            e_stale = await client.call_tool("expand_context", {"handle": src_h})
            assert e_stale.is_error is True and _doc(e_stale)["st"] == "STALE_HANDLE"

        legacy_params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "ontograph.cli",
                "serve",
                "--workspace",
                str(repo),
                "--cache-dir",
                str(cache),
                "--transport",
                "stdio",
                "--tool-profile",
                "full",
                "--wire-format",
                "json",
                "--output-mode",
                "text",
                "--bug-mode",
                "light",
                "--no-auto-index",
                "--no-live-sync",
            ],
        )
        async with Client(legacy_params, mode="auto") as client_txt:
            r_txt = await client_txt.call_tool("find_symbol", {"symbol": "apply_credit"})
            assert r_txt.structured_content is None and len(r_txt.content) == 1
            d_txt = _doc(r_txt)
            _assert_budget(d_txt)
            assert "negative_credit" in d_txt["matches"][0]["ex"]

    asyncio.run(_run())
