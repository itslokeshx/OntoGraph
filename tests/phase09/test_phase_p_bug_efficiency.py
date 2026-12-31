"""Phase P regression & generalization tests: terminal preservation, symbol ranking,
multi-aspect coverage, small-file complete delivery, prompt overhead, and SciPy-free GNN.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.context_packing.excerpts import fold_oversized_function
from ontograph.context_packing.selection import query_identifiers, select_spans
from ontograph.extractors.universal_tags import is_universal_tags_available
from ontograph.intelligence.adapters import (
    classify_tool_eligibility,
    process_adapter_tool_result,
    render_opencode_plugin_js,
)
from ontograph.mcp.client_configs import ALL_CLIENTS, generate_ide_rules
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_locate_bug
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import LocateBugArgs
from ontograph.mcp.server import SERVER_INSTRUCTIONS
from ontograph.retrieval.lexical import extract_query_path_tokens, tokenize_query_terms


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


# ---------------------------------------------------------------------------
# P.10: Conservative Terminal Source-Preservation & Positive Noisy Detection
# ---------------------------------------------------------------------------


def test_p10_terminal_preserves_source_inspection_compounds_loops_and_diffs(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "term_ws"
    ws.mkdir()
    big_source = "\n".join(
        f"export function helper_{i}(x: string): string {{ return x.trim() + '_{i}'; }}"
        for i in range(90)
    )
    assert len(big_source.encode("utf-8")) > 4096

    preserve_cmds = [
        "cat src/module.ts",
        "head -n 120 src/module.ts",
        "tail -n 120 src/module.ts",
        "sed -n '1,120p' src/module.ts",
        "awk 'NR>=1 && NR<=120' src/module.ts",
        "cd pkg && sed -n '1,120p' src/module.ts",
        "cd pkg && LC_ALL=C grep -rn 'parseToken' src/ | head -n 80",
        "FOO=1 rg --line-number 'escapeValue' src/",
        "for f in src/*.ts; do cat \"$f\"; done",
        "while read -r line; do echo \"$line\"; done < list.txt",
        "git diff",
        "git diff HEAD~1 -- src/module.ts",
        "git show HEAD:src/module.ts",
        "git -C pkg log -p -n 2",
        "git blame src/module.ts",
        "python3 -c \"print(open('src/module.ts').read())\"",
        "node -e \"console.log(require('fs').readFileSync('src/module.ts', 'utf8'))\"",
        "nl -ba src/module.ts | sed -n '10,80p'",
        "find src -name '*.ts' | sort",
    ]
    for cmd in preserve_cmds:
        dec = classify_tool_eligibility(
            tool_name="shell", command=cmd, output_bytes=big_source.encode("utf-8")
        )
        assert dec.eligible is False, f"Expected preserve for {cmd!r}, got {dec}"
        res = process_adapter_tool_result(
            client="opencode",
            tool_name="shell",
            command=cmd,
            output_text=big_source,
            workspace_dir=str(ws),
        )
        assert res["modified"] is False, f"Unexpected modification for {cmd!r}: {res['reason']}"
        assert res["byte_identical"] is True

    # Unknown script emitting raw source code or unified diff MUST also be preserved verbatim.
    for uncertain_out in (
        big_source,
        "diff --git a/a.ts b/a.ts\n--- a/a.ts\n+++ b/a.ts\n@@ -1,5 +1,5 @@\n"
        + "\n".join(f"+const v{i} = {i};" for i in range(150)),
        "\n".join(f"src/mod_{i}.ts:{i + 1}: const target_{i} = true;" for i in range(120)),
    ):
        r_unc = process_adapter_tool_result(
            client="opencode",
            tool_name="shell",
            command="./custom_inspect.sh",
            output_text=uncertain_out,
            workspace_dir=str(ws),
        )
        assert r_unc["modified"] is False
        assert r_unc["reason"] == "uncertain_or_source_output_preserved"

    # Positive noisy test/compiler commands MUST still compress and preserve failures.
    noisy_pytest = (
        "\n".join(f"tests/test_{i}.py::test_ok PASSED padding_{i}" for i in range(160))
        + "\nFAILED tests/test_core.py::test_edge - AssertionError: expected 42, got 0\n"
        + "1 failed, 160 passed in 1.23s\n"
    )
    for runner_cmd in (
        "pytest -v",
        "cd pkg && pnpm test",
        "python3 -m pytest tests/",
        "vitest run",
        "cargo test",
        "go test ./...",
        "tsc --noEmit",
    ):
        dec_ok = classify_tool_eligibility(
            tool_name="shell", command=runner_cmd, output_bytes=noisy_pytest.encode("utf-8")
        )
        assert dec_ok.eligible is True and dec_ok.command_confidence == "positive", runner_cmd
        r_ok = process_adapter_tool_result(
            client="opencode",
            tool_name="shell",
            command=runner_cmd,
            output_text=noisy_pytest,
            exit_code=1,
            workspace_dir=str(ws),
        )
        assert r_ok["modified"] is True
        assert "test_edge" in r_ok["output"]
        assert "expected 42, got 0" in r_ok["output"]

    # Secret redaction MUST still fire even on preserved source-inspection commands.
    leaked = (
        big_source[:2500]
        + "\nOPENAI_API_KEY=sk-proj-LEAKEDSECRET9988776655443322\n"
        + big_source[2500:]
    )
    r_sec = process_adapter_tool_result(
        client="opencode",
        tool_name="shell",
        command="cd pkg && sed -n '1,120p' config.ts",
        output_text=leaked,
        workspace_dir=str(ws),
    )
    assert r_sec["modified"] is True and r_sec["redacted"] is True
    assert "LEAKEDSECRET9988776655443322" not in r_sec["output"]
    assert "export function helper_0" in r_sec["output"]


def test_p10_opencode_js_plugin_command_classifier_parity() -> None:
    if not shutil.which("node"):
        pytest.skip("node binary unavailable")
    js_src = render_opencode_plugin_js(command="/usr/bin/ontograph")
    chk = subprocess.run(
        ["node", "--input-type=module", "--check"], input=js_src, text=True, capture_output=True
    )
    assert chk.returncode == 0, chk.stderr

    # Extract splitShellSegments + shouldPreserveCmd behavior in node.
    helper_end = js_src.index("function runHook(")
    helper_start = js_src.index("const PRESERVE_CMDS")
    probe_js = (
        js_src[helper_start:helper_end]
        + "\nconst cases = "
        + json.dumps(
            [
                ("cd pkg && sed -n '1,80p' a.ts", True),
                ("for f in *.ts; do cat \"$f\"; done", True),
                ("LC_ALL=C grep -rn foo src/ | head -n 50", True),
                ("git diff HEAD~1", True),
                ("git -C sub show HEAD:a.ts", True),
                ("node -e \"console.log(1)\"", True),
                ("python3 -c \"print(open('a.py').read())\"", True),
                ("python3 -m pytest -q", False),
                ("pnpm test", False),
                ("vitest run src/foo.test.ts", False),
                ("cargo test", False),
            ]
        )
        + ";\nconsole.log(JSON.stringify(cases.map(([c, exp]) => [c, shouldPreserveCmd(c), exp])));"
    )
    out = subprocess.check_output(["node", "-e", probe_js], text=True)
    for cmd, got, exp in json.loads(out):
        assert got is exp, f"JS shouldPreserveCmd({cmd!r})={got}, expected {exp}"


# ---------------------------------------------------------------------------
# P.16: Generalized Symbol Selection, Multi-Aspect Coverage & Complete Files
# ---------------------------------------------------------------------------


def test_p16_named_enclosing_function_beats_anonymous_callback_and_inverse_ops(
    tmp_path: Path,
) -> None:
    codec_ts = "\n".join(
        [
            "function readEscapedToken(raw: string, start: number, quoted: boolean)"
            ": [string, number] {",
            "  for (let i = start; i < raw.length; i++) {",
            "    const ch = raw[i];",
            "    if (ch === '\\\\') { i++; continue; }",
            "    if (ch === '\"') { return [raw.slice(start, i).replace(/\\\\/g, ''), i + 1]; }",
            "    if (!quoted && (ch === ',' || ch === ']')) {",
            "      return [raw.slice(start, i).replace(/\\\\/g, ''), i];",
            "    }",
            "  }",
            "  return [raw.slice(start).replace(/\\\\/g, ''), raw.length];",
            "}",
            "",
            "export function decodeNestedList(raw: string, pos = 0): [any[], number] {",
            "  const items: any[] = [];",
            "  let i = pos;",
            "  let trailingComma = false;",
            "  while (i < raw.length) {",
            "    const ch = raw[i];",
            "    if (ch === ',') {",
            "      if (trailingComma || i === pos) { items.push(''); }",
            "      trailingComma = true;",
            "      i++;",
            "      continue;",
            "    }",
            "    trailingComma = false;",
            "    if (ch === '\"') {",
            "      const [val, nxt] = readEscapedToken(raw, i + 1, true);",
            "      items.push(val);",
            "      i = nxt;",
            "      continue;",
            "    }",
            "    if (ch === ']') { return [items, i + 1]; }",
            "    const [val, nxt] = readEscapedToken(raw, i, false);",
            "    items.push(val);",
            "    i = nxt;",
            "  }",
            "  return [items, i];",
            "}",
            "",
            "export function decodeList(raw: string): any[] {",
            "  const [out] = decodeNestedList(raw, 1);",
            "  return out;",
            "}",
            "",
            "export function encodeList(values: any[]): string {",
            "  return `[${",
            "    values.map((item) => {",
            "      if (Array.isArray(item)) {",
            "        return encodeList(item);",
            "      }",
            "      if (typeof item === 'string') {",
            "        return `\"${item.replace(/\\\\/g, '\\\\\\\\').replace(/\"/g, '\\\\\"')}\"`;",
            "      }",
            "      return `${item}`;",
            "    }).join(',')",
            "  }]`;",
            "}",
        ]
    )
    repo, cache = _make_repo(tmp_path, "codec_ws", {"src/codec/list_codec.ts": codec_ts + "\n"})

    # 1. Parsing/decoding query mentioning both inverse ops must not select <anon> or encodeList.
    q = "list string decoding decodeList encodeList escaped backslash trailing empty items"
    terms = {t.lower() for t in tokenize_query_terms(q)}
    cids = {
        tok.lower()
        for tok in tokenize_query_terms(q)
        if len(tok) >= 6 and ("_" in tok or any(ch.isupper() for ch in tok[1:]))
    }
    with pin_snapshot(repo, cache_dir=cache) as snap:
        by_file: dict[str, list[object]] = {}
        sels = select_spans(
            snap,
            ["src/codec/list_codec.ts"],
            terms,
            {},
            identifiers=query_identifiers(q),
            compound_identifiers=cids,
            by_file_out=by_file,
        )
        assert sels
        assert "<anon" not in sels[0].name
        assert sels[0].name in ("decodeList", "decodeNestedList", "readEscapedToken")

        # Even when explicitly asking about encoding, `encodeList` must beat its `.map` <anon>!
        q_enc = "encodeList serializing string escape backslash array"
        sels_enc = select_spans(
            snap,
            ["src/codec/list_codec.ts"],
            {t.lower() for t in tokenize_query_terms(q_enc)},
            {},
            compound_identifiers={"encodelist"},
        )
        assert sels_enc
        assert sels_enc[0].name == "encodeList"
        assert "<anon" not in sels_enc[0].name

    # 2. In Markdown balanced mode, compact 57-line primary file is delivered as [COMPLETE FILE].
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
        res = handle_locate_bug(st, LocateBugArgs(query=q, budget="balanced"), output_mode="text")
        md = str(getattr(res.content[0], "text", ""))
        assert "COMPLETE FILE" in md
        assert "decodeNestedList" in md
        assert "readEscapedToken" in md
        primary_hdrs = [ln for ln in md.splitlines() if ln.startswith("## #1 ")]
        assert primary_hdrs and "<anon" not in primary_hdrs[0]
    finally:
        st.close()


def test_p16_extract_query_path_tokens_and_multi_aspect_cluster_diversification(
    tmp_path: Path,
) -> None:
    toks = extract_query_path_tokens("MySQL SingleStore PostgreSQL GraphQL FastAPI inlineParams")
    for expected in ("mysql", "singlestore", "postgresql", "graphql", "fastapi", "inlineparams"):
        assert expected in toks

    # Build a synthetic multi-driver repo where driver A ("alpha-driver") has 10 tightly linked
    # files and driver B ("beta-driver") has 1 core file; query targets core + alpha + beta.
    files: dict[str, str] = {
        "packages/core/src/query/formatter.ts": (
            "export interface DriverHooks { quoteLiteral(v: string): string; }\n"
            "export function formatInlineValue(val: unknown, hooks: DriverHooks): string {\n"
            "  if (typeof val === 'number' || typeof val === 'boolean') return String(val);\n"
            "  if (typeof val === 'string') return hooks.quoteLiteral(val);\n"
            "  throw new Error('Unexpected inline value: ' + val);\n"
            "}\n"
        ),
        "packages/core/src/alpha-driver/driver.ts": (
            "import { formatInlineValue } from '../query/formatter';\n"
            "import { alphaHelper0 } from './helpers/h0';\n"
            "export class AlphaDriver {\n"
            "  quoteLiteral(raw: string): string {\n"
            "    return `'${raw.replace(/'/g, \"''\")}'`;\n"
            "  }\n"
            "  compileQuery(v: unknown): string {\n"
            "    return alphaHelper0(formatInlineValue(v, this));\n"
            "  }\n"
            "}\n"
        ),
        "packages/core/src/beta-driver/driver.ts": (
            "import { formatInlineValue } from '../query/formatter';\n"
            "export class BetaDriver {\n"
            "  quoteLiteral(raw: string): string {\n"
            "    return `'${raw.replace(/'/g, \"''\")}'`;\n"
            "  }\n"
            "  compileQuery(v: unknown): string {\n"
            "    return formatInlineValue(v, this);\n"
            "  }\n"
            "}\n"
        ),
    }
    for i in range(10):
        files[f"packages/core/src/alpha-driver/helpers/h{i}.ts"] = (
            f"export function alphaHelper{i}(s: string): string {{\n"
            f"  // alpha driver helper {i} for quoteLiteral bigint handling\n"
            f"  return s + '_alpha_{i}';\n"
            "}\n"
        )
    repo, cache = _make_repo(tmp_path, "multi_drv", files)
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            wire_format="markdown",
            tool_profile="compact",
            default_bug_mode="auto",
        )
    )
    try:
        q = "formatInlineValue bigint Unexpected inline value quoteLiteral Alpha Beta backslash"
        loc = st.get_bug_engine().locate(repo, query=q, cache_dir=cache, limit=10)
        top3 = [c.path for c in loc.candidates[:3]]
        assert "packages/core/src/query/formatter.ts" in top3
        assert "packages/core/src/alpha-driver/driver.ts" in top3
        assert "packages/core/src/beta-driver/driver.ts" in top3

        res = handle_locate_bug(st, LocateBugArgs(query=q, budget="balanced"), output_mode="text")
        md = str(getattr(res.content[0], "text", ""))
        assert "formatInlineValue" in md
        assert "alpha-driver/driver.ts" in md
        assert "beta-driver/driver.ts" in md
    finally:
        st.close()


def test_p16_fold_oversized_function_centers_on_query_match() -> None:
    lines = ["function giantRouter(req) {"]
    for i in range(1, 90):
        lines.append(f"  if (req.kind === 'branch_{i}') {{ return handleBranch_{i}(req); }}")
    lines.extend(
        [
            "  if (req.kind === 'special_inline_bigint') {",
            "    return mapInlineTarget(req.payload);",
            "  }",
            "  return null;",
            "}",
        ]
    )
    ls, le, folded, _red, did_f = fold_oversized_function(
        lines,
        1,
        len(lines),
        cap_bytes=600,
        query_terms={"special_inline_bigint", "mapinlinetarget"},
        hash_comments=False,
    )
    assert did_f is True
    assert ls == 1 and le == len(lines)
    assert "mapInlineTarget" in folded


def test_p16_multilanguage_symbol_selection_python_go_rust_java(tmp_path: Path) -> None:
    # Python inverse ops (always available without optional grammars).
    py_repo, py_cache = _make_repo(
        tmp_path,
        "py_inv",
        {
            "serializer.py": (
                "def serialize_record(rec: dict[str, str]) -> str:\n"
                "    out = []\n"
                "    for k, v in rec.items():\n"
                "        out.append(f'{k}={v}')\n"
                "    return ';'.join(out)\n\n"
                "def deserialize_record(raw: str) -> dict[str, str]:\n"
                "    result: dict[str, str] = {}\n"
                "    for part in raw.split(';'):\n"
                "        if '=' in part:\n"
                "            k, v = part.split('=', 1)\n"
                "            result[k] = v\n"
                "    return result\n"
            )
        },
    )
    with pin_snapshot(py_repo, cache_dir=py_cache) as snap:
        q = "deserializing record string split semicolon"
        sels = select_spans(
            snap,
            ["serializer.py"],
            {t.lower() for t in tokenize_query_terms(q)},
            {},
        )
        assert sels and sels[0].name == "deserialize_record"

    if not is_universal_tags_available():
        pytest.skip("optional [grammars] extra not installed")

    poly_repo, poly_cache = _make_repo(
        tmp_path,
        "poly_ws",
        {
            "parser.go": (
                "package codec\n\n"
                "func EncodeFrame(b []byte) string {\n"
                "    if len(b) == 0 { return \"\" }\n"
                "    return string(b)\n"
                "}\n\n"
                "func DecodeFrame(s string) ([]byte, error) {\n"
                "    if len(s) == 0 { return nil, nil }\n"
                "    return []byte(s), nil\n"
                "}\n"
            ),
            "codec.rs": (
                "pub fn encode_packet(data: &[u8]) -> String {\n"
                "    String::from_utf8_lossy(data).to_string()\n"
                "}\n\n"
                "pub fn decode_packet(raw: &str) -> Vec<u8> {\n"
                "    raw.as_bytes().to_vec()\n"
                "}\n"
            ),
            "Codec.java": (
                "public class Codec {\n"
                "    public String formatHeader(String v) {\n"
                "        return v.trim();\n"
                "    }\n"
                "    public String parseHeader(String raw) {\n"
                "        if (raw == null) { throw new IllegalArgumentException(\"empty\"); }\n"
                "        return raw.trim();\n"
                "    }\n"
                "}\n"
            ),
            "Widget.tsx": (
                "export function serializeTagList(tags: string[]): string {\n"
                "  return tags.join(',');\n"
                "}\n\n"
                "export function parseTagList(raw: string): string[] {\n"
                "  if (!raw.trim()) return [];\n"
                "  return raw.split(',').map((t) => t.trim());\n"
                "}\n"
            ),
            "buffer.cpp": (
                "#include <string>\n\n"
                "std::string encode_record(const std::string& v) {\n"
                "  return '[' + v + ']';\n"
                "}\n\n"
                "std::string decode_record(const std::string& raw) {\n"
                "  if (raw.size() < 2) { return \"\"; }\n"
                "  return raw.substr(1, raw.size() - 2);\n"
                "}\n"
            ),
        },
    )
    with pin_snapshot(poly_repo, cache_dir=poly_cache) as snap:
        s_go = select_spans(
            snap, ["parser.go"], {"decoding", "decode", "frame", "string"}, {}
        )
        assert s_go and "DecodeFrame" in s_go[0].name
        s_rs = select_spans(
            snap, ["codec.rs"], {"decoding", "decode", "packet", "bytes"}, {}
        )
        assert s_rs and "decode_packet" in s_rs[0].name
        s_java = select_spans(
            snap, ["Codec.java"], {"parsing", "parse", "header", "empty"}, {}
        )
        assert s_java and "parseHeader" in s_java[0].name
        s_tsx = select_spans(
            snap, ["Widget.tsx"], {"parsing", "parse", "tag", "list"}, {}
        )
        assert s_tsx and "parseTagList" in s_tsx[0].name and "<anon" not in s_tsx[0].name
        s_cpp = select_spans(
            snap, ["buffer.cpp"], {"decoding", "decode", "record", "substr"}, {}
        )
        assert s_cpp and "decode_record" in s_cpp[0].name


def test_p16_error_literal_nested_class_unicode_and_session_invalidation(
    tmp_path: Path,
) -> None:
    src = (
        "class OuterEngine:\n"
        "    class InnerValidator:\n"
        "        def validate_café_token(self, raw: str) -> bool:\n"
        "            if 'ERR_4092_BAD_ESCAPE' in raw:\n"
        "                raise ValueError('ERR_4092_BAD_ESCAPE: malformed escape')\n"
        "            return True\n\n"
        "    def format_summary(self, raw: str) -> str:\n"
        "        return f'summary:{raw}'\n"
    )
    repo, cache = _make_repo(tmp_path, "edge_ws", {"engine.py": src})
    with pin_snapshot(repo, cache_dir=cache) as snap:
        q = "ERR_4092_BAD_ESCAPE validate_café_token malformed escape"
        sels = select_spans(
            snap,
            ["engine.py"],
            {t.lower() for t in tokenize_query_terms(q)},
            {},
            identifiers=query_identifiers(q),
        )
        assert sels and "validate_café_token" in sels[0].name

    # Verify interval dedup and automatic invalidation on file mutation (isolated cache).
    from ontograph.intelligence.session_ledger import (
        SharedSessionLedger,
        resolve_session_identity,
    )

    big_file = repo / "big.py"
    lines_v1 = [f"def fn_{i}(x: int) -> int:\n    return x + {i}\n" for i in range(40)]
    text_v1 = "".join(lines_v1)
    big_file.write_text(text_v1, encoding="utf-8")
    n_lines = len(text_v1.splitlines())
    ledger = SharedSessionLedger(cache)
    ident = resolve_session_identity(
        workspace_id="ws_edge_p16",
        host_app="opencode",
        host_session_id="sess-phase-p-invalidation-01",
        trusted_source=True,
    )
    r1 = ledger.evaluate_native_read(
        ident,
        workspace_root=repo,
        rel_path="big.py",
        line_start=1,
        line_end=n_lines,
        returned_text=text_v1,
        host_call_id="call-r1",
    )
    assert r1["modified"] is False
    ledger.sync_visible_call_ids(ident, ["call-r1"])
    r2 = ledger.evaluate_native_read(
        ident,
        workspace_root=repo,
        rel_path="big.py",
        line_start=1,
        line_end=n_lines,
        returned_text=text_v1,
        host_call_id="call-r2",
    )
    assert r2["modified"] is True
    assert "Already in context" in str(r2["output"])

    # Mutate file content -> next read MUST NOT deduplicate stale content.
    text_v2 = text_v1.replace("return x + 5", "return x + 555")
    big_file.write_text(text_v2, encoding="utf-8")
    r3 = ledger.evaluate_native_read(
        ident,
        workspace_root=repo,
        rel_path="big.py",
        line_start=1,
        line_end=n_lines,
        returned_text=text_v2,
        host_call_id="call-r3",
    )
    assert r3["modified"] is False


def test_p16_gnn_pure_numpy_zero_scipy_zero_torch_and_compact_prompt_budgets() -> None:
    # Fresh subprocess verifies neither scipy nor torch is loaded during GNN self-test!
    probe = (
        "import json, sys\n"
        "from ontograph.inference.selftest import run_gnn_self_test\n"
        "rep = run_gnn_self_test()\n"
        "print(json.dumps({'ok': rep['ok'], 'state': rep['state'], "
        "'scipy': 'scipy' in sys.modules, 'torch': 'torch' in sys.modules}))\n"
    )
    out = subprocess.check_output([sys.executable, "-c", probe], text=True)
    res = json.loads(out.strip().splitlines()[-1])
    assert res["ok"] is True
    assert res["state"] == "APPLIED"
    assert res["scipy"] is False
    assert res["torch"] is False

    # Compact prompt overhead ceilings (P.11).
    assert len(SERVER_INSTRUCTIONS.encode("utf-8")) <= 360
    for cid in ALL_CLIENTS:
        rules = generate_ide_rules(cid)
        assert len(rules.content.encode("utf-8")) <= 700, f"{cid} rules too verbose"
