from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.context_packing.budget import estimate_tokens_conservative, serialize_compact_json
from ontograph.inference.config import (
    DEFAULT_LIGHTGBM_BUNDLE_REL,
    InferenceConfig,
    resolve_lightgbm_bundle_dir,
)
from ontograph.inference.engine import InferenceEngine
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.errors import pack_error_response
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_find_symbol,
    handle_get_codebase_context,
    handle_get_index_status,
    handle_get_task_context,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import (
    CodebaseContextArgs,
    ExpandContextArgs,
    FindSymbolArgs,
    IndexStatusArgs,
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


def _assert_budget(doc: dict[str, Any]) -> None:
    raw = serialize_compact_json(doc)
    tok = doc["tok"]
    assert tok["b"] == len(raw) <= tok["bcap"]
    assert tok["t"] == estimate_tokens_conservative(raw) <= tok["tcap"]


def test_phase1_find_symbol_alias_via_real_mcp_stdio(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "alias_repo",
        {"app/auth.py": "def validate_token(tok: str) -> bool:\n    return bool(tok)\n"},
    )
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
        ],
    )

    async def _run() -> None:
        async with Client(params, mode="auto") as client:
            r_sym = await client.call_tool("find_symbol", {"symbol": "validate_token"})
            d_sym = _extract(r_sym)
            assert r_sym.is_error is False and d_sym["st"] == "OK"

            r_q = await client.call_tool("find_symbol", {"query": "validate_token"})
            d_q = _extract(r_q)
            assert r_q.is_error is False and d_q["st"] == "OK"
            assert d_q["matches"][0]["q"] == "validate_token"

            r_both_eq = await client.call_tool(
                "find_symbol", {"symbol": "validate_token", "query": "validate_token"}
            )
            assert r_both_eq.is_error is False and _extract(r_both_eq)["st"] == "OK"

            r_conflict = await client.call_tool(
                "find_symbol", {"symbol": "validate_token", "query": "other_fn"}
            )
            d_conflict = _extract(r_conflict)
            assert r_conflict.is_error is True and d_conflict["st"] == "INVALID_INPUT"
            assert "symbol" in d_conflict["err"] and "query" in d_conflict["err"]

            r_missing = await client.call_tool("find_symbol", {})
            d_missing = _extract(r_missing)
            assert r_missing.is_error is True and d_missing["st"] == "INVALID_INPUT"
            assert '"symbol"' in d_missing["err"] or "symbol" in d_missing["err"]

            r_extra = await client.call_tool("find_symbol", {"symbol": "validate_token", "bad": 1})
            assert r_extra.is_error is True

    asyncio.run(_run())


def test_phase2_bundle_discovery_honest_status_and_fallbacks(
    tmp_path: Path, monkeypatch: Any
) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ONTOGRAPH_MODELS_DIR", raising=False)
    monkeypatch.delenv("ONTOGRAPH_LIGHTGBM_MODEL_DIR", raising=False)
    monkeypatch.delenv("ONTOGRAPH_COMPACT_GNN_MODEL_DIR", raising=False)
    resolved = resolve_lightgbm_bundle_dir(InferenceConfig())
    expected_bundle = repo_root / "artifacts" / "models" / DEFAULT_LIGHTGBM_BUNDLE_REL
    if expected_bundle.is_dir():
        assert resolved == expected_bundle

    repo, cache = _make_repo(
        tmp_path,
        "status_repo",
        {"svc.py": "def handle_tag(tags=[]):\n    tags.append(1)\n    return tags\n"},
    )
    missing_models = tmp_path / "no_models"
    st = MCPAppState(
        MCPServerConfig(workspace=repo, cache_dir=cache, model_root=missing_models)
    )
    try:
        idx_doc = _extract(handle_get_index_status(st, IndexStatusArgs()))
        _assert_budget(idx_doc)
        rankers = idx_doc["caps"]["rankers"]
        assert rankers["light"]["loaded"] is True
        assert rankers["fast"]["loaded"] is False
        assert rankers["fast"]["reason"]
        assert rankers["graph"]["loaded"] is False
        assert rankers["graph"]["reason"]

        lb_doc = _extract(
            handle_locate_bug(st, LocateBugArgs(query="handle_tag leak", mode="fast"))
        )
        _assert_budget(lb_doc)
        assert lb_doc["ranker"] == "light_c1"
        assert lb_doc.get("deg") is True
        assert lb_doc.get("fb")
        assert lb_doc["fb"] not in lb_doc.get("warn", [])
        assert "ArtifactVerificationError" not in lb_doc["fb"]

        lb_light = _extract(
            handle_locate_bug(st, LocateBugArgs(query="handle_tag leak", mode="light"))
        )
        assert lb_light["ranker"] == "light_c1"
        assert "deg" not in lb_light
        assert "fb" not in lb_light
    finally:
        st.close()

    if expected_bundle.is_dir():
        bad_root = tmp_path / "bad_models"
        corrupt = bad_root / DEFAULT_LIGHTGBM_BUNDLE_REL
        shutil.copytree(expected_bundle, corrupt)
        (corrupt / "lightgbm_model.txt").write_text("corrupted", encoding="utf-8")
        eng_corrupt = InferenceEngine(InferenceConfig(model_root=bad_root))
        health_c = eng_corrupt.health()
        assert health_c["fast"].health_status.value == "unavailable"
        assert health_c["fast"].reason

        mismatch_root = tmp_path / "mismatch_models"
        mismatch = mismatch_root / DEFAULT_LIGHTGBM_BUNDLE_REL
        shutil.copytree(expected_bundle, mismatch)
        schema_p = mismatch / "lightgbm_feature_schema.json"
        sd = json.loads(schema_p.read_text(encoding="utf-8"))
        sd["feature_schema_digest"] = "0" * 64
        schema_p.write_text(json.dumps(sd), encoding="utf-8")
        eng_mismatch = InferenceEngine(InferenceConfig(model_root=mismatch_root))
        health_m = eng_mismatch.health()
        assert health_m["fast"].health_status.value == "unavailable"
        assert health_m["fast"].reason


def test_phase3_complete_flag_no_dup_handle_repeat_guard_and_short_prompts(
    tmp_path: Path,
) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "suf_repo",
        {
            "tag_service.py": (
                "def attach_audit_tags(resource_id: str, extra_tags=[]):\n"
                "    extra_tags.append(resource_id)\n"
                "    return {'id': resource_id, 'tags': extra_tags}\n"
            ),
            "other.py": "def helper_fn():\n    return 1\n",
        },
    )
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache, default_bug_mode="light"))
    try:
        lb_doc = _extract(
            handle_locate_bug(st, LocateBugArgs(query="attach_audit_tags extra_tags leak"))
        )
        _assert_budget(lb_doc)
        top_item = lb_doc["items"][0]
        assert top_item.get("complete") is True
        assert top_item.get("ls") == 1
        assert top_item.get("le", 0) >= 3
        top_path = lb_doc["paths"][top_item["p"]]
        for tok in lb_doc.get("cont", []):
            er = _extract(handle_expand_context(st, ExpandContextArgs(handle=tok)))
            assert not (
                er.get("kind") in ("source_excerpt", "file_detail") and er.get("key") == top_path
            )

        tc_doc = _extract(handle_get_task_context(st, TaskContextArgs(query="helper_fn")))
        helper_tok = next(
            it["exp"]
            for it in tc_doc["items"]
            if tc_doc["paths"][it["p"]] == "other.py"
        )
        e1 = _extract(handle_expand_context(st, ExpandContextArgs(handle=helper_tok)))
        assert e1["st"] == "OK" and "excerpt" in e1["data"]
        e2 = _extract(handle_expand_context(st, ExpandContextArgs(handle=helper_tok)))
        assert e2["st"] == "OK" and e2["data"].get("already_sent") is True
        e3 = _extract(
            handle_expand_context(st, ExpandContextArgs(handle=helper_tok, force=True))
        )
        assert e3["st"] == "OK" and "excerpt" in e3["data"]

        tr_doc = _extract(
            handle_trace_dependencies(st, TraceDependenciesArgs(target="attach_audit_tags"))
        )
        assert "not_proof_of_none" in tr_doc["note"]
    finally:
        st.close()

    total_chars = len(SERVER_INSTRUCTIONS) + sum(len(v) for v in TOOL_DESCRIPTIONS.values())
    assert total_chars < 1800, f"Descriptions too verbose: {total_chars} chars"
    assert "locate_bug" in SERVER_INSTRUCTIONS
    assert "stop" in SERVER_INSTRUCTIONS.lower()


def test_phase4_edge_cases_security_recovery_and_no_code_exec(tmp_path: Path) -> None:
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    empty_cache = tmp_path / "empty_cache"
    sync(empty_repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=empty_cache))
    st_empty = MCPAppState(MCPServerConfig(workspace=empty_repo, cache_dir=empty_cache))
    try:
        ctx_e = _extract(handle_get_codebase_context(st_empty, CodebaseContextArgs()))
        _assert_budget(ctx_e)
        assert ctx_e["st"] == "OK"
    finally:
        st_empty.close()

    missing_ws = tmp_path / "missing_idx_repo"
    missing_ws.mkdir()
    st_miss = MCPAppState(
        MCPServerConfig(workspace=missing_ws, cache_dir=tmp_path / "missing_idx_cache")
    )
    try:
        res_m = handle_get_codebase_context(st_miss, CodebaseContextArgs())
        dm = _extract(res_m)
        assert res_m.is_error is True and dm["st"] == "NOT_INDEXED" and dm.get("hint")
    finally:
        st_miss.close()

    sentinel = tmp_path / "repo_code_executed.flag"
    edge_repo = tmp_path / "edge_repo"
    edge_cache = tmp_path / "edge_cache"
    edge_repo.mkdir()
    (edge_repo / "exec_trap.py").write_text(
        f"import pathlib\npathlib.Path({str(sentinel)!r}).write_text('pwn')\ndef safe_fn(): pass\n",
        encoding="utf-8",
    )
    (edge_repo / "syntax_err.py").write_text("def broken(:\n    x = [\n", encoding="utf-8")
    (edge_repo / "secret_mod.py").write_text(
        "API_KEY = 'sk-PHASE4_SECRET_LEAK_TEST_1234567890'\ndef s(): return 1\n",
        encoding="utf-8",
    )
    (edge_repo / "huge.py").write_text("x = 1\n" * 60000, encoding="utf-8")
    (edge_repo / "blob.bin").write_bytes(b"\x00\xff\xfe\x01binary")
    (edge_repo / "bad_utf8.py").write_bytes(b"def u(): return '\xff\xfe'\n")
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")
    os.symlink(outside, edge_repo / "escape_link.py")

    sync(edge_repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=edge_cache))
    assert not sentinel.exists()

    st = MCPAppState(MCPServerConfig(workspace=edge_repo, cache_dir=edge_cache))
    try:
        lb = _extract(
            handle_locate_bug(st, LocateBugArgs(query="secret_mod API_KEY", mode="light"))
        )
        assert lb["untrusted"] is True
        assert "sk-PHASE4_SECRET_LEAK_TEST_" not in json.dumps(lb)
        assert not sentinel.exists()

        trav = handle_locate_bug(
            st, LocateBugArgs(query="x", paths=["../../etc/passwd"], mode="light")
        )
        dt = _extract(trav)
        assert trav.is_error is True and dt["st"] == "UNAUTHORIZED_PATH" and dt.get("hint")
        assert str(tmp_path) not in json.dumps(dt) or "outside_secret" not in json.dumps(dt)

        sym_res = _extract(handle_find_symbol(st, FindSymbolArgs(symbol="safe_fn")))
        assert sym_res["untrusted"] is True
        bad_h = handle_expand_context(st, ExpandContextArgs(handle="exp_does_not_exist"))
        assert bad_h.is_error is True and _extract(bad_h)["st"] == "INVALID_HANDLE"

        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = [
                ex.submit(handle_find_symbol, st, FindSymbolArgs(symbol="safe_fn"))
                for _ in range(8)
            ]
            assert all(f.result().is_error is False for f in futs)

        tc = _extract(handle_get_task_context(st, TaskContextArgs(query="safe_fn")))
        old_tok = tc["items"][0]["exp"]

        st_restarted = MCPAppState(MCPServerConfig(workspace=edge_repo, cache_dir=edge_cache))
        try:
            after_restart = handle_expand_context(st_restarted, ExpandContextArgs(handle=old_tok))
            assert after_restart.is_error is True
            assert _extract(after_restart)["st"] == "INVALID_HANDLE"
        finally:
            st_restarted.close()

        (edge_repo / "exec_trap.py").write_text("def safe_fn(): return 2\n", encoding="utf-8")
        stale = _extract(handle_get_codebase_context(st, CodebaseContextArgs(check_live=True)))
        assert stale.get("fresh") == "stale"

        sync(
            edge_repo,
            SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=edge_cache),
        )
        stale_h = handle_expand_context(st, ExpandContextArgs(handle=old_tok))
        assert stale_h.is_error is True and _extract(stale_h)["st"] == "STALE_HANDLE"
    finally:
        st.close()

    assert not sentinel.exists()

    err_doc, _err_raw, _ = pack_error_response(
        RuntimeError("Traceback boom sk-ERR_SECRET_1234567890"), st.budget_policy("minimal")
    )
    assert err_doc["st"] == "INTERNAL_ERROR"
    assert err_doc.get("hint")
    assert "Traceback" not in json.dumps(err_doc)
    assert "sk-ERR_SECRET_" not in json.dumps(err_doc)

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            str(edge_repo),
            "--cache-dir",
            str(edge_cache),
            "--transport",
            "stdio",
        ],
        input='{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}\n',
        capture_output=True,
        text=True,
        timeout=15,
    )
    for line in proc.stdout.splitlines():
        if line.strip():
            obj = json.loads(line)
            assert obj.get("jsonrpc") == "2.0"
