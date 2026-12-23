from __future__ import annotations

import asyncio
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.budget import estimate_tokens_conservative, serialize_compact_json
from ontograph.context_packing.expansion import (
    MAX_EXPANSION_SLICES_PER_FILE,
    MAX_FORCE_EXPANSIONS_PER_FILE,
    BudgetedExpansionStore,
)
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_get_task_context,
    handle_locate_bug,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import (
    ExpandContextArgs,
    LocateBugArgs,
    TaskContextArgs,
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


def _make_repo(tmp_path: Path, name: str, files: dict[str, str | bytes]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_primary_and_sibling_fidelity_and_gap_not_delivered(tmp_path: Path) -> None:
    lines: list[str] = [
        "from __future__ import annotations",
        "",
        "class LedgerError(RuntimeError):",
        "    pass",
        "def verify_ledger_state(state):",
        "    if state.get('corrupted'):",
        "        raise LedgerError('broken_ledger_state')",
        "    return True",
        "    # end primary",
    ]
    while len(lines) < 99:
        lines.append(f"FILLER_{len(lines) + 1} = {len(lines) + 1}")
    lines.extend(
        [
            "def recover_broken_ledger_state(state, ledger):",
            "    if state.get('corrupted'):",
            "        ledger['steps'] = []",
            "        for idx in range(20):",
            "            payload = f'ledger_broken_recovery_step_{idx}_padding_content_xyz'",
            "            ledger['steps'].append(payload)",
            "        ledger['recovered'] = True",
            "        ledger['reason'] = 'broken_ledger_state'",
            "        ledger['audit_1'] = 'trace_alpha_beta_gamma_delta_epsilon_zeta_eta'",
            "        ledger['audit_2'] = 'trace_theta_iota_kappa_lambda_mu_nu_xi_omicron'",
            "        ledger['audit_3'] = 'trace_pi_rho_sigma_tau_upsilon_phi_chi_psi_omega'",
            "        ledger['audit_4'] = 'trace_extra_line_for_long_sibling_method_body_1'",
            "        ledger['audit_5'] = 'trace_extra_line_for_long_sibling_method_body_2'",
            "        ledger['audit_6'] = 'trace_extra_line_for_long_sibling_method_body_3'",
            "        ledger['audit_7'] = 'trace_extra_line_for_long_sibling_method_body_4'",
            "        ledger['audit_8'] = 'trace_extra_line_for_long_sibling_method_body_5'",
            "        return ledger",
            "    return None",
        ]
    )
    source_text = "\n".join(lines) + "\n"
    src_lines = source_text.splitlines()
    assert src_lines[4].startswith("def verify_ledger_state")
    assert src_lines[99].startswith("def recover_broken_ledger_state")

    repo, cache = _make_repo(tmp_path, "fidelity_ws", {"core/ledger.py": source_text})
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
        res = handle_locate_bug(
            st,
            LocateBugArgs(
                query="verify_ledger_state broken_ledger_state recover_broken_ledger_state",
                mode="light",
                budget=520,
            ),
        )
        doc = _doc(res)
        _assert_budget(doc)
        paths = doc["paths"]
        it = next(x for x in doc["items"] if paths[x["p"]] == "core/ledger.py")
        ex = it["ex"]
        assert "... [L" not in ex
        ls, le = int(it["ls"]), int(it["le"])
        assert ls == 5 and le == 9
        assert it.get("complete") is True
        assert ex == "\n".join(src_lines[ls - 1 : le])
        for sp in it.get("spans", ()):
            sp_ls, sp_le, sp_ex = int(sp["ls"]), int(sp["le"]), str(sp["ex"])
            assert "... [L" not in sp_ex
            assert sp_ls >= 100
            assert sp_ex == "\n".join(src_lines[sp_ls - 1 : sp_le])
            if sp_le < 117:
                assert sp.get("partial") is True
                assert sp.get("complete") is not True
        snap_id = doc["snap"]
        assert not st.expansions._was_sent(st.workspace_id, snap_id, "core/ledger.py", 10, 99)
        assert not st.expansions._was_sent(st.workspace_id, snap_id, "core/ledger.py", 40, 60)
    finally:
        st.close()


def test_clipped_single_line_is_partial_and_not_marked_fully_delivered() -> None:
    from ontograph.context_packing.excerpts import clip_lines_preserving_boundaries

    long_line = "x = '" + ("日本語🚀" * 60) + "'"
    ls, le, text, red, cut, incomplete = clip_lines_preserving_boundaries(
        [long_line], 1, 1, cap_bytes=64
    )
    assert ls == 1 and le == 1
    assert cut is True
    assert incomplete is True
    assert red is False
    assert len(text.encode("utf-8")) <= 64
    text.encode("utf-8").decode("utf-8")


def test_tiny_budget_dropped_excerpt_not_marked_delivered_and_exact_overlap_bytes(
    tmp_path: Path,
) -> None:
    body = "\n".join(f"def step_{i}(val):\n    return val + {i}\n" for i in range(1, 20))
    repo, cache = _make_repo(tmp_path, "postpack_ws", {"svc/steps.py": body})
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
        tiny = _doc(
            handle_get_task_context(
                st,
                TaskContextArgs(
                    query="svc/steps.py step_1",
                    paths=["svc/steps.py"],
                    include_excerpts=True,
                    budget=128,
                ),
            )
        )
        _assert_budget(tiny)
        tiny_items = tiny.get("items") or []
        if tiny_items:
            assert "ex" not in tiny_items[0]

        follow = _doc(
            handle_get_task_context(
                st,
                TaskContextArgs(
                    query="svc/steps.py step_1",
                    paths=["svc/steps.py"],
                    include_excerpts=True,
                    force=False,
                    budget="balanced",
                ),
            )
        )
        _assert_budget(follow)
        f_it = next(x for x in follow["items"] if follow["paths"][x["p"]] == "svc/steps.py")
        assert "ex" in f_it
        assert "already_sent" not in f_it.get("rs", [])

        store = BudgetedExpansionStore(max_handles=32, ttl_s=300.0)
        lines_1_10 = "\n".join(f"line_{i:02d}" for i in range(1, 11))
        lines_6_15 = "\n".join(f"line_{i:02d}" for i in range(6, 16))
        store.mark_sent(
            workspace_id="ws",
            snapshot_id="s1",
            path="a.py",
            line_start=1,
            line_end=10,
            content_sha256="abcdef123456",
            text=lines_1_10,
        )
        b_1_10 = len(lines_1_10.encode("utf-8"))
        assert store.session_summary(workspace_id="ws", snapshot_id="s1")["uniq_b"] == b_1_10
        assert store.session_summary(workspace_id="ws", snapshot_id="s1")["dup_b"] == 0

        store.mark_sent(
            workspace_id="ws",
            snapshot_id="s1",
            path="a.py",
            line_start=6,
            line_end=15,
            content_sha256="abcdef123456",
            text=lines_6_15,
        )
        ses = store.session_summary(workspace_id="ws", snapshot_id="s1")
        b_11_15 = len("\n".join(f"line_{i:02d}" for i in range(11, 16)).encode("utf-8"))
        b_6_10 = len("\n".join(f"line_{i:02d}" for i in range(6, 11)).encode("utf-8"))
        assert ses["uniq_b"] == b_1_10 + b_11_15
        assert ses["dup_b"] >= b_6_10
    finally:
        st.close()


def test_two_independent_investigations_isolated_on_shared_process(tmp_path: Path) -> None:
    body = "\n".join(
        [
            "def compute_total(items):",
            "    if not items:",
            "        raise ValueError('empty_cart_total')",
            "    return sum(items)",
            *[f"PAD_{i} = {i}" for i in range(5, 320)],
        ]
    ) + "\n"
    repo, cache = _make_repo(tmp_path, "iso_ws", {"shop/cart.py": body})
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
        inv1 = _doc(
            handle_locate_bug(
                st, LocateBugArgs(query="empty_cart_total compute_total", mode="light")
            )
        )
        h1 = inv1["cont"][0]
        dup_in_inv1 = _doc(
            handle_expand_context(st, ExpandContextArgs(handle=h1, line_start=1, line_end=4))
        )
        assert dup_in_inv1["data"].get("already_sent") is True

        for s in (10, 60, 110, 160):
            r = handle_expand_context(
                st, ExpandContextArgs(handle=h1, line_start=s, line_end=s + 15)
            )
            assert not r.is_error
        blocked1 = handle_expand_context(
            st, ExpandContextArgs(handle=h1, line_start=210, line_end=225)
        )
        assert blocked1.is_error and _doc(blocked1)["st"] == "BUDGET_EXCEEDED"

        inv2 = _doc(
            handle_locate_bug(
                st, LocateBugArgs(query="empty_cart_total compute_total", mode="light")
            )
        )
        h2 = inv2["cont"][0]
        r2 = handle_expand_context(
            st, ExpandContextArgs(handle=h2, line_start=10, line_end=25)
        )
        assert not r2.is_error
        d2 = _doc(r2)
        assert d2["st"] == "OK"
        assert "PAD_10" in d2["data"]["excerpt"]
        assert d2["data"].get("already_sent") is not True
    finally:
        st.close()


def test_parallel_expand_enforces_atomic_slice_force_and_byte_caps(tmp_path: Path) -> None:
    body = "\n".join(f"row_{i:04d} = '{'x' * 70}'" for i in range(1, 900)) + "\n"
    repo, cache = _make_repo(tmp_path, "conc_ws", {"big.py": body})
    store = BudgetedExpansionStore(max_handles=32, ttl_s=300.0)
    with pin_snapshot(repo, cache_dir=cache) as snap:
        h = store.register(
            workspace_id="ws_conc",
            snapshot_id=snap.snapshot_id,
            generation=snap.generation,
            target_kind="source_excerpt",
            target_key="big.py",
        )
        barrier = threading.Barrier(10)

        def _worker_slice(idx: int) -> str:
            with pin_snapshot(repo, cache_dir=cache) as s_local:
                barrier.wait()
                res = store.expand(
                    s_local,
                    token=h.token,
                    workspace_id="ws_conc",
                    line_start=idx * 25 + 1,
                    line_end=idx * 25 + 15,
                )
                return res.status

        with ThreadPoolExecutor(max_workers=10) as ex:
            statuses = list(ex.map(_worker_slice, range(10)))
        assert statuses.count("OK") == MAX_EXPANSION_SLICES_PER_FILE
        assert statuses.count("BUDGET_EXCEEDED") == 10 - MAX_EXPANSION_SLICES_PER_FILE

        h_force = store.register(
            workspace_id="ws_force",
            snapshot_id=snap.snapshot_id,
            generation=snap.generation,
            target_kind="source_excerpt",
            target_key="big.py",
        )
        barrier_f = threading.Barrier(8)

        def _worker_force(_idx: int) -> str:
            with pin_snapshot(repo, cache_dir=cache) as s_local:
                barrier_f.wait()
                res = store.expand(
                    s_local,
                    token=h_force.token,
                    workspace_id="ws_force",
                    line_start=1,
                    line_end=10,
                    force=True,
                )
                return res.status

        with ThreadPoolExecutor(max_workers=8) as ex:
            f_statuses = list(ex.map(_worker_force, range(8)))
        assert f_statuses.count("OK") == MAX_FORCE_EXPANSIONS_PER_FILE
        assert f_statuses.count("BUDGET_EXCEEDED") == 8 - MAX_FORCE_EXPANSIONS_PER_FILE


def test_eof_crlf_unicode_blank_lines_and_mid_request_visibility(tmp_path: Path) -> None:
    crlf_bytes = (
        "def greet(name):\r\n"
        "    # 日本語 🚀\r\n"
        "\r\n"
        "    msg = f'hi {name}'\r\n"
        "\r\n"
        "    return msg\r\n"
    ).encode("utf-8")
    repo, cache = _make_repo(tmp_path, "edge_ws", {"pkg/greet.py": crlf_bytes})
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
        with pin_snapshot(repo, cache_dir=cache) as snap:
            h = st.expansions.register(
                workspace_id=st.workspace_id,
                snapshot_id=snap.snapshot_id,
                generation=snap.generation,
                target_kind="source_excerpt",
                target_key="pkg/greet.py",
            )
            h_other = st.expansions.register(
                workspace_id="other_ws",
                snapshot_id=snap.snapshot_id,
                generation=snap.generation,
                target_kind="source_excerpt",
                target_key="pkg/greet.py",
            )

        res_eof = handle_expand_context(
            st, ExpandContextArgs(handle=h.token, line_start=3, line_end=99)
        )
        d_eof = _doc(res_eof)
        _assert_budget(d_eof)
        assert d_eof["untrusted"] is True
        assert d_eof["data"]["lines"] == [3, 6]
        assert str(repo) not in json.dumps(d_eof)

        res_past = handle_expand_context(
            st, ExpandContextArgs(handle=h.token, line_start=50, line_end=60)
        )
        d_past = _doc(res_past)
        assert d_past["data"].get("excerpt", "") == ""
        assert not st.expansions._was_sent(
            st.workspace_id, d_eof["snap"], "pkg/greet.py", 50, 60
        )

        res_xws = handle_expand_context(st, ExpandContextArgs(handle=h_other.token))
        assert res_xws.is_error and _doc(res_xws)["st"] == "INVALID_HANDLE"

        (repo / ".ontographignore").write_text("pkg/greet.py\n", encoding="utf-8")
        res_hidden = handle_expand_context(
            st, ExpandContextArgs(handle=h.token, line_start=1, line_end=4, force=True)
        )
        assert res_hidden.is_error
        d_hid = _doc(res_hidden)
        assert "def greet" not in json.dumps(d_hid)
        assert str(repo) not in json.dumps(d_hid)
        assert "Traceback" not in json.dumps(d_hid)
    finally:
        st.close()


def test_real_mcp_session_fidelity_and_isolation(tmp_path: Path) -> None:
    body = (
        "def primary_fn(x):\n"
        "    if x < 0:\n"
        "        raise ValueError('bad_mcp_input')\n"
        "    return x * 2\n"
        + "".join(f"LINE_{i} = {i}\n" for i in range(5, 100))
    )
    repo, cache = _make_repo(tmp_path, "mcp_p1", {"mod.py": body})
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
            "--bug-mode",
            "light",
            "--no-auto-index",
            "--no-live-sync",
        ],
    )

    async def _run() -> None:
        async with Client(params, mode="auto") as client:
            r1 = await client.call_tool("locate_bug", {"query": "bad_mcp_input primary_fn"})
            d1 = _doc(r1)
            _assert_budget(d1)
            assert d1["untrusted"] is True
            h1 = d1["cont"][0]
            dup = await client.call_tool(
                "expand_context", {"handle": h1, "line_start": 1, "line_end": 4}
            )
            assert _doc(dup)["data"].get("already_sent") is True

            r2 = await client.call_tool("locate_bug", {"query": "bad_mcp_input primary_fn"})
            d2 = _doc(r2)
            h2 = d2["cont"][0]
            e2 = await client.call_tool(
                "expand_context", {"handle": h2, "line_start": 10, "line_end": 20}
            )
            d_e2 = _doc(e2)
            assert d_e2["st"] == "OK"
            assert "LINE_10" in d_e2["data"]["excerpt"]
            assert d_e2["data"]["lines"] == [10, 20]

            st_res = await client.call_tool("get_index_status", {})
            d_st = _doc(st_res)
            _assert_budget(d_st)
            assert d_st["ses"]["calls"] >= 4
            assert d_st["ses"]["uniq_b"] > 0

    asyncio.run(_run())
