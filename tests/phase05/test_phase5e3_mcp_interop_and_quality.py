from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.context_packing.selection import select_spans, tokenize_query_terms
from ontograph.mcp.client_configs import generate_client_config
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.setup_ux import _resolve_target_path


def _build_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    for rel, body in files.items():
        fp = repo / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(body, encoding="utf-8")
    cache = tmp_path / "cache"
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_stdio_auto_mode_text_for_antigravity_and_structured_for_mcp_sdk(tmp_path: Path) -> None:
    repo, cache = _build_repo(
        tmp_path,
        {"app/core.py": "def compute_total(a: int, b: int) -> int:\n    return a + b\n"},
    )
    for client_name, expect_text in (("antigravity-cli", True), ("mcp-test-client", False)):
        proc = subprocess.Popen(
            [
                sys.executable,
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
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert proc.stdin is not None and proc.stdout is not None
        try:
            proc.stdin.write(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {},
                            "clientInfo": {"name": client_name, "version": "1.6.3"},
                        },
                    }
                )
                + "\n"
            )
            proc.stdin.flush()
            init_resp = json.loads(proc.stdout.readline())
            assert "result" in init_resp
            proc.stdin.write(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
                + "\n"
            )
            proc.stdin.flush()
            proc.stdin.write(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "get_index_status", "arguments": {}},
                    }
                )
                + "\n"
            )
            proc.stdin.flush()
            call_resp = json.loads(proc.stdout.readline())
            res = call_resp["result"]
            if expect_text:
                assert len(res["content"]) == 1
                assert json.loads(res["content"][0]["text"])["st"] == "OK"
                assert res.get("structuredContent") is None
            else:
                assert len(res["content"]) == 0
                assert res["structuredContent"]["st"] == "OK"
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def test_client_configs_emit_text_mode_for_antigravity_and_gemini(tmp_path: Path) -> None:
    for cid in ("antigravity", "gemini-cli"):
        out = generate_client_config(cid, tmp_path, bug_mode="light")
        cfg = json.loads(out.content)
        args = cfg["mcpServers"]["ontograph"]["args"]
        idx = args.index("--output-mode")
        assert args[idx + 1] == "text"


def test_setup_prefers_existing_jsonc_sibling(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    existing = ws / "opencode.jsonc"
    existing.write_text("// comment\n{}\n", encoding="utf-8")
    target, label, root_key = _resolve_target_path("opencode", ws, "project")
    assert target == existing
    assert label.endswith(".jsonc")
    assert root_key == "mcp.servers"


def test_large_enclosing_function_yields_to_nested_handler(tmp_path: Path) -> None:
    filler = "\n".join(f"  const item{i} = {i};" for i in range(130))
    code = (
        "export function PlaylistView() {\n"
        f"{filler}\n"
        "  const handleShuffle = () => {\n"
        "    const shuffled = [...songs].sort(() => Math.random() - 0.5);\n"
        "    return savePlaylistOrder(shuffled);\n"
        "  };\n"
        "  return handleShuffle();\n"
        "}\n"
    )
    repo, cache = _build_repo(tmp_path, {"web/PlaylistView.tsx": code})
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache, default_bug_mode="light"))
    snap, _ = st.open_snapshot()
    try:
        q = "playlist shuffle order snaps back"
        choices = select_spans(
            snap,
            ["web/PlaylistView.tsx"],
            tokenize_query_terms(q),
            {},
            ranks={"web/PlaylistView.tsx": 1},
        )
        assert choices
        assert "handleShuffle" in choices[0].name
        assert choices[0].end - choices[0].start < 20
    finally:
        snap.close()


def test_unmatched_explicit_identifier_downgrades_to_weak_and_skips_manifest_pad(
    tmp_path: Path,
) -> None:
    repo, cache = _build_repo(
        tmp_path,
        {
            "src/stream.py": (
                "def flush_frame_buffer(buf):\n"
                "    if not buf:\n"
                "        return False\n"
                "    buf.clear()\n"
                "    return True\n"
            ),
            "go.mod": "module demo/router\n\ngo 1.22\n",
            "src/router.java": (
                "public class EdgeRouter {\n"
                "    public String route(String hdr) {\n"
                '        if (hdr == "eu") return "eu";\n'
                '        return "us";\n'
                "    }\n"
                "}\n"
            ),
        },
    )
    st = MCPAppState(MCPServerConfig(workspace=repo, cache_dir=cache, default_bug_mode="light"))
    r1 = handle_locate_bug(
        st,
        LocateBugArgs(query="GraphQLSubscriptionBroker fails to flush frame buffer"),
        output_mode="structured",
    )
    d1 = r1.structured_content
    assert d1 is not None
    assert d1["st"] == "WEAK_EVIDENCE"
    assert d1["ev_str"] == "weak"
    assert "explicit_query_identifiers_unmatched" in d1.get("lim", [])

    r2 = handle_locate_bug(
        st,
        LocateBugArgs(query="requests routed incorrectly"),
        output_mode="structured",
    )
    d2 = r2.structured_content
    assert d2 is not None
    paths2 = d2.get("paths", [])
    ex_paths2 = [paths2[it["p"]] for it in d2.get("items", []) if it.get("ex")]
    assert "go.mod" not in ex_paths2
