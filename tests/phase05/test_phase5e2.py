from pathlib import Path

import pytest

from ontograph.api import SyncOptions, find_symbol, pin_snapshot, sync
from ontograph.mcp.handlers import _read_best_excerpt_for_file


@pytest.fixture
def fixture(tmp_path: Path):
    root, cache = tmp_path / "repo", tmp_path / "cache"
    root.mkdir()
    (root / "test").mkdir()
    (root / "test/unit.js").write_text("function deliver() {}")
    (root / "unit.js").write_text("""const api = {}, aux = {}
api.deliver = async function nested() {
 return 1
}
aux.deliver = () => 2
api['inspect'] = () => 3
api[key] = () => 4
Box.prototype.dispatch = function () {}
""")
    sync(root, SyncOptions(cache_dir=cache))
    return root, cache


def test_identity(fixture):
    root, cache = fixture
    with pin_snapshot(root, cache_dir=cache) as snap:
        for q in ("api.deliver", "aux.deliver", "api.inspect", "Box.prototype.dispatch"):
            matches = find_symbol(snap, q)
            assert len(matches) == 1 and matches[0].short_name == q.split(".")[-1]
        assert len(find_symbol(snap, "deliver", path_hint="unit.js")) == 2
        assert len(find_symbol(snap, "deliver", path_hint="test/unit.js")) == 1
        assert not find_symbol(snap, "nested")
        assert not find_symbol(snap, "api.key")
        assert all(m.ambiguous for m in find_symbol(snap, "deliver"))


@pytest.mark.parametrize("length", [15, 31, 40, 41, 97, 312])
@pytest.mark.parametrize("before", [1, 43])
def test_span(tmp_path, length, before):
    root, cache = tmp_path / "repo", tmp_path / "cache"
    root.mkdir()
    code = "".join(f"function helper{i}() {{}}\n" for i in range(before))
    code += "function allocate() {\n" + " tick();\n" * (length - 2) + "}\n"
    (root / "unit.js").write_text(code)
    sync(root, SyncOptions(cache_dir=cache))
    with pin_snapshot(root, cache_dir=cache) as snap:
        for frame, terms in [(None, {"allocate"}), (before + 10, set()), (None, {"missing"})]:
            ex = _read_best_excerpt_for_file(
                snap, "unit.js", frame_line=frame, query_terms=terms, excerpt_cap=5000
            )
            if "missing" in terms:
                assert ex is None
            else:
                assert ex and ex[:2] == (before + 1, before + length)


def test_upgrade_and_rename(tmp_path):
    from dataclasses import replace

    from ontograph.index.languages import LANGUAGE_SPECS, LanguageRegistry
    from ontograph.index.pipeline import sync_workspace as pipeline_sync
    from ontograph.intelligence.symbols import trace_dependencies_detailed

    root, cache = tmp_path / "root", tmp_path / "cache"
    root.mkdir()
    old = root / "old.js"
    old.write_text("api.collect = () => 1")
    (root / "other.py").write_text("def unchanged(): pass")
    opts = SyncOptions(cache_dir=cache)
    legacy = LanguageRegistry(
        tuple(
            replace(s, parser_version="old") if s.language_id == "javascript" else s
            for s in LANGUAGE_SPECS
        )
    )
    pipeline_sync(root, opts, registry=legacy)
    assert sync(root, opts).parsed_this_run == 1
    assert sync(root, opts).noop
    old.write_text("api.collect = () => 2")
    new = old.rename(root / "new.js")
    sync(root, opts)
    with pin_snapshot(root, cache_dir=cache) as snap:
        (match,) = find_symbol(snap, "api.collect")
        assert match.file_path == "new.js"
        tr = trace_dependencies_detailed(
            snap, match.symbol_key, workspace_id="local", freshness="verified"
        )
        assert tr.seed_matches[0]["qualname"] == "api.collect"
    new.unlink()
    sync(root, opts)
    with pin_snapshot(root, cache_dir=cache) as snap:
        assert not find_symbol(snap, "api.collect")


def test_distinct_targets_and_nested_frame(tmp_path):
    from ontograph.context_packing.selection import select_spans

    root, cache = tmp_path / "root", tmp_path / "cache"
    root.mkdir()
    (root / "branch.js").write_text("""function reserve() {
  queue(() => {
    log()
  })
  return acquire()
}
function release() { return clear() }
""")
    (root / "other.js").write_text("function acquire() { return reserve() }")
    sync(root, SyncOptions(cache_dir=cache))
    with pin_snapshot(root, cache_dir=cache) as snap:
        paths = ["branch.js", "other.js"]
        assert select_spans(snap, paths, {"release"}, {})[0].start == 7
        assert select_spans(snap, paths, {"reserve"}, {"branch.js": 3})[0].end == 6
        assert len(select_spans(snap, paths, {"acquire", "reserve"}, {})) == 2


def test_dynamic_stdio_first_call(tmp_path):
    import asyncio
    import json
    import sys

    from mcp import Client, StdioServerParameters, types

    parent = tmp_path / "allowed"
    roots = [parent / "north", parent / "south", tmp_path / "outside"]
    for root in roots:
        root.mkdir(parents=True)
        (root / "unit.js").write_text(f"api.route = () => '{root.name}'")
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "ontograph.cli",
            "serve",
            "--workspace",
            "auto",
            "--allowed-root",
            str(parent),
            "--cache-dir",
            str(tmp_path / "cache"),
            "--tool-profile",
            "full",
            "--wire-format",
            "json",
            "--no-live-sync",
        ],
    )
    active = []

    async def callback(ctx):
        return types.ListRootsResult(roots=[types.Root(uri=p.as_uri()) for p in active])

    async def run():
        async with Client(params, list_roots_callback=callback, mode="legacy") as client:
            for root in roots[:2]:
                active[:] = [root]
                res = await client.call_tool("locate_bug", {"query": "api.route", "mode": "light"})
                doc = res.structured_content or json.loads(res.content[0].text)
                assert doc["st"] == "OK", doc.get("hint")
                assert root.name in doc["items"][0]["ex"]
                assert str(tmp_path) not in json.dumps(doc)
            for bad in [roots[:2], roots[2:], [parent]]:
                active[:] = bad
                res = await client.call_tool("locate_bug", {"query": "api.route"})
                assert res.is_error
                assert str(tmp_path) not in res.model_dump_json()

    asyncio.run(run())


def test_stdio_schema_recovery(fixture):
    import asyncio
    import sys

    from mcp import Client, StdioServerParameters

    repo, cache = fixture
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
            "--tool-profile",
            "full",
            "--wire-format",
            "json",
            "--no-live-sync",
        ],
    )

    async def run():
        async with Client(params) as client:
            tools = (await client.list_tools()).tools
            assert len(tools) == 7
            for tool in tools:
                assert tool.input_schema["additionalProperties"] is False
            for name, bad, good in [
                ("get_task_context", {"task": "add error panel"}, {"query": "add error panel"}),
                (
                    "trace_dependencies",
                    {"query": "api.deliver", "direction": "outgoing"},
                    {"target": "api.deliver", "direction": "out"},
                ),
            ]:
                invalid = await client.call_tool(name, bad)
                assert invalid.is_error
                valid = await client.call_tool(name, good)
                assert not valid.is_error

    asyncio.run(run())


def test_new_ignore_blocks_existing_handle(fixture):
    from ontograph.context_packing.expansion import BudgetedExpansionStore
    from ontograph.errors import WorkspaceSecurityError

    root, cache = fixture
    with pin_snapshot(root, cache_dir=cache) as snap:
        store = BudgetedExpansionStore()
        h = store.register(
            workspace_id="w",
            generation=snap.generation,
            snapshot_id=snap.snapshot_id,
            target_kind="source_excerpt",
            target_key="unit.js",
        )
        (root / ".gitignore").write_text("unit.js\n")
        with pytest.raises(WorkspaceSecurityError):
            store.expand(snap, token=h.token, workspace_id="w", force=True)


def test_numeric_cache_preserves_boundaries():
    from ontograph.retrieval.lexical import _extract_doc_tokens, _field_mask

    text = "normal HTTPParser read_HTTPCode HTTPServer foo_tags user_key fooBar " * 20
    terms = [
        "http",
        "bar",
        "parser",
        "tags",
        "tag",
        "user_key",
        "user",
        "server",
        "foo",
        "httpcode",
    ]
    variants = [(t, (t,)) for t in terms]
    expected = sum(1 << i for i, t in enumerate(terms) if t in _extract_doc_tokens(text))
    assert (
        expected == _field_mask(text, variants, b"scope") == _field_mask(text, variants, b"scope")
    )
    assert _field_mask(text.replace("tags", "labels"), variants, b"scope") != expected


def test_study_schedule_and_provider_accounting(tmp_path):
    import json

    from scripts.study_phase05e2 import parse_export, schedule, summarize

    plan = schedule([str(i) for i in range(10)], 3, 52)
    assert len(plan) == 90
    scores = {
        r["trial"]: dict(correct=True, status="complete", total_input_tokens=10, elapsed_ms=200)
        for r in plan
    }
    out = summarize(plan, scores)
    assert out["paired"]["elapsed_ms"]["previous"]["all"]["median"] == 0
    export = tmp_path / "export.json"
    turn = [{"role": "user"}, {"role": "assistant", "tokens": {"input": 50, "cache": {"read": 10}}}]
    export.write_text(json.dumps({"messages": turn + turn}))
    assert parse_export(export, True)["total_input_tokens"] == 50
    assert parse_export(export, False)["total_input_tokens"] == 60


def test_global_preview(tmp_path):
    import json

    from ontograph.mcp.client_configs import generate_client_config

    preview = generate_client_config("opencode", "auto", allowed_roots=(str(tmp_path),))
    command = json.loads(preview.content)["mcp"]["servers"]["ontograph"]["command"]
    assert command[command.index("--allowed-root") + 1] == str(tmp_path)
    assert command[command.index("--workspace") + 1] == "auto"


def test_waiters_and_status(tmp_path):
    import asyncio

    from mcp.types import CallToolResult

    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.lifecycle import MCPAppState
    from ontograph.mcp.server import _run_bounded

    root = tmp_path / "root"
    root.mkdir()
    state = MCPAppState(
        MCPServerConfig(workspace=root, cache_dir=tmp_path / "cache", max_concurrent_requests=1)
    )
    done = state.lifecycle.initial_done
    done.clear()

    def reply():
        return CallToolResult(content=[])

    async def run():
        waiters = [asyncio.create_task(_run_bounded(state, None, reply)) for _ in range(4)]
        await asyncio.sleep(0.05)
        waiters[-1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiters[-1]
        await asyncio.wait_for(_run_bounded(state, None, reply, wait_initial=False), timeout=1)
        assert not done.is_set()
        done.set()
        assert all(not res.is_error for res in await asyncio.gather(*waiters[:-1]))

    try:
        asyncio.run(run())
    finally:
        done.set()
        state.close()


def test_roots_no_backchannel_fallback_and_empty_roots_rejection(tmp_path, monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace

    from mcp.shared.exceptions import NoBackChannelError

    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.lifecycle import MCPAppState
    from ontograph.mcp.server import _resolve_tool_state
    from ontograph.mcp.workspace_resolver import WorkspaceStateRegistry

    allowed = tmp_path / "allowed"
    proj = allowed / "repo"
    outside = tmp_path / "outside"
    proj.mkdir(parents=True)
    outside.mkdir(parents=True)
    (proj / "app.py").write_text("x = 1\n", encoding="utf-8")
    (outside / "secret.py").write_text("y = 2\n", encoding="utf-8")

    cfg = MCPServerConfig(
        workspace=proj,
        allowed_roots=(allowed,),
        cache_dir=tmp_path / "cache",
        dynamic_workspace=True,
        auto_index=False,
        live_sync=False,
    )
    base_state = MCPAppState(cfg)
    registry = WorkspaceStateRegistry(cfg)

    class _FakeSession:
        def __init__(self, *, mode):
            self._mode = mode

        async def list_roots(self):
            if self._mode == "no_backchannel":
                raise NoBackChannelError("no back-channel")
            return SimpleNamespace(roots=[])

    def _ctx(mode):
        return SimpleNamespace(
            client_capabilities=SimpleNamespace(roots=SimpleNamespace(list_changed=None)),
            session=_FakeSession(mode=mode),
            protocol_version="2025-06-18",
        )

    async def _run():
        monkeypatch.chdir(proj)
        st_ok, err_ok = await _resolve_tool_state(
            cfg, base_state, registry, _ctx("no_backchannel"), None
        )
        assert err_ok is None and st_ok is not None
        assert st_ok.authorizer.root == proj.resolve()

        monkeypatch.chdir(outside)
        st_out, err_out = await _resolve_tool_state(
            cfg, base_state, registry, _ctx("no_backchannel"), None
        )
        assert st_out is None and err_out is not None and err_out.is_error
        doc_out = err_out.structured_content or json.loads(err_out.content[0].text)
        assert doc_out["st"] == "WORKSPACE_UNAUTHORIZED"

        monkeypatch.chdir(proj)
        st_emp, err_emp = await _resolve_tool_state(
            cfg, base_state, registry, _ctx("empty"), None
        )
        assert st_emp is None and err_emp is not None and err_emp.is_error
        doc_emp = err_emp.structured_content or json.loads(err_emp.content[0].text)
        assert doc_emp["st"] == "WORKSPACE_UNRESOLVED"

    try:
        asyncio.run(_run())
    finally:
        registry.close_all()
        base_state.close()
