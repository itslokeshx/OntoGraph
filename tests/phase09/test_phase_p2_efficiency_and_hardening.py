"""Phase P.2 regression tests: search compaction, crash sanitizer, hardening, & masking."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from ontograph.config import default_workspace_cache_dir, workspace_id_for
from ontograph.intelligence.adapters import (
    classify_tool_eligibility,
    handle_hook_stdin,
    process_adapter_tool_result,
    render_opencode_plugin_js,
)
from ontograph.intelligence.session_ledger import (
    normalize_command_key,
    plan_observation_masking,
)
from ontograph.intelligence.terminal import (
    TerminalRecoveryStore,
    has_runtime_crash_noise,
)
from ontograph.mcp.client_configs import generate_client_config, generate_ide_rules
from ontograph.mcp.server import SERVER_INSTRUCTIONS


def _make_ws(tmp_path: Path) -> tuple[Path, Path]:
    ws = tmp_path / "repo"
    (ws / "pkg-a" / "src").mkdir(parents=True)
    (ws / "pkg-b" / "src").mkdir(parents=True)
    src_lines = [f"export function fn_{i}(x: number) {{ return x + {i}; }}" for i in range(1, 90)]
    (ws / "pkg-a" / "src" / "core.ts").write_text("\n".join(src_lines) + "\n", encoding="utf-8")
    (ws / "pkg-b" / "src" / "helper.ts").write_text("export const H = 1;\n", encoding="utf-8")
    return ws, tmp_path / "cache_root"


def test_p2_native_grep_and_glob_compaction_with_full_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, cache_root = _make_ws(tmp_path)
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))

    # 1. Small native grep passes through byte-identically.
    small = f"Found 2 matches\n{ws}/pkg-a/src/core.ts:\n  Line 1: export function fn_1()\n"
    r_small = process_adapter_tool_result(
        client="opencode",
        tool_name="grep",
        pattern="fn_1",
        output_text=small,
        workspace_dir=str(ws),
        session_id="ses_p2_test_001",
    )
    assert r_small["modified"] is False
    assert r_small["byte_identical"] is True

    # 2. Oversized OpenCode multi-line native grep compacts with diversity + recovery.
    blocks = ["Found 84 matches"]
    for i in range(14):
        blocks.append(f"{ws}/pkg-b/src/gen_{i}.ts:")
        for ln in range(10, 16):
            blocks.append(f"  Line {ln}: const val_{ln} = formatToken(input_{i});")
        blocks.append("")
    blocks.append(f"{ws}/pkg-a/src/core.ts:")
    blocks.append("  Line 42: export function formatToken(x: string): string {")
    blocks.append("")
    big_grep = "\n".join(blocks)
    assert len(big_grep.encode("utf-8")) > 4_000

    r_big = process_adapter_tool_result(
        client="opencode",
        tool_name="grep",
        pattern="formatToken",
        output_text=big_grep,
        workspace_dir=str(ws),
        session_id="ses_p2_test_001",
    )
    assert r_big["modified"] is True
    assert r_big["reduction_pct"] >= 55.0
    assert "pkg-a/src/core.ts" in r_big["output"]
    assert "L42:" in r_big["output"]
    assert "omitted" in r_big["output"]
    assert r_big["recovery_status"] == "full"
    rec_h = r_big["recovery_handle"]
    assert rec_h and rec_h.startswith("trun_")

    # Verify full recovery via TerminalRecoveryStore under ws root.
    rec = TerminalRecoveryStore(default_workspace_cache_dir(ws)).recover(
        rec_h,
        workspace_id=workspace_id_for(ws),
        session_id="ses_p2_test_001",
        search="gen_13.ts",
    )
    assert rec["ok"] is True
    assert "gen_13.ts" in rec["markdown"]

    # 3. Oversized glob listing groups cleanly by directory.
    glob_lines = [f"{ws}/pkg-b/src/file_{i}.ts" for i in range(95)]
    glob_txt = "\n".join(glob_lines)
    r_glob = process_adapter_tool_result(
        client="opencode",
        tool_name="glob",
        pattern="**/*.ts",
        output_text=glob_txt,
        workspace_dir=str(ws),
        session_id="ses_p2_test_001",
    )
    assert r_glob["modified"] is True
    assert "pkg-b/src/:" in r_glob["output"]
    assert "omitted" in r_glob["output"]


def test_p2_shell_search_flood_compaction_and_zero_false_compression_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, cache_root = _make_ws(tmp_path)
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))

    # 1. Safe piped shell `rg ... | head -100` flood (>3 KiB) compacts >= 70%.
    rg_lines = [
        f"pkg-a/src/mod_{i}.ts:{10 + j}: export function handleItem_{i}_{j}(v: bigint) {{}}"
        for i in range(22)
        for j in range(6)
    ]
    rg_out = "\n".join(rg_lines)
    assert len(rg_out.encode("utf-8")) > 8_000
    r_rg = process_adapter_tool_result(
        client="opencode",
        tool_name="shell",
        command='rg -n "handleItem|bigint" pkg-a/src | head -100',
        output_text=rg_out,
        exit_code=0,
        workspace_dir=str(ws),
        cwd=str(ws / "pkg-a"),
        session_id="ses_p2_rg_001",
    )
    assert r_rg["modified"] is True
    assert r_rg["reduction_pct"] >= 70.0
    assert r_rg["recovery_handle"] and r_rg["recovery_status"] == "full"

    # 2. Unsafe search flags MUST be preserved verbatim.
    for unsafe_cmd in (
        'rg -l "handleItem" pkg-a/src',
        'rg -c "handleItem" pkg-a/src',
        'rg --json "handleItem" pkg-a/src',
        'rg -v "handleItem" pkg-a/src',
        'rg -A 3 "handleItem" pkg-a/src',
        'grep -rl "handleItem" pkg-a/src',
    ):
        dec = classify_tool_eligibility(
            tool_name="shell",
            command=unsafe_cmd,
            output_bytes=rg_out.encode("utf-8"),
        )
        assert dec.eligible is False, f"Unsafe search command must not be compacted: {unsafe_cmd}"

    # 3. 18 source-inspection & exact-stream commands MUST stay 0/18 false compression.
    src_dump = "\n".join(f"{i}: export const line_{i} = {i};" for i in range(1, 200))
    source_cmds = [
        "cat pkg-a/src/core.ts",
        "head -n 120 pkg-a/src/core.ts",
        "tail -n 120 pkg-a/src/core.ts",
        "sed -n '1,180p' pkg-a/src/core.ts",
        "awk 'NR>=1 && NR<=180' pkg-a/src/core.ts",
        "nl -ba pkg-a/src/core.ts",
        "bat --plain pkg-a/src/core.ts",
        "git diff pkg-a/src/core.ts",
        "git show HEAD:pkg-a/src/core.ts",
        "git status --short",
        "git log -n 20 --stat",
        "jq '.' package.json",
        "ls -la pkg-a/src",
        "for f in pkg-a/src/*.ts; do cat \"$f\"; done",
        "python3 -c \"print(open('pkg-a/src/core.ts').read())\"",
        "node -e \"console.log(require('fs').readFileSync('pkg-a/src/core.ts','utf8'))\"",
        "tsx -e \"console.log('ok')\"",
        "rg -n \"small\" pkg-a/src",
    ]
    false_comp = 0
    for cmd in source_cmds:
        payload = src_dump[:1500] if cmd.startswith("rg ") else src_dump
        res = process_adapter_tool_result(
            client="opencode",
            tool_name="shell",
            command=cmd,
            output_text=payload,
            exit_code=0,
            workspace_dir=str(ws),
            session_id="ses_p2_rg_001",
        )
        if res["modified"]:
            false_comp += 1
    assert false_comp == 0


def test_p2_runtime_crash_sourcemap_sanitizer_and_base64_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, cache_root = _make_ws(tmp_path)
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))

    # 1. Simulated tsx crash with 3.5 KiB inline base64 sourcemap + 10 node_modules frames.
    sm_line = "//# sourceMappingURL=data:application/json;base64," + ("QUJDREVGRw==" * 320)
    caret = (" " * 1400) + "^"
    reg_js = f"{ws}/node_modules/.pnpm/tsx@4.19.4/node_modules/tsx/dist/register-abc.cjs"
    frames = [f"    at fn{i} ({reg_js}:{i}:10)" for i in range(10)]
    crash_txt = "\n".join(
        [
            f"{ws}/node_modules/.pnpm/tsx@4.19.4/node_modules/tsx/dist/register-abc.cjs:2",
            sm_line,
            caret,
            "",
            "Error: Cannot find module '~/entity.ts'",
            "Require stack:",
            f"- {ws}/pkg-a/src/core.ts",
            "- [eval]",
            *frames,
            "Exit code: 1",
        ]
    )
    assert len(crash_txt.encode("utf-8")) > 5_000
    assert has_runtime_crash_noise(crash_txt, exit_code=1) is True

    res = process_adapter_tool_result(
        client="opencode",
        tool_name="shell",
        command="./node_modules/.bin/tsx -e 'import \"./pkg-a/src/core.ts\"'",
        output_text=crash_txt,
        exit_code=1,
        workspace_dir=str(ws),
        session_id="ses_p2_crash_001",
    )
    assert res["modified"] is True
    assert res["output_bytes"] <= 1_000
    assert "Error: Cannot find module '~/entity.ts'" in res["output"]
    assert "pkg-a/src/core.ts" in res["output"]
    assert "internal frames omitted" in res["output"]
    assert "sourceMappingURL=data:application/json;base64,QUJD" not in res["output"]

    # 2. Plain base64 command output MUST NOT be altered.
    b64_data = ("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=\n" * 120)
    assert has_runtime_crash_noise(b64_data, exit_code=0) is False
    r_b64 = process_adapter_tool_result(
        client="opencode",
        tool_name="shell",
        command="base64 payload.bin",
        output_text=b64_data,
        exit_code=0,
        workspace_dir=str(ws),
        session_id="ses_p2_crash_001",
    )
    assert r_b64["modified"] is False


def test_p2_recovery_failure_fallback_and_command_identity_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, cache_root = _make_ws(tmp_path)
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))

    # Command identity must isolate cwd and distinct filter arguments.
    k1 = normalize_command_key(["vitest", "run", "tests/a.test.ts"], cwd="/repo/pkg-a")
    k2 = normalize_command_key(["vitest", "run", "tests/b.test.ts"], cwd="/repo/pkg-a")
    k3 = normalize_command_key(["vitest", "run", "tests/a.test.ts"], cwd="/repo/pkg-b")
    assert len({k1, k2, k3}) == 3

    # P.2.8: If TerminalRecoveryStore.save fails on search compaction, preserve original output!
    big_rg = "\n".join(f"pkg-a/src/f{i}.ts:10: export const x_{i} = {i};" for i in range(120))
    with patch.object(TerminalRecoveryStore, "save", side_effect=OSError("disk full")):
        r_fail = process_adapter_tool_result(
            client="opencode",
            tool_name="grep",
            pattern="export const",
            output_text=big_rg,
            workspace_dir=str(ws),
            session_id="ses_p2_rec_001",
        )
    assert r_fail["modified"] is False
    assert r_fail["reason"] == "recovery_storage_failed_preserved"
    assert r_fail["byte_identical"] is True


def test_p2_cross_process_native_read_dedup_and_cache_aware_masking_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, cache_root = _make_ws(tmp_path)
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cache_root))
    sid = "ses_p2_dedup_001"
    core_lines = (ws / "pkg-a" / "src" / "core.ts").read_text(encoding="utf-8").splitlines()

    # 1. MCP delivers lines 10-35 (complete).
    mcp_md = (
        "## #1 pkg-a/src/core.ts:10-35 [PRIMARY, COMPLETE, EDIT-READY]\n"
        "```ts\n"
        + "\n".join(f"{i}| {core_lines[i - 1]}" for i in range(10, 36))
        + "\n```\n"
    )
    r_obs = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "mcp_observe",
                "output": mcp_md,
                "call_id": "call_mcp_1",
                "indirect": True,
                "tool_name": "ontograph_locate_bug",
                "workspace": str(ws),
                "session_id": sid,
            }
        ),
    )
    assert r_obs["ok"] is True and "pkg-a/src/core.ts" in r_obs["paths"]

    # Confirm visibility of call_mcp_1 in model context.
    handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "context_sync",
                "workspace": str(ws),
                "session_id": sid,
                "retained_call_ids": ["call_mcp_1"],
                "experimental_masking": False,
            }
        ),
    )

    # 2. Subsequent native read of overlapping range 10-35 IS deduped cleanly.
    r_dup = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "native_read",
                "path": "pkg-a/src/core.ts",
                "line_start": 10,
                "line_end": 35,
                "content": "\n".join(core_lines[9:35]),
                "explicit_full": False,
                "call_id": "call_read_dup",
                "workspace": str(ws),
                "session_id": sid,
            }
        ),
    )
    assert r_dup["modified"] is True
    assert "Already in context: pkg-a/src/core.ts L10-L35" in r_dup["output"]

    # 3. Non-overlapping read of lines 50-80 is NOT suppressed.
    r_new = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "native_read",
                "path": "pkg-a/src/core.ts",
                "line_start": 50,
                "line_end": 80,
                "content": "\n".join(core_lines[49:80]),
                "explicit_full": False,
                "call_id": "call_read_new",
                "workspace": str(ws),
                "session_id": sid,
            }
        ),
    )
    assert r_new["modified"] is False

    # 4. Cache-aware checkpoint masking respects recoverability, edited_paths, and batch threshold,
    #    and immediately invalidates visibility of masked reads in the ledger.
    unrec_shell = {"id": "o0", "name": "shell", "text": "plain shell output\n" * 80}
    rec_shell = {
        "id": "o1",
        "name": "shell",
        "text": ("test pass line\n" * 200) + "Recovery: `ontograph recover trun_abc123456789`",
    }
    edited_read = {
        "id": "o2",
        "name": "read",
        "text": "Read file pkg-a/src/core.ts, lines 1-50\n" + ("code\n" * 200),
    }
    stale_read = {
        "id": "call_read_new",
        "name": "read",
        "text": "Read file pkg-a/src/core.ts, lines 50-80\n" + ("\n".join(core_lines[49:80]) * 3),
    }
    recent = [{"id": f"r{i}", "name": "shell", "text": "ok"} for i in range(4)]

    # Below high-water batch threshold -> deferred (protects KV cache).
    m_def = plan_observation_masking(
        [unrec_shell, rec_shell, edited_read, stale_read, *recent],
        enabled=True,
        min_observations=6,
        keep_recent=4,
        checkpoint_stride=4,
        min_obs_bytes=1_000,
        min_batch_bytes=50_000,
        require_recovery_for_shell=True,
        edited_paths=["pkg-b/src/helper.ts"],
        include_stale_reads=True,
    )
    assert m_def["masked_count"] == 0 and m_def.get("deferred_below_batch_threshold") is True

    # Above threshold: unrec_shell preserved; rec_shell & stale_read masked!
    m_hit = plan_observation_masking(
        [unrec_shell, rec_shell, edited_read, stale_read, *recent],
        enabled=True,
        min_observations=6,
        keep_recent=4,
        checkpoint_stride=4,
        min_obs_bytes=1_000,
        min_batch_bytes=3_000,
        require_recovery_for_shell=True,
        edited_paths=["pkg-b/src/helper.ts"],
        include_stale_reads=True,
    )
    assert "o0" not in m_hit["replacements"]  # unrecoverable shell NEVER masked!
    assert "o1" in m_hit["replacements"]
    assert "call_read_new" in m_hit["replacements"]

    # Syncing with masking enabled marks masked call_read_new visibility_dropped in ledger!
    r_sync = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "context_sync",
                "workspace": str(ws),
                "session_id": sid,
                "retained_call_ids": ["call_mcp_1", "call_read_new", "r0", "r1", "r2", "r3"],
                "experimental_masking": True,
                "cache_aware_masking": True,
                "min_batch_bytes": 2_000,
                "edited_paths": ["pkg-b/src/helper.ts"],
                "observations": [unrec_shell, rec_shell, stale_read, stale_read, *recent],
            }
        ),
    )
    assert r_sync["modified"] is True
    assert "call_read_new" in r_sync["masking"]["masked_ids"]

    # Re-reading lines 50-80 AFTER call_read_new was masked MUST return full source (not deduped!).
    r_after_mask = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "native_read",
                "path": "pkg-a/src/core.ts",
                "line_start": 50,
                "line_end": 80,
                "content": "\n".join(core_lines[49:80]),
                "explicit_full": False,
                "call_id": "call_read_after_mask",
                "workspace": str(ws),
                "session_id": sid,
            }
        ),
    )
    assert r_after_mask["modified"] is False


def test_p2_prefix_slimming_codemode_option_and_valid_plugin_js(tmp_path: Path) -> None:
    assert len(SERVER_INSTRUCTIONS.encode("utf-8")) <= 160
    oc_rules = generate_ide_rules("opencode").content
    assert len(oc_rules.encode("utf-8")) <= 450
    oc_direct_rules = generate_ide_rules("opencode", direct_tools=True).content
    assert len(oc_direct_rules.encode("utf-8")) <= 420
    assert "tools.ontograph.locate_bug" not in oc_direct_rules

    cfg_direct = json.loads(
        generate_client_config("opencode", tmp_path, codemode=False).content
    )
    assert cfg_direct["mcp"]["servers"]["ontograph"]["codemode"] is False

    cfg_default = json.loads(generate_client_config("opencode", tmp_path).content)
    assert "codemode" not in cfg_default["mcp"]["servers"]["ontograph"]

    js_src = render_opencode_plugin_js(command="/usr/bin/ontograph")
    assert "pendingMcps" in js_src
    assert 'SEARCH_TOOLS = new Set(["grep", "glob"])' in js_src
    assert "workspace: wsDir, cwd: wd" in js_src
    assert "st.maskedMap" in js_src

    # Verify generated ES module passes real Node syntax check (`node --check`).
    js_path = tmp_path / "ontograph.mjs"
    js_path.write_text(js_src, encoding="utf-8")
    p = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
    assert p.returncode == 0, f"Generated plugin JS syntax error: {p.stderr}"
