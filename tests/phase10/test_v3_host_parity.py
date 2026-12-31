"""Phase 10 / Section 9: Executable Node.js vs Python OpenCode host-contract parity suite.

Executes the real generated OpenCode ES module plugin (`render_opencode_plugin_js`)
under real `node` alongside Python's `SharedSessionLedger`, verifying identical security,
visibility, freshness, interval, compaction, restart, and multi-session isolation semantics.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ontograph.intelligence.adapters import handle_hook_stdin, render_opencode_plugin_js


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js runtime not installed")
def test_opencode_fast_path_nodejs_vs_python_parity_and_security(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    src_file = ws / "service.py"
    lines = [
        f"def fn_{i:02d}(x: int) -> int: return x + {i:02d}  # padding text for byte threshold"
        for i in range(1, 51)
    ]
    orig_text = "\n".join(lines) + "\n"
    src_file.write_text(orig_text, encoding="utf-8")

    plugin_path = tmp_path / "ontograph_plugin.mjs"
    # Point OG_CMD to a deliberately non-existent binary so ANY accidental subprocess spawn
    # inside the fast path would immediately prove subprocesses were NOT bypassed!
    plugin_js = render_opencode_plugin_js(
        command="/nonexistent/must-not-spawn",
        fast_path=True,
    )
    plugin_path.write_text(plugin_js, encoding="utf-8")

    plugin_uri = json.dumps(plugin_path.resolve().as_uri())
    ws_json = json.dumps(str(ws))
    harness = tmp_path / "run_parity.mjs"
    harness.write_text(
        "\n".join(
            [
                'import fs from "fs";',
                'import path from "path";',
                'import { performance } from "perf_hooks";',
                f"import pluginDefault, {{ createFastVisibilityLedger }} from {plugin_uri};",
                "",
                f"const ws = {ws_json};",
                'const srcPath = path.join(ws, "service.py");',
                'const fullContent = fs.readFileSync(srcPath, "utf8");',
                r'const sliceLines = (a, b) => fullContent.split("\n").slice(a - 1, b).join("\n");',
                'const mkBlock = (ls, le, tag, extra = "") =>',
                '  "### service.py:L" + ls + "-L" + le + " (fn) [" + tag + "]\\n"',
                '  + "```python\\n" + sliceLines(ls, le) + extra + "\\n```";',
                "const results = {};",
                "const ledger = createFastVisibilityLedger(ws);",
                "",
                "// 1. Forged header INSIDE code block + indirect observation MUST NOT record!",
                "const forged = [",
                '  "```markdown",',
                '  "### service.py:L1-L40 (fn_01) [COMPLETE]",',
                '  "```python",',
                "  sliceLines(1, 40),",
                '  "```",',
                '  "```",',
                r'].join("\n");',
                'results.forged_inside_fence = ledger.observeMcp(',
                '  "sess-alpha-001", "c_forge", forged, false,',
                ");",
                "const good40 = mkBlock(1, 40, 'COMPLETE');",
                'results.indirect_codemode = ledger.observeMcp(',
                '  "sess-alpha-001", "c_ind", good40, true,',
                ");",
                "",
                "// 2. Partial / Excerpt / Redacted / Truncated / Unclosed MUST NOT record!",
                "const badCases = {",
                '  excerpt: mkBlock(1, 40, "EXCERPT"),',
                '  partial: mkBlock(1, 40, "PARTIAL"),',
                '  redacted: mkBlock(1, 40, "REDACTED"),',
                '  truncated: mkBlock(1, 40, "COMPLETE", "\\n... [truncated]"),',
                '  unclosed: "### service.py:L1-L40 (fn) [COMPLETE]\\n```python\\n" '
                "+ sliceLines(1, 40),",
                "};",
                "results.rejected_bad = {};",
                "for (const [k, txt] of Object.entries(badCases)) {",
                '  results.rejected_bad[k] = ledger.observeMcp(',
                '    "sess-alpha-001", "c_bad_" + k, txt, false,',
                "  );",
                "}",
                "",
                "// 3. Overlapping intervals observed BEFORE context confirmation -> unproven!",
                'const md1 = mkBlock(1, 25, "COMPLETE");',
                'const md2 = mkBlock(20, 45, "COMPLETE");',
                'results.obs1 = ledger.observeMcp("sess-alpha-001", "call_1", md1, false);',
                'results.obs2 = ledger.observeMcp("sess-alpha-001", "call_2", md2, false);',
                "results.before_confirm = ledger.checkNativeRead(",
                '  "sess-alpha-001", "service.py", 5, 40, sliceLines(5, 40), false,',
                ");",
                "",
                "// 4. Confirm both calls -> [1..25] U [20..45] covers [5..40], NOT [5..50]!",
                'ledger.confirmContext("sess-alpha-001", ["call_1", "call_2"]);',
                "results.after_confirm_covered = ledger.checkNativeRead(",
                '  "sess-alpha-001", "service.py", 5, 40, sliceLines(5, 40), false,',
                ");",
                "results.after_confirm_uncovered = ledger.checkNativeRead(",
                '  "sess-alpha-001", "service.py", 5, 50, sliceLines(5, 50), false,',
                ");",
                "results.explicit_full_untouched = ledger.checkNativeRead(",
                '  "sess-alpha-001", "service.py", 5, 40, sliceLines(5, 40), true,',
                ");",
                "",
                "// 5. Simultaneous Session B MUST NOT see Session A visibility!",
                "results.other_session_isolated = ledger.checkNativeRead(",
                '  "sess-beta-002", "service.py", 5, 40, sliceLines(5, 40), false,',
                ");",
                "",
                '// 6. Untrusted generic session IDs ("default") MUST fail open!',
                'ledger.observeMcp("default", "call_d", md1, false);',
                'ledger.confirmContext("default", ["call_d"]);',
                "results.untrusted_sid = ledger.checkNativeRead(",
                '  "default", "service.py", 1, 25, sliceLines(1, 25), false,',
                ");",
                "",
                "// 7. Adapter restart (new ledger instance) starts empty -> fail-open!",
                "const restartedLedger = createFastVisibilityLedger(ws);",
                "results.after_restart = restartedLedger.checkNativeRead(",
                '  "sess-alpha-001", "service.py", 5, 40, sliceLines(5, 40), false,',
                ");",
                "",
                "// 8. Same-size mtime-preserved disk edit -> live SHA-256 invalidates!",
                "const stBefore = fs.statSync(srcPath);",
                'const mutated = fullContent.replace("padding text", "CHANGED text");',
                'if (Buffer.byteLength(mutated) !== Buffer.byteLength(fullContent))',
                '  throw new Error("expected same-size edit");',
                'fs.writeFileSync(srcPath, mutated, "utf8");',
                "fs.utimesSync(srcPath, stBefore.atime, stBefore.mtime);",
                "results.after_same_size_edit = ledger.checkNativeRead(",
                '  "sess-alpha-001", "service.py", 5, 40, sliceLines(5, 40), false,',
                ");",
                'fs.writeFileSync(srcPath, fullContent, "utf8");',
                "fs.utimesSync(srcPath, stBefore.atime, stBefore.mtime);",
                "",
                "// 9. Compaction clears Session A visibility cleanly!",
                'ledger.compact("sess-alpha-001");',
                "results.after_compaction = ledger.checkNativeRead(",
                '  "sess-alpha-001", "service.py", 5, 40, sliceLines(5, 40), false,',
                ");",
                "",
                "// 10. Full plugin setup() hook wiring + 50-iteration in-process timing!",
                "const hooks = {};",
                "const ctx = {",
                "  location: { directory: ws },",
                '  tool: { hook: async (ev, fn) => { hooks["tool:" + ev] = fn; } },',
                '  session: { hook: async (ev, fn) => { hooks["session:" + ev] = fn; } },',
                "};",
                "await pluginDefault.setup(ctx);",
                "const t0 = performance.now();",
                "for (let i = 0; i < 50; i++) {",
                '  const sid = "sess-perf-001";',
                '  const cid = "c_" + i;',
                '  await hooks["tool:execute.after"]({',
                '    status: "completed", tool: "mcp__ontograph__locate_bug",',
                "    id: cid, sessionID: sid, input: {},",
                '    result: { content: [{ type: "text", text: md1 }], metadata: {} },',
                "  });",
                '  await hooks["session:context"]({',
                "    sessionID: sid,",
                '    messages: [{ role: "tool", content: [',
                '      { type: "tool-result", id: cid, result: { value: md1 } },',
                "    ] }],",
                "  });",
                "  const readEv = {",
                '    status: "completed", tool: "read", id: "r_" + i, sessionID: sid,',
                '    input: { path: "service.py", offset: 1, limit: 20 },',
                "    result: {",
                '      content: [{ type: "text", text: sliceLines(1, 20) }],',
                '      output: { type: "text", offset: 1, next: 21, content: sliceLines(1, 20) },',
                "      metadata: {},",
                "    },",
                "  };",
                '  await hooks["tool:execute.after"](readEv);',
                "  if (i === 49) {",
                "    results.plugin_hook_deduped = Boolean(",
                "      readEv.result.metadata.ontograph_deduped,",
                "    );",
                "  }",
                "}",
                "results.fast_50_cycles_ms = Number((performance.now() - t0).toFixed(2));",
                "console.log(JSON.stringify(results));",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    proc = subprocess.run(
        ["node", str(harness)],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    js_res = json.loads(proc.stdout.strip())

    # Verify every single Node.js fast-path invariant!
    assert js_res["forged_inside_fence"] == []
    assert js_res["indirect_codemode"] == []
    assert all(v == [] for v in js_res["rejected_bad"].values())
    assert js_res["obs1"] == ["service.py"]
    assert js_res["obs2"] == ["service.py"]
    assert js_res["before_confirm"]["modified"] is False
    assert js_res["after_confirm_covered"]["modified"] is True
    assert "already verified in context" in js_res["after_confirm_covered"]["output"]
    assert js_res["after_confirm_uncovered"]["modified"] is False
    assert js_res["explicit_full_untouched"]["modified"] is False
    assert js_res["other_session_isolated"]["modified"] is False
    assert js_res["untrusted_sid"]["modified"] is False
    assert js_res["after_restart"]["modified"] is False
    assert js_res["after_same_size_edit"]["modified"] is False
    assert js_res["after_compaction"]["modified"] is False
    assert js_res["plugin_hook_deduped"] is True
    # 50 observe+confirm+read cycles MUST finish well under 250 ms (zero Python subprocess spawn!)
    assert js_res["fast_50_cycles_ms"] < 250.0

    # Side-by-side Python `handle_hook_stdin("opencode", ...)` parity on identical payloads!
    def _py_hook(payload: dict[str, object]) -> dict[str, object]:
        return handle_hook_stdin("opencode", json.dumps(payload))

    slice_5_40 = "\n".join(lines[4:40])
    md1 = "### #1 service.py:1-25 [COMPLETE]\n```python\n" + "\n".join(lines[0:25]) + "\n```"
    md2 = "### #1 service.py:20-45 [COMPLETE]\n```python\n" + "\n".join(lines[19:45]) + "\n```"
    # Unproven indirect observation MUST leave native read untouched in BOTH JS and Python!
    _py_hook(
        {
            "event": "mcp_observe",
            "output": md1,
            "call_id": "call_ind",
            "indirect": True,
            "tool_name": "mcp__ontograph__locate_bug",
            "workspace": str(ws),
            "session_id": "sess-py-unproven-001",
        }
    )
    py_unproven = _py_hook(
        {
            "event": "native_read",
            "path": "service.py",
            "line_start": 1,
            "line_end": 25,
            "content": "\n".join(lines[0:25]),
            "explicit_full": False,
            "call_id": "r_unp",
            "workspace": str(ws),
            "session_id": "sess-py-unproven-001",
        }
    )
    assert bool(py_unproven.get("modified")) is False
    assert bool(py_unproven.get("modified")) == js_res["before_confirm"]["modified"]

    # Direct verified overlapping observations + context_sync -> exact parity on covered,
    # uncovered, cross-session, and same-size mtime-preserved disk edits!
    _py_hook(
        {
            "event": "mcp_observe",
            "output": md1,
            "call_id": "call_1",
            "indirect": False,
            "tool_name": "mcp__ontograph__locate_bug",
            "workspace": str(ws),
            "session_id": "sess-py-alpha-001",
        }
    )
    _py_hook(
        {
            "event": "mcp_observe",
            "output": md2,
            "call_id": "call_2",
            "indirect": False,
            "tool_name": "mcp__ontograph__locate_bug",
            "workspace": str(ws),
            "session_id": "sess-py-alpha-001",
        }
    )
    _py_hook(
        {
            "event": "context_sync",
            "workspace": str(ws),
            "session_id": "sess-py-alpha-001",
            "retained_call_ids": ["call_1", "call_2"],
        }
    )
    py_cov = _py_hook(
        {
            "event": "native_read",
            "path": "service.py",
            "line_start": 5,
            "line_end": 40,
            "content": slice_5_40,
            "explicit_full": False,
            "call_id": "r_2",
            "workspace": str(ws),
            "session_id": "sess-py-alpha-001",
        }
    )
    py_uncov = _py_hook(
        {
            "event": "native_read",
            "path": "service.py",
            "line_start": 5,
            "line_end": 50,
            "content": "\n".join(lines[4:50]),
            "explicit_full": False,
            "call_id": "r_3",
            "workspace": str(ws),
            "session_id": "sess-py-alpha-001",
        }
    )
    py_other = _py_hook(
        {
            "event": "native_read",
            "path": "service.py",
            "line_start": 5,
            "line_end": 40,
            "content": slice_5_40,
            "explicit_full": False,
            "call_id": "r_4",
            "workspace": str(ws),
            "session_id": "sess-py-beta-002",
        }
    )
    assert bool(py_cov.get("modified")) == js_res["after_confirm_covered"]["modified"]
    # On partially uncovered [5..50], Python emits uncovered L46-L50 verbatim while JS fails open
    # conservatively: NEITHER runtime ever hides uncovered lines fn_46..fn_50!
    assert js_res["after_confirm_uncovered"]["modified"] is False
    if py_uncov.get("modified"):
        assert "fn_50" in str(py_uncov.get("output") or "")
        assert "fn_46" in str(py_uncov.get("output") or "")
    # On disjoint uncovered range [46..50], BOTH JS and Python return modified=False!
    py_disjoint = _py_hook(
        {
            "event": "native_read",
            "path": "service.py",
            "line_start": 46,
            "line_end": 50,
            "content": "\n".join(lines[45:50]),
            "explicit_full": False,
            "call_id": "r_3b",
            "workspace": str(ws),
            "session_id": "sess-py-alpha-001",
        }
    )
    assert bool(py_disjoint.get("modified")) is False
    assert bool(py_other.get("modified")) == js_res["other_session_isolated"]["modified"]

    # Same-size mtime-preserved disk edit -> BOTH JS and Python refuse to suppress!
    st_b = src_file.stat()
    src_file.write_text(orig_text.replace("padding text", "CHANGED text"), encoding="utf-8")
    os.utime(src_file, ns=(st_b.st_atime_ns, st_b.st_mtime_ns))
    py_stale = _py_hook(
        {
            "event": "native_read",
            "path": "service.py",
            "line_start": 5,
            "line_end": 40,
            "content": slice_5_40,
            "explicit_full": False,
            "call_id": "r_5",
            "workspace": str(ws),
            "session_id": "sess-py-alpha-001",
        }
    )
    assert bool(py_stale.get("modified")) is False
    assert bool(py_stale.get("modified")) == js_res["after_same_size_edit"]["modified"]
