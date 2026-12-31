from __future__ import annotations

import asyncio
import json
from pathlib import Path

from mcp import Client

from ontograph.cli import main as cli_main
from ontograph.config import IndexPolicy
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.mcp.client_configs import ALL_CLIENTS, generate_ide_rules
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.server import SERVER_INSTRUCTIONS, build_mcp_server
from ontograph.setup_ux import apply_rules_update


def _make_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pricing.py").write_text(
        "\n".join(
            [
                "def discount_rate(tier: str) -> float:",
                "    return 0.2 if tier == 'pro' else 0.0",
                "",
                "def calculate_price(amount: float, tier: str) -> float:",
                "    rate = discount_rate(tier)",
                "    return round(amount * (1.0 - rate), 2)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "checkout.py").write_text(
        "from pricing import calculate_price\n\n"
        "def bill_customer(amount: float, tier: str) -> float:\n"
        "    return calculate_price(amount, tier)\n",
        encoding="utf-8",
    )
    cache = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    return repo, cache


def test_compact_3_tool_profile_schema_size_and_end_to_end(tmp_path: Path) -> None:
    repo, cache = _make_repo(tmp_path)
    cfg = MCPServerConfig(
        workspace=repo,
        cache_dir=cache,
        auto_index=False,
        live_sync=False,
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="light",
    )
    srv, state = build_mcp_server(cfg)

    async def _run() -> None:
        async with Client(srv) as client:
            tools_res = await client.list_tools()
            names = sorted(t.name for t in tools_res.tools)
            assert names == ["expand_context", "inspect_symbol", "locate_bug"]

            schema_b = sum(
                len(json.dumps(t.input_schema, separators=(",", ":")).encode("utf-8"))
                for t in tools_res.tools
            )
            desc_b = sum(len((t.description or "").encode("utf-8")) for t in tools_res.tools)
            instr_b = len(SERVER_INSTRUCTIONS.encode("utf-8"))
            total_b = schema_b + desc_b + instr_b
            assert total_b < 2400, f"compact tools/list overhead too large: {total_b}B"

            conv_meta = {"conversation_id": "conv-phase74-e2e"}
            r_bug = await client.call_tool(
                "locate_bug",
                {"query": "calculate_price discount_rate", "budget": "deep"},
                meta=conv_meta,  # type: ignore[arg-type]
            )
            bug_txt = r_bug.content[0].text
            assert bug_txt.startswith("# Bug Localization")
            assert "calculate_price" in bug_txt

            r_sym_dup = await client.call_tool(
                "inspect_symbol",
                {"symbol": "calculate_price"},
                meta=conv_meta,  # type: ignore[arg-type]
            )
            assert "ALREADY DELIVERED" in r_sym_dup.content[0].text

            # Bare STDIO without verified conversation metadata fails open safely.
            r_sym_unverified = await client.call_tool(
                "inspect_symbol", {"symbol": "calculate_price"}
            )
            assert "def calculate_price" in r_sym_unverified.content[0].text

            r_sym_new = await client.call_tool(
                "inspect_symbol", {"symbol": "bill_customer", "include_deps": True}
            )
            sym_txt = r_sym_new.content[0].text
            assert "bill_customer" in sym_txt

            r_arch = await client.call_tool(
                "locate_bug", {"task_type": "architecture", "budget": "minimal"}
            )
            assert "# Codebase Context" in r_arch.content[0].text

            r_arch_q = await client.call_tool(
                "locate_bug",
                {
                    "query": "calculate_price discount",
                    "task_type": "architecture",
                    "budget": "deep",
                },
            )
            assert "# Bug Localization" in r_arch_q.content[0].text

            r_st = await client.call_tool("expand_context", {"handle": "status"})
            assert "# Status: OK" in r_st.content[0].text

    try:
        asyncio.run(_run())
    finally:
        state.close()


def test_dynamic_workspace_registry_propagates_wire_format_and_tool_profile(
    tmp_path: Path,
) -> None:
    from ontograph.mcp.workspace_resolver import WorkspaceStateRegistry

    repo = tmp_path / "dyn_repo"
    repo.mkdir()
    (repo / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    tpl = MCPServerConfig(
        workspace=repo,
        cache_dir=tmp_path / "cache",
        dynamic_workspace=True,
        allowed_roots=(tmp_path,),
        output_mode="text",
        wire_format="markdown",
        tool_profile="compact",
        default_bug_mode="fast",
    )
    reg = WorkspaceStateRegistry(tpl)
    try:
        st = reg.get_or_create(repo)
        assert st.config.wire_format == "markdown"
        assert st.config.tool_profile == "compact"
    finally:
        reg.close_all()


def test_universal_ide_rules_generation_and_idempotent_merge(tmp_path: Path) -> None:
    for cid in ALL_CLIENTS:
        r = generate_ide_rules(cid)
        assert r.target_path
        assert r.marker_start in r.content and r.marker_end in r.content
        assert "COMPLETE FILE" in r.content
        if cid == "cursor":
            assert "alwaysApply: true" in r.content

    ws = tmp_path / "proj"
    ws.mkdir()
    agents_md = ws / "AGENTS.md"
    agents_md.write_text("# Team Guidelines\nKeep PRs small.\n", encoding="utf-8")

    r1 = apply_rules_update(client="opencode", workspace_root=ws)
    assert r1.action == "merged"
    txt1 = agents_md.read_text(encoding="utf-8")
    assert "Keep PRs small." in txt1
    assert "ontograph:rules:start" in txt1

    r2 = apply_rules_update(client="opencode", workspace_root=ws)
    assert r2.action == "unchanged"


def test_setup_cli_compact_profile_and_install_rules(
    tmp_path: Path, capsys: object, monkeypatch: object
) -> None:
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(tmp_path / "cache_root"))  # type: ignore[attr-defined]
    repo = tmp_path / "app"
    repo.mkdir()
    (repo / "main.py").write_text("def run():\n    return 42\n", encoding="utf-8")

    rc = cli_main(
        [
            "setup",
            "--client",
            "cursor",
            "--workspace",
            str(repo),
            "--tool-profile",
            "compact",
            "--wire-format",
            "markdown",
            "--install-rules",
            "--yes",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert out["ok"] is True
    assert out["handshake"]["tools_count"] == 3
    assert out["rules_action"] == "created"
    mdc = repo / ".cursor" / "rules" / "ontograph.mdc"
    assert mdc.is_file()
    assert "alwaysApply: true" in mdc.read_text(encoding="utf-8")
    mcp_cfg = json.loads((repo / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
    args = mcp_cfg["mcpServers"]["ontograph"]["args"]
    assert "--wire-format" in args and "markdown" in args
    assert "--tool-profile" in args and "compact" in args
