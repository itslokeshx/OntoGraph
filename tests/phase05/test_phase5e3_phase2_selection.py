from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.selection import (
    _has_behavioral_logic,
    _is_trivial_declaration,
    query_identifiers,
    select_spans,
)
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_get_task_context
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import TaskContextArgs
from ontograph.retrieval.lexical import tokenize_query_terms


def _doc(res: Any) -> dict[str, Any]:
    if isinstance(res.structured_content, dict):
        return dict(res.structured_content)
    return dict(json.loads(str(getattr(res.content[0], "text", "{}"))))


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


def test_declaration_triviality_and_behavior_controls(tmp_path: Path) -> None:
    assert not _is_trivial_declaration(["def add(x): return x + 1"], 1, 1, hash_comments=True)
    assert not _is_trivial_declaration(["const add = (x) => x + 1;"], 1, 1, hash_comments=False)
    assert not _is_trivial_declaration(
        ["function mul(a, b) { return a * b; }"], 1, 1, hash_comments=False
    )
    assert not _is_trivial_declaration(
        ["def add_multi(x):", "    return x + 1"], 1, 2, hash_comments=True
    )
    assert not _is_trivial_declaration(
        ["const addMulti = (x) => {", "  return x + 1;", "};"], 1, 3, hash_comments=False
    )
    assert _is_trivial_declaration(
        ["class CustomErr(Exception):", "    pass"], 1, 2, hash_comments=True
    )
    assert _is_trivial_declaration(
        ["class DocErr(Exception):", '    """Docstring only."""'], 1, 2, hash_comments=True
    )
    assert not _is_trivial_declaration(
        ["def set_flag(self):", "    self.flag = True"], 1, 2, hash_comments=True
    )
    assert _has_behavioral_logic(
        ["def set_flag(self):", "    self.flag = True"], 1, 2, hash_comments=True
    )
    assert not _is_trivial_declaration(
        ["@property", "def value(self):", "    return self._value"], 1, 3, hash_comments=True
    )
    assert not _is_trivial_declaration(
        ["def guard(x):", "    if x < 0: raise ValueError(x)"], 1, 2, hash_comments=True
    )
    assert _has_behavioral_logic(
        ["def guard(x):", "    if x < 0: raise ValueError(x)"], 1, 2, hash_comments=True
    )
    assert _is_trivial_declaration(
        ["@overload", "def parse(x: int) -> int: ..."], 1, 2, hash_comments=True
    )
    assert _is_trivial_declaration(
        ["def parse(x: int) -> int: ..."], 1, 1, hash_comments=True
    )
    assert not _is_trivial_declaration(
        ['def endpoint(): return "https://example.com/#frag"'], 1, 1, hash_comments=True
    )

    repo, cache = _make_repo(
        tmp_path,
        "decl_e2e",
        {
            "math_ops.py": (
                "from typing import overload\n\n"
                "def add_one(x: int) -> int: return x + 1\n\n"
                "class CustomErr(Exception):\n    pass\n\n"
                "@overload\n"
                "def parse_num(raw: str) -> int: ...\n\n"
                "def parse_num(raw):\n"
                "    if not raw:\n"
                "        raise CustomErr('empty')\n"
                "    return int(raw)\n\n"
                "def outer_pipeline(v):\n"
                "    def inner_leaf(val):\n"
                "        if val < 0:\n"
                "            raise ValueError('leaf_negative_boom')\n"
                "        return val * 2\n"
                "    return inner_leaf(v)\n"
            ),
            "math_ops.js": (
                "const addOneJs = (x) => x + 1;\n"
                "function helperOne(x) { return x; }\n"
            ),
        },
    )
    with pin_snapshot(repo, cache_dir=cache) as snap:
        s1 = select_spans(snap, ["math_ops.py"], {"add_one", "add", "one"}, {})
        assert s1 and s1[0].name == "add_one" and not s1[0].trivial_stub

        s_js = select_spans(snap, ["math_ops.js"], {"addonejs", "add", "one"}, {})
        assert s_js and s_js[0].name == "addOneJs" and not s_js[0].trivial_stub

        s_ov = select_spans(snap, ["math_ops.py"], {"parse_num", "parse", "empty"}, {})
        assert s_ov and s_ov[0].start >= 11 and not s_ov[0].trivial_stub

        s_nested = select_spans(
            snap, ["math_ops.py"], {"leaf_negative_boom", "leaf", "negative"}, {}
        )
        assert s_nested and s_nested[0].name.endswith("inner_leaf")

        s_def = select_spans(
            snap,
            ["math_ops.py"],
            {"customerr"},
            {},
            identifiers={"CustomErr"},
            prefer_definitions=True,
        )
        assert s_def and s_def[0].name == "CustomErr"


def test_local_idf_prefers_rare_behavior_and_records_diagnostics(tmp_path: Path) -> None:
    lines = ["class StreamWriter:"]
    for i in range(10):
        lines.extend(
            [
                f"    def send_route_{i}(self, payload, response):",
                "        if not payload:",
                "            raise ValueError('send response error status 500')",
                "        return response",
                "",
            ]
        )
    lines.extend(
        [
            "    def send_body(self, chunk, response):",
            "        if chunk is None:",
            "            return response",
            *[f"        _pad_{j} = {j}" for j in range(62)],
            "        if hasattr(chunk, 'byteOffset') and hasattr(chunk, 'buffer'):",
            "            view_slice = memoryview(chunk)",
            "            if len(view_slice) == 0:",
            "                raise ValueError('truncated array view')",
            "            return view_slice",
            "        return response",
        ]
    )
    repo, cache = _make_repo(tmp_path, "idf_ws", {"writer.py": "\n".join(lines) + "\n"})
    with pin_snapshot(repo, cache_dir=cache) as snap:
        q = "Sending binary array view via response fails or truncates and throws 500 error"
        terms = {t.lower() for t in tokenize_query_terms(q)}
        diag: dict[str, Any] = {}
        sels = select_spans(
            snap,
            ["writer.py"],
            terms,
            {},
            identifiers=query_identifiers(q),
            diagnostics_out=diag,
        )
        assert sels
        assert sels[0].name == "StreamWriter.send_body"
        assert sels[0].breakdown is not None
        assert sels[0].breakdown.body_idf_score > 0.0
        assert "writer.py" in diag
        assert "top_rejected" in diag["writer.py"]


def test_long_method_selects_complete_branch_without_fake_continuity(tmp_path: Path) -> None:
    lines = ["def dispatch_packet(pkt, cfg):"]
    for i in range(1, 55):
        lines.append(f"    step_{i} = cfg.get('k_{i}', {i})")
    lines.extend(
        [
            "    if pkt.get('kind') == 'binary_view':",
            "        offset = pkt['byte_offset']",
            "        length = pkt['byte_length']",
            "        if offset < 0 or length < 0:",
            "            raise ValueError('invalid_binary_view_bounds')",
            "        raw_buf = pkt['buffer']",
            "        return raw_buf[offset : offset + length]",
        ]
    )
    for i in range(55, 110):
        lines.append(f"    tail_{i} = cfg.get('t_{i}', {i})")
    lines.append("    return None")
    src_text = "\n".join(lines) + "\n"
    src_lines = src_text.splitlines()
    repo, cache = _make_repo(tmp_path, "branch_ws", {"net/dispatch.py": src_text})
    with pin_snapshot(repo, cache_dir=cache) as snap:
        sels = select_spans(
            snap,
            ["net/dispatch.py"],
            {"invalid_binary_view_bounds", "binary", "view", "offset"},
            {},
        )
        assert sels
        ls, le, text, _red, comp, _whole = sels[0].render(420)
        assert not comp
        assert text == "\n".join(src_lines[ls - 1 : le])
        assert "if pkt.get('kind') == 'binary_view':" in text
        assert "raise ValueError('invalid_binary_view_bounds')" in text
        assert "return raw_buf[offset : offset + length]" in text


def test_task_context_uses_behavioral_selector_for_code_docs_and_tests(tmp_path: Path) -> None:
    webhook_py = (
        "\n".join(f"IMPORT_CONST_{i} = {i}" for i in range(1, 34))
        + "\n\ndef handle_webhook_delivery(event, secret):\n"
        + "    if not verify_signature(event, secret):\n"
        + "        raise PermissionError('invalid_webhook_signature')\n"
        + "    return {'accepted': event['id']}\n"
    )
    guide_md = (
        "# Setup Guide\n\n"
        + "\n".join(f"Install step {i} details." for i in range(1, 28))
        + "\n\n## Webhook Signature Verification\n\n"
        + "Compute HMAC-SHA256 over the raw webhook payload using the signing secret.\n"
    )
    test_py = (
        "def test_unrelated_boot():\n"
        + "\n".join(f"    x_{i} = {i}" for i in range(1, 26))
        + "\n    assert True\n\n"
        + "def test_webhook_signature_rejects_tampered():\n"
        + "    assert 'webhook_signature' != ''\n"
    )
    repo, cache = _make_repo(
        tmp_path,
        "task_sel_ws",
        {
            "api/webhook.py": webhook_py,
            "docs/guide.md": guide_md,
            "tests/test_webhook.py": test_py,
        },
    )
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
        outline = _doc(
            handle_get_task_context(
                st,
                TaskContextArgs(
                    query="add webhook signature verification",
                    include_excerpts=False,
                ),
            )
        )
        assert all("ex" not in it for it in outline.get("items", ()))
        assert "torch" not in sys.modules
        assert "lightgbm" not in sys.modules

        with_ex = _doc(
            handle_get_task_context(
                st,
                TaskContextArgs(
                    query="add webhook signature verification",
                    paths=["api/webhook.py", "docs/guide.md", "tests/test_webhook.py"],
                    include_excerpts=True,
                    budget="deep",
                ),
            )
        )
        paths = with_ex["paths"]
        by_path = {paths[it["p"]]: it for it in with_ex["items"]}
        assert "api/webhook.py" in by_path
        wh = by_path["api/webhook.py"]
        assert "def handle_webhook_delivery" in wh.get("ex", "")
        assert int(wh.get("ls", 1)) >= 34

        if "docs/guide.md" in by_path and by_path["docs/guide.md"].get("ex"):
            assert "Webhook Signature Verification" in by_path["docs/guide.md"]["ex"]

        if "tests/test_webhook.py" in by_path and by_path["tests/test_webhook.py"].get("ex"):
            t_ex = by_path["tests/test_webhook.py"]["ex"]
            assert "test_webhook_signature_rejects_tampered" in t_ex
    finally:
        st.close()
