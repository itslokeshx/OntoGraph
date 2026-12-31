"""Phase F regression & adversarial test suite: Minimal Sufficient Evidence Compiler."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from mcp import Client

from ontograph.config import IndexPolicy
from ontograph.context_packing.budget import resolve_budget_policy
from ontograph.context_packing.contracts import EvidenceState, verify_edit_ready_span
from ontograph.context_packing.excerpts import (
    EvidenceSpan,
    compact_verbose_docstrings,
    dedupe_evidence_spans,
)
from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    cap_bug_markdown_doc,
    format_edit_ready_lines,
    render_pack_markdown,
)
from ontograph.context_packing.packers import pack_bug_localization
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.inference.contracts import (
    LocateResult,
    ModelHealth,
    RankedCandidate,
    RankingMetadata,
)
from ontograph.inputs.security import redact_production_text
from ontograph.mcp.client_configs import ALL_CLIENTS, generate_ide_rules
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_expand_context,
    handle_find_symbol,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import (
    ExpandContextArgs,
    FindSymbolArgs,
    LocateBugArgs,
    TraceDependenciesArgs,
)
from ontograph.mcp.server import SERVER_INSTRUCTIONS, build_mcp_server


def _fences_balanced(md: str) -> bool:
    open_len = 0
    for ln in md.splitlines():
        st = ln.lstrip()
        if not st.startswith("```"):
            continue
        n = 0
        while n < len(st) and st[n] == "`":
            n += 1
        info = st[n:].strip()
        if open_len == 0:
            open_len = n
        elif n >= open_len and not info:
            open_len = 0
    return open_len == 0


def _verify_numbered_blocks_against_disk(repo: Path, md: str) -> int:
    """Independently validate every numbered line (`N| text`) in Markdown against source on disk."""
    checked = 0
    lines = md.splitlines()
    i = 0
    hdr_re = re.compile(r"^#{2,3}\s+(?:#\d+\s+)?([^\s:]+):(\d+)-(\d+)\b")
    ln_re = re.compile(r"^\s*(\d+)\|\s?(.*)$")
    while i < len(lines):
        m = hdr_re.match(lines[i])
        if m:
            rel_path, ls_s, le_s = m.group(1), int(m.group(2)), int(m.group(3))
            fp = repo / rel_path
            if fp.is_file() and i + 1 < len(lines) and lines[i + 1].startswith("```"):
                disk_lines = (
                    fp.read_text(encoding="utf-8")
                    .replace("\r\n", "\n")
                    .replace("\r", "\n")
                    .split("\n")
                )
                if disk_lines and disk_lines[-1] == "":
                    disk_lines = disk_lines[:-1]
                j = i + 2
                block_lines: list[str] = []
                while j < len(lines) and not lines[j].startswith("```"):
                    block_lines.append(lines[j])
                    j += 1
                numbered = [ln_re.match(b) for b in block_lines]
                if block_lines and all(nm is not None for nm in numbered):
                    for nm in numbered:
                        assert nm is not None
                        lno = int(nm.group(1))
                        txt = nm.group(2)
                        assert ls_s <= lno <= le_s, f"Line {lno} outside [{ls_s},{le_s}]"
                        assert 1 <= lno <= len(disk_lines), (
                            f"Line {lno} out of range for {rel_path}"
                        )
                        assert disk_lines[lno - 1] == txt, (
                            f"Source drift in {rel_path}:{lno}: "
                            f"expected {disk_lines[lno - 1]!r}, got {txt!r}"
                        )
                        checked += 1
                i = j
        i += 1
    return checked


def _make_fullstack_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "fullstack_repo"
    (repo / "frontend").mkdir(parents=True)
    (repo / "backend" / "api").mkdir(parents=True)
    (repo / "backend" / "services").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    # CRLF file with Unicode + typed params (secret/token annotations must NOT be corrupted)
    (repo / "backend" / "services" / "refunds.py").write_bytes(
        (
            "def validate_refund_window(days_elapsed: int, token: str) -> bool:\r\n"
            "    if days_elapsed < 0 or not token:\r\n"
            "        return False\r\n"
            "    return days_elapsed <= 30\r\n"
            "\r\n"
            "def execute_refund_ledger(order_id: str, amount_cents: int, secret: str) -> dict:\r\n"
            "    # Note: currency symbol € must preserve exact offsets\r\n"
            "    if amount_cents <= 0:\r\n"
            "        raise ValueError('refund amount must be positive €')\r\n"
            "    if not validate_refund_window(10, secret):\r\n"
            "        raise PermissionError('refund window closed')\r\n"
            "    return {'order_id': order_id, 'refunded': amount_cents}\r\n"
        ).encode()
    )
    (repo / "backend" / "api" / "refund_routes.py").write_text(
        "from backend.services.refunds import execute_refund_ledger\n"
        "\n"
        "def post_order_refund(order_id: str, cents: int, secret: str) -> dict:\n"
        "    route = '/api/orders/refund'\n"
        "    return {'route': route, 'res': execute_refund_ledger(order_id, cents, secret)}\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "RefundButton.tsx").write_text(
        "export async function submitOrderRefund(orderId: string, cents: number, token: string) {\n"
        "  const resp = await fetch('/api/orders/refund', {\n"
        "    method: 'POST',\n"
        "    body: JSON.stringify({ orderId, cents, token }),\n"
        "  });\n"
        "  if (!resp.ok) {\n"
        "    throw new Error('refund request failed');\n"
        "  }\n"
        "  return resp.json();\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "backend" / "services" / "secrets_cfg.py").write_text(
        "API_KEY = 'sk-LIVE_SECRET_KEY_ABCDEF1234567890'\n"
        "def load_gateway_client(timeout_s: int) -> dict:\n"
        "    return {'key': API_KEY, 'timeout': timeout_s}\n",
        encoding="utf-8",
    )
    (repo / "backend" / "services" / "ambig_a.py").write_text(
        "def shared_dispatcher(payload: dict) -> int:\n    return len(payload) + 1\n",
        encoding="utf-8",
    )
    (repo / "backend" / "services" / "ambig_b.py").write_text(
        "def shared_dispatcher(payload: dict) -> int:\n    return len(payload) + 2\n",
        encoding="utf-8",
    )
    # Multi-hop & circular dependency graph
    (repo / "backend" / "services" / "cycle_a.py").write_text(
        "from backend.services.cycle_b import step_b\n"
        "def step_a(n: int) -> int:\n"
        "    return 0 if n <= 0 else step_b(n - 1)\n",
        encoding="utf-8",
    )
    (repo / "backend" / "services" / "cycle_b.py").write_text(
        "from backend.services.cycle_c import step_c\n"
        "def step_b(n: int) -> int:\n"
        "    return 0 if n <= 0 else step_c(n - 1)\n",
        encoding="utf-8",
    )
    (repo / "backend" / "services" / "cycle_c.py").write_text(
        "from backend.services.cycle_a import step_a\n"
        "def step_c(n: int) -> int:\n"
        "    return 0 if n <= 0 else step_a(n - 1)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_refunds.py").write_text(
        "from backend.services.refunds import execute_refund_ledger\n"
        "def test_execute_refund_ledger():\n"
        "    out = execute_refund_ledger('ord_1', 500, 'tok')\n"
        "    assert out['refunded'] == 500\n",
        encoding="utf-8",
    )

    cache = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))
    return repo, cache


def test_f2_evidence_sufficiency_contract_and_adversarial_edit_ready_guards() -> None:
    """EDIT_READY is denied on folded/compacted/partial/redacted/stale/mismatched spans."""
    assert EvidenceState.EDIT_READY.value == "EDIT_READY"
    assert EvidenceState.PROVISIONAL_UNINDEXED.value == "PROVISIONAL_UNINDEXED"

    clean_src = "def calc(x: int) -> int:\n    return x + 1"
    assert verify_edit_ready_span(
        clean_src,
        10,
        11,
        snapshot_id="snap_1",
        complete=True,
        freshness="verified",
    )
    # Missing snapshot
    assert not verify_edit_ready_span(clean_src, 10, 11, snapshot_id="", complete=True)
    # Stale snapshot
    assert not verify_edit_ready_span(
        clean_src, 10, 11, snapshot_id="snap_1", complete=True, freshness="stale"
    )
    # Folded / partial / compacted / redacted
    assert not verify_edit_ready_span(
        clean_src, 10, 11, snapshot_id="snap_1", complete=True, folded=True
    )
    assert not verify_edit_ready_span(
        clean_src, 10, 11, snapshot_id="snap_1", complete=True, partial=True
    )
    assert not verify_edit_ready_span(
        clean_src, 10, 11, snapshot_id="snap_1", complete=True, compacted=True
    )
    assert not verify_edit_ready_span(
        clean_src, 10, 11, snapshot_id="snap_1", complete=True, redacted=True
    )
    # Line-count mismatch (e.g., compacted docstring shrunk line count)
    assert not verify_edit_ready_span(clean_src, 10, 15, snapshot_id="snap_1", complete=True)
    # Synthetic omission / redaction markers embedded in text
    assert not verify_edit_ready_span(
        "def f():\n    # ... doc L2-L2 (1 lines): hi ...",
        1,
        2,
        snapshot_id="snap_1",
        complete=True,
    )
    assert not verify_edit_ready_span(
        "KEY = '[REDACTED]'\nreturn KEY",
        1,
        2,
        snapshot_id="snap_1",
        complete=True,
    )

    # CRLF + JS U+2028 line-offset preservation in format_edit_ready_lines
    crlf_unicode = "const a = 'ok\u2028still_line_1';\r\nconst b = 'line2';\r\nreturn a + b;"
    formatted = format_edit_ready_lines(crlf_unicode, start_line=10)
    assert formatted.splitlines() == [
        "10| const a = 'ok",  # wait: splitlines() splits on U+2028; verify with split('\n')!
        "still_line_1';",
        "11| const b = 'line2';",
        "12| return a + b;",
    ]
    assert formatted.split("\n") == [
        "10| const a = 'ok\u2028still_line_1';",
        "11| const b = 'line2';",
        "12| return a + b;",
    ]

    # Compacted docstrings MUST NOT get sequential wrong line numbers or EDIT-READY
    doc_src = "\n".join(
        [
            "def process_item(x: int) -> int:",
            '    """Summary line.',
            "    Detail 1.",
            "    Detail 2.",
            "    Detail 3.",
            '    """',
            "    return x * 2",
        ]
    )
    compacted = compact_verbose_docstrings(doc_src, line_start=1, hash_comments=True)
    assert compacted != doc_src
    doc_dict: dict[str, Any] = {
        "type": "bug_localization",
        "st": "OK",
        "snap": "snap_x",
        "ranker": "light_c1",
        "paths": ["mod.py"],
        "items": [
            {
                "rk": 1,
                "p": 0,
                "primary": True,
                "complete": True,
                "compacted": True,
                "ls": 1,
                "le": 7,
                "ex": compacted,
            }
        ],
    }
    md_comp = render_pack_markdown(doc_dict, edit_ready=True, line_numbers=True)
    assert "EDIT-READY" not in md_comp
    assert "COMPACTED" in md_comp
    assert "3|     return x * 2" not in md_comp  # never fabricate shifted line number 3 for L7!


def test_f2_redactor_preserves_type_annotations_and_redacts_real_secrets() -> None:
    """Typed parameters (`token: str`, `secret: Optional[str]`) stay intact; real secrets redact."""
    typed_sig = (
        "def verify(secret: str, lock_token: str, api_key: Optional[str]) -> bool:\n"
        "export function auth(token: string, password: string): boolean {\n"
        "fn sign(secret: &str) -> String {\n"
    )
    out_ok, cnt_ok, _ = redact_production_text(typed_sig)
    assert cnt_ok == 0
    assert out_ok == typed_sig

    leaked = (
        "API_KEY = 'sk-LIVE_SECRET_VALUE_9988776655'\n"
        "DB_PASSWORD=prod_super_secret_pw\n"
        "AUTH_TOKEN: \"bearer_secret_token_xyz123\"\n"
    )
    out_red, cnt_red, _ = redact_production_text(leaked)
    assert cnt_red >= 3
    assert "sk-LIVE_SECRET_VALUE_9988776655" not in out_red
    assert "prod_super_secret_pw" not in out_red
    assert "bearer_secret_token_xyz123" not in out_red


def test_f1_f5_exact_vague_fullstack_multihop_cycles_and_disk_ground_truth(tmp_path: Path) -> None:
    """Validate exact, vague NL, full-stack TS->Py, cycles, ambiguous/missing, & disk fidelity."""
    repo, cache = _make_fullstack_repo(tmp_path)
    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            output_mode="text",
            wire_format="markdown",
            default_bug_mode="light",
        )
    )
    try:
        # 1. Exact symbol lookup + independent source verification on CRLF/Unicode file
        r_exact = handle_locate_bug(
            st,
            LocateBugArgs(query="execute_refund_ledger", symbols=["execute_refund_ledger"]),
            session_scope="s_exact",
        )
        txt_exact = r_exact.content[0].text
        assert "backend/services/refunds.py" in txt_exact
        assert "EDIT-READY" in txt_exact
        assert "token: str" in txt_exact and "secret: str" in txt_exact
        assert _fences_balanced(txt_exact)
        checked_n = _verify_numbered_blocks_against_disk(repo, txt_exact)
        assert checked_n >= 8, f"Expected >=8 independently verified lines, got {checked_n}"

        # 2. Vague natural-language query (no symbol name)
        r_vague = handle_locate_bug(
            st,
            LocateBugArgs(query="refund window closed negative amount rejected"),
            session_scope="s_vague",
        )
        txt_vague = r_vague.content[0].text
        assert "backend/services/refunds.py" in txt_vague
        assert _verify_numbered_blocks_against_disk(repo, txt_vague) >= 5

        # 3. Full-stack frontend-to-backend execution path (/api/orders/refund)
        r_fs = handle_locate_bug(
            st,
            LocateBugArgs(
                query="submitOrderRefund frontend POST /api/orders/refund failing",
                budget="balanced",
            ),
            session_scope="s_fullstack",
        )
        txt_fs = r_fs.content[0].text
        assert "frontend/RefundButton.tsx" in txt_fs
        assert (
            "backend/api/refund_routes.py" in txt_fs
            or "backend/services/refunds.py" in txt_fs
        )
        assert _fences_balanced(txt_fs)
        assert len(txt_fs.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES

        # 4. Redacted file MUST show [REDACTED] and NEVER [EDIT-READY]
        r_sec = handle_locate_bug(
            st,
            LocateBugArgs(query="load_gateway_client timeout_s", symbols=["load_gateway_client"]),
            session_scope="s_sec",
        )
        txt_sec = r_sec.content[0].text
        assert "sk-LIVE_SECRET_KEY_ABCDEF1234567890" not in txt_sec
        assert "REDACTED" in txt_sec
        assert "EDIT-READY" not in txt_sec

        # 5. Missing and ambiguous symbols
        r_miss = handle_find_symbol(st, FindSymbolArgs(symbol="nonexistent_quantum_symbol_xyz"))
        assert "NO_MATCH" in r_miss.content[0].text
        r_amb = handle_find_symbol(st, FindSymbolArgs(symbol="shared_dispatcher"))
        txt_amb = r_amb.content[0].text
        assert "ambig_a.py" in txt_amb and "ambig_b.py" in txt_amb

        # 6. Multi-hop circular dependency graph terminates cleanly & reports cycle
        r_cyc = handle_trace_dependencies(
            st,
            TraceDependenciesArgs(target="step_a", direction="out", max_depth=4),
        )
        txt_cyc = r_cyc.content[0].text
        assert "step_b" in txt_cyc and "step_c" in txt_cyc
        assert "## Cycles" in txt_cyc

        # 7. Deterministic output across repeated runs (fresh scopes -> identical normalized text)
        d1 = handle_locate_bug(
            st, LocateBugArgs(query="execute_refund_ledger"), session_scope="det_1"
        ).content[0].text
        d2 = handle_locate_bug(
            st, LocateBugArgs(query="execute_refund_ledger"), session_scope="det_2"
        ).content[0].text
        norm1 = re.sub(r"exp_[A-Za-z0-9_-]+", "exp_H", d1)
        norm2 = re.sub(r"exp_[A-Za-z0-9_-]+", "exp_H", d2)
        assert norm1 == norm2
    finally:
        st.close()


def test_f3_f4_f7_tiny_budgets_dedup_overlap_trim_and_ledger_consistency(tmp_path: Path) -> None:
    """Verify tiny budgets (no silent drop), overlapping dedup/trim, force resend, & ledger sync."""
    repo, cache = _make_fullstack_repo(tmp_path)
    # Add a long file for overlapping expansion + tiny-budget testing
    (repo / "backend" / "services" / "long_worker.py").write_text(
        "\n".join(
            [
                "def run_batch_worker(items: list[str]) -> int:",
                *[f"    step_{i} = len(items) + {i}" for i in range(1, 75)],
                "    return step_74",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))

    # 1. dedupe_evidence_spans removes overlapping ranges deterministically
    sp_a = EvidenceSpan(
        path="a.py", line_start=1, line_end=20, text="x\n" * 19 + "x", complete=True
    )
    sp_dup = EvidenceSpan(
        path="a.py", line_start=5, line_end=15, text="y\n" * 10 + "y", complete=True
    )
    sp_b = EvidenceSpan(
        path="a.py", line_start=25, line_end=30, text="z\n" * 5 + "z", complete=True
    )
    deduped = dedupe_evidence_spans([sp_a, sp_dup, sp_b])
    assert [(s.line_start, s.line_end) for s in deduped] == [(1, 20), (25, 30)]

    # 2. Strict tiny budgets (128 & 256 tokens) stay strictly within byte cap & signal truncation
    st_md = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            output_mode="text",
            wire_format="markdown",
            default_bug_mode="light",
        )
    )
    st_json = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            output_mode="text",
            wire_format="json",
            default_bug_mode="light",
        )
    )
    try:
        for tok_b in (128, 256):
            pol = resolve_budget_policy(tok_b)
            r_tiny_md = handle_locate_bug(
                st_md,
                LocateBugArgs(query="run_batch_worker step_74", budget=tok_b),
                session_scope=f"tiny_{tok_b}",
            )
            md_txt = r_tiny_md.content[0].text
            assert len(md_txt.encode("utf-8")) <= pol.max_bytes, (
                f"Tiny budget {tok_b} ({pol.max_bytes}B) exceeded: {len(md_txt.encode('utf-8'))}B"
            )
            assert _fences_balanced(md_txt)

            r_tiny_j = handle_locate_bug(
                st_json,
                LocateBugArgs(query="run_batch_worker step_74", budget=tok_b),
                session_scope=f"tiny_j_{tok_b}",
            )
            j_raw = r_tiny_j.content[0].text.encode("utf-8")
            assert len(j_raw) <= pol.max_bytes
            j_doc = json.loads(j_raw)
            assert j_doc.get("trunc") is True or j_doc.get("st") == "BUDGET_EXCEEDED"

        # 3. Overlapping expand_context trims already-delivered prefix instead of duplicating lines
        snap, status = st_json.open_snapshot(check_live=False)
        try:
            ws_id = str(status["workspace_id"])
            h = st_json.expansions.register(
                workspace_id=ws_id,
                generation=snap.generation,
                snapshot_id=snap.snapshot_id,
                target_kind="source_excerpt",
                target_key="backend/services/long_worker.py",
                family_id="fam_ov",
            )
            e1 = st_json.expansions.expand(
                snap, token=h.token, workspace_id=ws_id, line_start=1, line_end=20
            )
            assert e1.status == "OK" and e1.payload["lines"] == [1, 20]
            # Request overlapping [10..35]: should trim to unseen [21..35]
            e2 = st_json.expansions.expand(
                snap, token=h.token, workspace_id=ws_id, line_start=10, line_end=35
            )
            assert e2.status == "OK"
            assert e2.payload["lines"] == [21, 35]
            assert e2.payload.get("trimmed_overlap") is True
            # Exact repeat [1..20] -> already_sent; force=True -> explicit bounded resend works!
            e3 = st_json.expansions.expand(
                snap, token=h.token, workspace_id=ws_id, line_start=1, line_end=20
            )
            assert e3.payload.get("already_sent") is True
            e4 = st_json.expansions.expand(
                snap, token=h.token, workspace_id=ws_id, line_start=1, line_end=20, force=True
            )
            assert e4.status == "OK" and e4.payload["lines"] == [1, 20]
            assert "already_sent" not in e4.payload
        finally:
            snap.close()

        # Verify handle_expand_context respects tiny custom budget too
        r_ex_tiny = handle_expand_context(
            st_md, ExpandContextArgs(handle=h.token, line_start=36, line_end=70, budget=128)
        )
        tiny_cap = resolve_budget_policy(128).max_bytes
        assert len(r_ex_tiny.content[0].text.encode("utf-8")) <= tiny_cap
        assert _fences_balanced(r_ex_tiny.content[0].text)

        # 4. cap_bug_markdown_doc records explicit trunc/budget_trimmed when shedding spans
        big_code = "\n".join(f"line_{i} = {i} * 2" for i in range(1, 220))
        big_doc: dict[str, Any] = {
            "type": "bug_localization",
            "st": "OK",
            "snap": "snap_cap",
            "ranker": "light_c1",
            "paths": ["primary.py", "secondary.py"],
            "items": [
                {
                    "rk": 1,
                    "p": 0,
                    "primary": True,
                    "complete": True,
                    "ls": 1,
                    "le": 219,
                    "ex": big_code,
                },
                {
                    "rk": 2,
                    "p": 1,
                    "complete": True,
                    "ls": 1,
                    "le": 219,
                    "ex": big_code,
                },
            ],
            "impact": {"callers": [[1, 10, "caller_fn"]]},
        }
        trimmed_doc, trimmed_md = cap_bug_markdown_doc(
            big_doc, edit_ready=True, line_numbers=True, max_bytes=3_000
        )
        assert len(trimmed_md.encode("utf-8")) <= 3_000
        assert _fences_balanced(trimmed_md)
        assert trimmed_doc.get("trunc") is True
        assert any("budget_trimmed:" in str(x) for x in trimmed_doc.get("lim", ()))
        # Dropped secondary item has no 'ex', so session ledger will NEVER falsely record it
        assert "ex" not in trimmed_doc["items"][1]
    finally:
        st_md.close()
        st_json.close()


def test_f2_stale_snapshot_denied_edit_ready_and_marked_stale(tmp_path: Path) -> None:
    """Stale freshness propagates into pack_bug_localization & blocks EDIT-READY."""
    loc = LocateResult(
        snapshot_id="snap_stale_1",
        generation=1,
        workspace_id="ws_1",
        retrieval_status="OK",
        evidence_strength="strong",
        regime="verified_path_or_trace",
        degraded_reasons=(),
        candidates=(
            RankedCandidate(
                rank=1,
                file_id=1,
                path="app.py",
                score=1.0,
                base_score=1.0,
                c1_rank=1,
                is_direct_anchor=True,
                anchor_retained_in_pool=True,
                in_projected_graph=False,
                channels=("exact",),
                protection="direct_anchor",
                parse_status="OK",
                sha256="abc123",
            ),
        ),
        ranking=RankingMetadata(
            requested_mode="light",
            actual_ranker="light_c1",
            model_id="light",
            model_version="v1",
            health_status=ModelHealth.READY,
            degraded=False,
            fallback_reason=None,
            protect_direct_anchors=True,
            anchor_retention_enforced=True,
            schema_digest="s",
            ontology_schema_hash="o",
            dataset_digest=None,
            ranking_ms=1.0,
            weights_load_ms=0.0,
            artifact_size_bytes=0,
        ),
        retrieval_ms=1.0,
        total_ms=1.0,
        projected_nodes=0,
        projected_edges=0,
        total_pool_size=1,
        query_compacted=False,
    )
    sp = EvidenceSpan(
        path="app.py",
        snapshot_id="snap_stale_1",
        line_start=1,
        line_end=2,
        text="def f():\n    return 1",
        complete=True,
        whole_file=True,
    )
    doc, _raw, _ = pack_bug_localization(
        loc,
        extra_spans={"app.py": [sp]},
        freshness="stale",
        dirty_count=2,
    )
    assert doc.get("fresh") == "stale"
    assert doc.get("dirty") == 2
    md = render_pack_markdown(doc, edit_ready=True, line_numbers=True)
    assert "STALE" in md
    assert "EDIT-READY" not in md
    assert "expand_context" in md


def test_f_large_hub_graph_deadline_cancellation_and_concurrency(tmp_path: Path) -> None:
    """Verify bounded hub graph, deadline/cancel propagation, and 8-thread concurrent safety."""
    repo = tmp_path / "hub_repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "hub.py").write_text(
        "def central_dispatch(event: str) -> str:\n    return f'ok:{event}'\n",
        encoding="utf-8",
    )
    for i in range(60):
        (repo / "src" / f"caller_{i:02d}.py").write_text(
            f"from src.hub import central_dispatch\n"
            f"def trigger_{i:02d}() -> str:\n"
            f"    return central_dispatch('ev_{i:02d}')\n",
            encoding="utf-8",
        )
    cache = tmp_path / "cache"
    sync_workspace(repo, SyncOptions(cache_dir=cache, policy=IndexPolicy(cochange_enabled=False)))

    st = MCPAppState(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            output_mode="text",
            wire_format="markdown",
            default_bug_mode="light",
        )
    )
    try:
        # 1. Large hub stays strictly bounded <= 9,800 B
        r_hub = handle_locate_bug(
            st, LocateBugArgs(query="central_dispatch event"), session_scope="hub_s"
        )
        hub_txt = r_hub.content[0].text
        assert "src/hub.py" in hub_txt
        assert len(hub_txt.encode("utf-8")) <= MAX_INLINE_MARKDOWN_BYTES
        assert _fences_balanced(hub_txt)

        # 2. Pre-cancelled event & expired deadline return cleanly immediately
        ev = threading.Event()
        ev.set()
        r_cancel = handle_locate_bug(
            st, LocateBugArgs(query="central_dispatch"), cancel_event=ev
        )
        assert "CANCELLED" in r_cancel.content[0].text

        r_dl = handle_locate_bug(
            st,
            LocateBugArgs(query="central_dispatch"),
            deadline_monotonic=time.monotonic() - 1.0,
        )
        assert "DEADLINE_EXCEEDED" in r_dl.content[0].text

        # 3. 8 concurrent threads: zero crashes, deterministic bounded outputs
        def _worker(idx: int) -> tuple[int, bool]:
            res = handle_locate_bug(
                st,
                LocateBugArgs(query=f"trigger_{idx:02d} central_dispatch"),
                session_scope=f"conc_{idx}",
            )
            txt = res.content[0].text
            return len(txt.encode("utf-8")), _fences_balanced(txt) and "central_dispatch" in txt

        with ThreadPoolExecutor(max_workers=8) as pool:
            outs = list(pool.map(_worker, range(8)))
        for b_len, ok in outs:
            assert ok and b_len <= MAX_INLINE_MARKDOWN_BYTES
    finally:
        st.close()


def test_f3_f6_rules_no_hardcoded_deep_and_compact_catalog_under_1900b(tmp_path: Path) -> None:
    """Verify Findings A, L, and F6: no hardcoded budget='deep' in rules & catalog <= 1,900 B."""
    for cid in ALL_CLIENTS:
        r = generate_ide_rules(cid)
        assert 'locate_bug(query=..., budget="deep")' not in r.content
        assert "locate_bug(query=...)" in r.content
        assert "COMPLETE FILE" in r.content
        assert "PARTIAL" in r.content and "STALE" in r.content

    assert "never stop on [PARTIAL]" not in SERVER_INSTRUCTIONS
    assert "expand [PARTIAL] before editing" in SERVER_INSTRUCTIONS
    assert "minimal" in SERVER_INSTRUCTIONS.lower() and "balanced" in SERVER_INSTRUCTIONS.lower()

    repo, cache = _make_fullstack_repo(tmp_path)
    srv, st = build_mcp_server(
        MCPServerConfig(
            workspace=repo,
            cache_dir=cache,
            auto_index=False,
            live_sync=False,
            output_mode="text",
            wire_format="markdown",
            tool_profile="compact",
            default_bug_mode="light",
        )
    )

    async def _check_catalog() -> None:
        async with Client(srv) as client:
            tools_res = await client.list_tools()
            assert sorted(t.name for t in tools_res.tools) == [
                "expand_context",
                "inspect_symbol",
                "locate_bug",
            ]
            wire_b = len(
                tools_res.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")
            )
            assert wire_b <= 1_900, f"Compact tools/list wire bytes exceeded 1900: {wire_b}"

    try:
        asyncio.run(_check_catalog())
    finally:
        st.close()
