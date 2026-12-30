"""Phase P.1 regression tests: root-path normalization, coverage-aware budget & folded-sibling
suppression, model-friendly expand_context aliases, graph-based related-test retrieval, and
repository-aware read-only test runner discovery.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from mcp import Client

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.markdown_renderer import cap_bug_markdown_doc
from ontograph.intelligence.verification import (
    build_verification_hints,
    discover_test_runner,
    format_verification_markdown,
)
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_expand_context, handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import ExpandContextArgs, LocateBugArgs
from ontograph.mcp.server import build_mcp_server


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


def test_p1_safe_workspace_root_path_normalization_and_traversal_guards(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "root_path_ws",
        {
            "src/codec.py": (
                "def decode_frame(raw: str) -> str:\n"
                "    if 'ERR_BAD_FRAME' in raw:\n"
                "        raise ValueError('ERR_BAD_FRAME')\n"
                "    return raw.strip()\n"
            ),
            ".env": "SECRET_KEY=topsecretvalue12345\n",
        },
    )
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            wire_format="markdown",
            tool_profile="compact",
            default_bug_mode="light",
        )
    )
    try:
        # Harmless workspace-root aliases and leading "./" or trailing "/" MUST succeed.
        for ok_paths in ([".", "./"], ["."], ["./src/codec.py"], ["src/"]):
            res = handle_locate_bug(
                st,
                LocateBugArgs(query="ERR_BAD_FRAME decode_frame", paths=ok_paths),
                output_mode="text",
            )
            assert res.is_error is False, f"Unexpected error for paths={ok_paths}: {res.content}"
            txt = str(getattr(res.content[0], "text", ""))
            assert "decode_frame" in txt

        # Traversal, absolute paths, and secret files MUST still be rejected strictly!
        for bad_paths in ([".."], ["../etc/passwd"], ["src/../.env"], [".env"], ["/etc/passwd"]):
            res_bad = handle_locate_bug(
                st,
                LocateBugArgs(query="ERR_BAD_FRAME decode_frame", paths=bad_paths),
                output_mode="text",
            )
            assert res_bad.is_error is True, f"Expected rejection for paths={bad_paths}"
            txt_bad = str(getattr(res_bad.content[0], "text", ""))
            assert "UNAUTHORIZED_PATH" in txt_bad
    finally:
        st.close()


def test_p1_expand_context_accepts_handle_id_and_batched_ids_within_wire_ceiling(
    tmp_path: Path,
) -> None:
    # Direct schema validation for handle / id / ids aliases.
    a1 = ExpandContextArgs(handle="exp_abcd1234")
    assert a1.resolved_handle == "exp_abcd1234"
    a2 = ExpandContextArgs(id="exp_efgh5678")
    assert a2.resolved_handle == "exp_efgh5678"
    a3 = ExpandContextArgs(ids=["exp_ijkl9012"])
    assert a3.resolved_handle == "exp_ijkl9012"

    long_mod = "\n".join(
        f"def step_{i}(val: int) -> int:\n    return val + {i}\n" for i in range(60)
    )
    repo, cache = _make_repo(
        tmp_path,
        "exp_ws",
        {
            "src/alpha.py": long_mod + "\ndef target_alpha():\n    raise RuntimeError('E_ALP')\n",
            "src/beta.py": long_mod + "\ndef target_beta():\n    raise RuntimeError('E_BET')\n",
        },
    )
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="light",
    )
    srv, st = build_mcp_server(cfg)

    async def _run() -> None:
        async with Client(srv) as client:
            tools_res = await client.list_tools()
            wire_b = len(
                tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
            )
            assert wire_b <= 1_900, f"compact tools/list exceeded 1900B: {wire_b}B"

            r_lb = await client.call_tool("locate_bug", {"query": "E_ALP target_alpha E_BET"})
            txt = str(getattr(r_lb.content[0], "text", ""))
            assert 'Expand handles (pass handle="..."):' in txt
            tail = txt.split('Expand handles (pass handle="..."):', 1)[1].splitlines()[0]
            handles = [h.strip() for h in tail.split(",") if h.strip()]
            assert handles

            # Single-handle via `ids` alias MUST succeed!
            r_ids = await client.call_tool("expand_context", {"ids": [handles[0]]})
            assert r_ids.is_error is False
            assert len(str(getattr(r_ids.content[0], "text", ""))) > 20

            # Multi-handle batch via `ids` MUST succeed when >= 2 handles exist!
            if len(handles) >= 2:
                r_batch = await client.call_tool("expand_context", {"ids": handles[:2]})
                assert r_batch.is_error is False
                assert "---" in str(getattr(r_batch.content[0], "text", ""))

            # Direct handler call with `ids` alias also works.
            res_direct = handle_expand_context(st, ExpandContextArgs(ids=[handles[0]]))
            assert res_direct.is_error is False

    try:
        asyncio.run(_run())
    finally:
        st.close()


def test_p1_folded_sibling_dropped_before_complete_cross_file_target() -> None:
    folded_big = "\n".join(f"  line_{i}();" for i in range(180))
    doc = {
        "v": "ontograph-pack-v1",
        "type": "bug_localization",
        "st": "OK",
        "ranker": "compact_gnn",
        "paths": ["src/core.ts", "src/driver_a.ts", "src/driver_b.ts"],
        "items": [
            {
                "rk": 1,
                "p": 0,
                "primary": True,
                "ls": 10,
                "le": 15,
                "complete": True,
                "ex": "function mapParam(v: unknown) {\n  throw new Error('Unexpected');\n}",
                "spans": [
                    {
                        "ls": 20,
                        "le": 220,
                        "sym": "giantHelper",
                        "folded": True,
                        "partial": True,
                        "ex": folded_big,
                    }
                ],
            },
            {
                "rk": 2,
                "p": 1,
                "ls": 10,
                "le": 12,
                "complete": True,
                "ex": "escapeVal(s: string) {\n  return s.replace(/'/g, \"''\");\n}",
            },
            {
                "rk": 3,
                "p": 2,
                "ls": 10,
                "le": 12,
                "complete": True,
                "ex": "escapeVal(s: string) {\n  return s.replace(/'/g, \"''\");\n}",
            },
        ],
    }
    trimmed, rendered = cap_bug_markdown_doc(doc, max_bytes=1_500)
    # Folded sibling span MUST be dropped BEFORE complete #2/#3 cross-file bodies!
    assert "driver_a.ts:10-12" in rendered
    assert "driver_b.ts:10-12" in rendered
    assert "giantHelper" not in rendered
    assert trimmed["items"][0].get("spans") == []


def test_p1_graph_related_tests_and_monorepo_runner_discovery(tmp_path: Path) -> None:
    repo, cache = _make_repo(
        tmp_path,
        "mono_ws",
        {
            "packages/core/package.json": json.dumps(
                {
                    "name": "core",
                    "scripts": {"test": "vitest run"},
                    "devDependencies": {"vitest": "^3.0.0", "tsx": "^4.0.0"},
                }
            ),
            "packages/core/vitest.config.ts": "export default {};\n",
            "packages/core/src/codec.ts": (
                "export function parseTokenStream(raw: string): string[] {\n"
                "  return raw.split(',');\n"
                "}\n"
            ),
            "packages/core/src/other.ts": (
                "export function inlineBigintParam(v: unknown): string {\n"
                "  if (typeof v === 'number') return String(v);\n"
                "  throw new Error('Unexpected param value: ' + v);\n"
                "}\n"
            ),
            "packages/core/tests/parseTokenStream.test.ts": (
                "import { parseTokenStream } from '../src/codec';\n"
                "test('parses', () => { expect(parseTokenStream('a,b')).toEqual(['a', 'b']); });\n"
            ),
            "integration-tests/tests/inline.test.ts": (
                "import { inlineBigintParam } from '../../packages/core/src/other';\n"
                "test('inline', () => { expect(inlineBigintParam(1)).toBe('1'); });\n"
            ),
        },
    )
    # Create local on-disk .bin stubs (never executed; verified read-only via is_file).
    bin_dir = repo / "packages/core/node_modules/.bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "vitest").write_text("#!/bin/sh\n", encoding="utf-8")
    (bin_dir / "tsx").write_text("#!/bin/sh\n", encoding="utf-8")

    with pin_snapshot(repo, cache_dir=cache) as snap:
        # 1. Target with direct unit test -> lists unit test + exact local vitest command.
        h1 = build_verification_hints(
            snap,
            repo,
            target_paths=["packages/core/src/codec.ts"],
            target_symbols=["parseTokenStream"],
        )
        assert h1 is not None
        assert "packages/core/tests/parseTokenStream.test.ts" in h1.unit_tests
        assert h1.workdir == "packages/core"
        assert h1.runner_cmd == "./node_modules/.bin/vitest run tests/parseTokenStream.test.ts"
        md1 = "\n".join(format_verification_markdown(h1.to_compact_dict()))
        assert "## Verification" in md1
        assert len(md1.encode("utf-8")) <= 340

        # 2. Target with NO local unit test -> reports honest missing note + integration test + tsx.
        h2 = build_verification_hints(
            snap,
            repo,
            target_paths=["packages/core/src/other.ts"],
            target_symbols=["inlineBigintParam"],
        )
        assert h2 is not None
        assert not h2.unit_tests
        assert "no unit test matches inlineBigintParam" in h2.missing_unit_note
        assert "integration-tests/tests/inline.test.ts" in h2.other_tests
        assert "./node_modules/.bin/tsx" in h2.alt_runner

    # 3. End-to-end locate_bug emits ## Verification by default; opt-out honors include_tests=False.
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            wire_format="markdown",
            tool_profile="compact",
            default_bug_mode="light",
        )
    )
    try:
        r_def = handle_locate_bug(
            st, LocateBugArgs(query="parseTokenStream split bug"), output_mode="text"
        )
        txt_def = str(getattr(r_def.content[0], "text", ""))
        assert "## Verification" in txt_def
        assert "parseTokenStream.test.ts" in txt_def
        assert "./node_modules/.bin/vitest run tests/parseTokenStream.test.ts" in txt_def

        r_opt_out = handle_locate_bug(
            st,
            LocateBugArgs(query="parseTokenStream split bug", include_tests=False),
            output_mode="text",
        )
        txt_opt = str(getattr(r_opt_out.content[0], "text", ""))
        assert "## Verification" not in txt_opt
        assert "parseTokenStream.test.ts" not in txt_opt
    finally:
        st.close()


def test_p1_polyglot_runner_discovery_python_and_maven(tmp_path: Path) -> None:
    py_repo = tmp_path / "py_proj"
    (py_repo / "src").mkdir(parents=True)
    (py_repo / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (py_repo / ".venv/bin").mkdir(parents=True)
    (py_repo / ".venv/bin/pytest").write_text("#!/bin/sh\n", encoding="utf-8")
    cmd, wd, _alt = discover_test_runner(
        py_repo, "src/app.py", sample_unit_test="tests/test_app.py"
    )
    assert cmd == ".venv/bin/pytest -q tests/test_app.py"
    assert wd == ""

    java_repo = tmp_path / "java_proj"
    (java_repo / "src").mkdir(parents=True)
    (java_repo / "pom.xml").write_text("<project/>", encoding="utf-8")
    (java_repo / "mvnw").write_text("#!/bin/sh\n", encoding="utf-8")
    cmd_j, wd_j, _ = discover_test_runner(java_repo, "src/App.java")
    assert cmd_j == "./mvnw test"
    assert wd_j == ""
