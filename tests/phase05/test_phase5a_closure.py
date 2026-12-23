from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path
from typing import Any

import pytest

from ontograph.api import IndexPolicy, SyncOptions, get_index_status, pin_snapshot, sync
from ontograph.cli import main as cli_main
from ontograph.context_packing.budget import estimate_tokens_conservative, serialize_compact_json
from ontograph.context_packing.expansion import BudgetedExpansionStore
from ontograph.inference.config import InferenceConfig
from ontograph.inference.engine import InferenceEngine
from ontograph.mcp.client_configs import generate_deeplink
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_get_index_status,
    handle_locate_bug,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import ExpandContextArgs, IndexStatusArgs, LocateBugArgs
from ontograph.setup_ux import resolve_ontograph_executable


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


def test_sent_tracking_principal_isolation_intervals_and_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = "\n".join(f"line_{i} = {i}" for i in range(1, 35)) + "\n"
    repo, cache = _make_repo(tmp_path, "sent_iso", {"mod.py": body})
    ws_id = str(get_index_status(repo, cache_dir=cache)["workspace_id"])
    store = BudgetedExpansionStore(max_handles=16, ttl_s=60.0)

    with pin_snapshot(repo, cache_dir=cache) as snap:
        h_alice = store.register(
            workspace_id=ws_id,
            generation=snap.generation,
            snapshot_id=snap.snapshot_id,
            target_kind="source_excerpt",
            target_key="mod.py",
            principal_id="alice",
        )
        h_bob = store.register(
            workspace_id=ws_id,
            generation=snap.generation,
            snapshot_id=snap.snapshot_id,
            target_kind="source_excerpt",
            target_key="mod.py",
            principal_id="bob",
        )

        r_a1 = store.expand(
            snap,
            token=h_alice.token,
            workspace_id=ws_id,
            principal_id="alice",
            line_start=1,
            line_end=5,
        )
        assert r_a1.status == "OK" and "excerpt" in r_a1.payload

        r_b1 = store.expand(
            snap,
            token=h_bob.token,
            workspace_id=ws_id,
            principal_id="bob",
            line_start=1,
            line_end=5,
        )
        assert r_b1.status == "OK" and "excerpt" in r_b1.payload
        assert not r_b1.payload.get("already_sent")

        r_a2 = store.expand(
            snap,
            token=h_alice.token,
            workspace_id=ws_id,
            principal_id="alice",
            line_start=20,
            line_end=25,
        )
        assert r_a2.status == "OK" and "excerpt" in r_a2.payload

        r_gap = store.expand(
            snap,
            token=h_alice.token,
            workspace_id=ws_id,
            principal_id="alice",
            line_start=10,
            line_end=15,
        )
        assert r_gap.status == "OK" and "excerpt" in r_gap.payload
        assert not r_gap.payload.get("already_sent")

        store.mark_sent(
            workspace_id=ws_id,
            snapshot_id=snap.snapshot_id,
            path="mod.py",
            line_start=6,
            line_end=9,
            principal_id="alice",
        )
        r_merged = store.expand(
            snap,
            token=h_alice.token,
            workspace_id=ws_id,
            principal_id="alice",
            line_start=4,
            line_end=12,
        )
        assert r_merged.status == "OK" and r_merged.payload.get("already_sent") is True

        def _boom(*_a: Any, **_kw: Any) -> Any:
            raise OSError("disk read failed")

        monkeypatch.setattr(snap, "read_source", _boom)
        r_fail = store.expand(
            snap,
            token=h_alice.token,
            workspace_id=ws_id,
            principal_id="alice",
            line_start=28,
            line_end=32,
        )
        assert r_fail.status == "OK" and r_fail.payload.get("excerpt") == ""
        assert not store._was_sent(ws_id, snap.snapshot_id, "mod.py", 28, 32, "alice")


def test_locate_bug_tight_budget_does_not_mark_unsent_excerpt(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "tight_lb",
        {
            "auth.py": "def verify_session(tok):\n    return tok is not None\n",
        },
    )
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache, default_bug_mode="light"))
    try:
        dense_errs = "\n".join(
            f"ValueError: authentication failure variant_{i} invalid token state"
            for i in range(6)
        )
        lb_tight = _extract(
            handle_locate_bug(
                st,
                LocateBugArgs(
                    query="verify_session authentication failure",
                    log=dense_errs,
                    mode="light",
                    budget=400,
                ),
            )
        )
        _assert_budget(lb_tight)
        assert lb_tight["items"]
        assert "ex" not in lb_tight["items"][0]
        assert not st.expansions._was_sent(
            lb_tight["ws"], lb_tight["snap"], "auth.py", 1, 2, None
        )
        expanded_paths = [
            _extract(handle_expand_context(st, ExpandContextArgs(handle=tok))).get("key")
            for tok in lb_tight.get("cont", [])
        ]
        assert "auth.py" in expanded_paths
    finally:
        st.close()


def test_truncated_expand_context_does_not_mark_full_range_sent(tmp_path: Path) -> None:
    long_body = "\n".join(f"def fn_{i}(): return '{'x' * 30}_{i}'" for i in range(1, 30)) + "\n"
    repo, cache = _make_repo(tmp_path, "trunc_exp", {"big.py": long_body})
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache, default_bug_mode="light"))
    try:
        with pin_snapshot(repo, cache_dir=cache) as snap:
            h = st.expansions.register(
                workspace_id=st.workspace_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="source_excerpt",
                target_key="big.py",
                meta={"line_start": 1, "line_end": 29},
            )
        doc_trunc = _extract(
            handle_expand_context(st, ExpandContextArgs(handle=h.token, budget=512))
        )
        _assert_budget(doc_trunc)
        assert doc_trunc.get("trunc") is True
        assert not st.expansions._was_sent(st.workspace_id, doc_trunc["snap"], "big.py", 1, 29)
    finally:
        st.close()


def test_index_status_respects_allow_gnn_and_sanitizes_bundle_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, cache = _make_repo(tmp_path, "gnn_pol", {"a.py": "x = 1\n"})
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache, default_bug_mode="auto"))
    try:
        eng = InferenceEngine(InferenceConfig(allow_gnn=False))
        st._bug_engine = eng
        doc = _extract(handle_get_index_status(st, IndexStatusArgs()))
        _assert_budget(doc)
        assert doc["caps"]["rankers"]["graph"]["available"] is False
        assert "graph" not in doc["caps"]["modes"]
    finally:
        st.close()

    bad_root = tmp_path / "secret_dir_name_for_test"
    bad_gnn = bad_root / "compact_typed_s42_full_v1"
    bad_gnn.mkdir(parents=True)
    (bad_gnn / "gnn_config.json").write_text("{bad", encoding="utf-8")
    monkeypatch.setattr("ontograph.inference.engine._module_available", lambda _m: True)
    st2 = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache, model_root=bad_root))
    try:
        doc2 = _extract(handle_get_index_status(st2, IndexStatusArgs()))
        reason = str(doc2["caps"]["rankers"]["graph"]["reason"])
        assert reason.startswith("bundle_invalid:")
        assert str(tmp_path) not in reason
    finally:
        st2.close()


def test_resolve_executable_without_venv_on_path_and_deeplink_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_venv = tmp_path / "venv" / "bin"
    fake_venv.mkdir(parents=True)
    fake_py = fake_venv / "python"
    fake_py.symlink_to(sys.executable)
    fake_exe = fake_venv / "ontograph"
    fake_exe.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(sys, "executable", str(fake_py))
    monkeypatch.setattr("ontograph.setup_ux.shutil.which", lambda _name: None)
    assert resolve_ontograph_executable() == fake_exe

    vs_uri = generate_deeplink("vscode", tmp_path)
    assert vs_uri is not None
    decoded = json.loads(urllib.parse.unquote(vs_uri.split("?", 1)[1]))
    assert decoded["args"][decoded["args"].index("--bug-mode") + 1] == "auto"

    vs_light = generate_deeplink("vscode", tmp_path, bug_mode="light")
    assert vs_light is not None
    decoded_light = json.loads(urllib.parse.unquote(vs_light.split("?", 1)[1]))
    assert decoded_light["args"][decoded_light["args"].index("--bug-mode") + 1] == "light"

    rc = cli_main(
        [
            "setup",
            "--client",
            "vscode",
            "--workspace",
            str(tmp_path),
            "--mode",
            "auto",
            "--dry-run",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["mode"] == "auto"
