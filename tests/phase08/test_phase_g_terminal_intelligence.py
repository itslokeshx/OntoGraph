"""Phase G: Terminal Output Intelligence, Streaming Compression & Recovery Tests."""

from __future__ import annotations

import io
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import zlib
from pathlib import Path
from typing import Any

import pytest

from ontograph.cli import main as cli_main
from ontograph.context_packing.contracts import verify_edit_ready_span
from ontograph.context_packing.markdown_renderer import render_pack_markdown
from ontograph.inputs.security import redact_production_text
from ontograph.intelligence.terminal import (
    SMALL_OUTPUT_BYPASS_BYTES,
    StreamingTerminalCompressor,
    TerminalRecoveryStore,
    diagnostic_fingerprint,
    run_wrapped_command,
)
from ontograph.intelligence.v2_tools import compress_cli_output
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import handle_expand_context
from ontograph.mcp.roi import WorkspaceROILedger
from ontograph.mcp.schemas import ExpandContextArgs
from ontograph.mcp.server import build_mcp_server
from ontograph.workspace import WorkspaceJail

PY = sys.executable


# ---------------------------------------------------------------------------
# G.0 Phase F Follow-Up Verification: EDIT-READY Fidelity & Redactor Precision
# ---------------------------------------------------------------------------


def test_g0_edit_ready_rejects_missing_snapshot_and_verifies_content() -> None:
    src = "def f():\n    return 1"
    assert (
        verify_edit_ready_span(
            src,
            1,
            2,
            snapshot_id="",
            complete=True,
            expected_text=src,
        )
        is False
    )
    assert (
        verify_edit_ready_span(
            "def f():\n    return 2",
            1,
            2,
            snapshot_id="snap-1",
            complete=True,
            expected_text=src,
        )
        is False
    )
    assert (
        verify_edit_ready_span(
            "def f():\x00\n    return 1",
            1,
            2,
            snapshot_id="snap-1",
            complete=True,
        )
        is False
    )
    assert (
        verify_edit_ready_span(
            src,
            1,
            2,
            snapshot_id="snap-1",
            complete=True,
            expected_text=src,
        )
        is True
    )
    doc_no_snap: dict[str, Any] = {
        "type": "bug_localization",
        "q": "bug in f",
        "snap": "",
        "fresh": "verified",
        "paths": ["a.py"],
        "items": [
            {
                "p": 0,
                "rk": 1,
                "ls": 1,
                "le": 2,
                "ex": src,
                "primary": True,
                "complete": True,
            }
        ],
    }
    md_no = render_pack_markdown(doc_no_snap, edit_ready=True, line_numbers=True)
    assert "EDIT-READY" not in md_no
    doc_with_snap = dict(doc_no_snap, snap="snap-1")
    md_yes = render_pack_markdown(doc_with_snap, edit_ready=True, line_numbers=True)
    assert "EDIT-READY" in md_yes


def test_g0_redactor_preserves_typed_params_and_redacts_real_secrets() -> None:
    benign = (
        "def authenticate(token: str, secret: str, password: string, "
        "api_key: Optional[str] = None) -> bool:\n    return bool(token)\n"
    )
    out_b, cnt_b, _cats_b = redact_production_text(benign)
    assert cnt_b == 0
    assert "token: str" in out_b
    assert "secret: str" in out_b
    assert "password: string" in out_b

    real_secrets = "\n".join(
        [
            'DB_PASSWORD: str = "prod_secret_99"',
            "DB_PASSWORD: str = prod_secret_99",
            'const token: string = "live_token_abc123"',
            "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig123456",
            "OPENAI_API_KEY=sk-proj-1234567890abcdefghijklmnop",
        ]
    )
    out_s, cnt_s, _cats_s = redact_production_text(real_secrets)
    assert cnt_s >= 4
    for leak in (
        "prod_secret_99",
        "live_token_abc123",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
        "sk-proj-1234567890abcdefghijklmnop",
    ):
        assert leak not in out_s


# ---------------------------------------------------------------------------
# G.2-G.4 Command Execution, Argv Safety, Signals, Deadlock & Streams
# ---------------------------------------------------------------------------


def test_command_execution_argv_metachars_unicode_cwd_and_exit_codes(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    other = tmp_path / "other_ws"
    ws.mkdir()
    other.mkdir()
    cache = tmp_path / "cache"
    marker = tmp_path / "pwned_shell"

    # Shell metacharacters, spaces, and Unicode preserved literally (shell=False).
    out = io.BytesIO()
    err = io.BytesIO()
    rc, meta = run_wrapped_command(
        [
            "--",
            PY,
            "-c",
            "import sys, os; print(repr(sys.argv[1:])); print(os.getcwd())",
            "hello world",
            "café 日本語",
            f"; touch {marker} && echo pwned | cat $(whoami)",
        ],
        workspace=other,
        cache_dir=cache,
        stdout_io=out,
        stderr_io=err,
    )
    assert rc == 0
    assert not marker.exists()
    text = out.getvalue().decode("utf-8")
    assert "hello world" in text
    assert "café 日本語" in text
    assert f"; touch {marker}" in text
    # Passing --workspace does not silently chdir the command.
    assert str(Path.cwd()) in text
    assert meta["bypassed"] is True

    # Exit codes: 0, 1, 2, 42, empty output, stderr-only.
    for code in (0, 1, 2, 42):
        o2, e2 = io.BytesIO(), io.BytesIO()
        got, _ = run_wrapped_command(
            [PY, "-c", f"import sys; sys.exit({code})"],
            workspace=ws,
            cache_dir=cache,
            stdout_io=o2,
            stderr_io=e2,
        )
        assert got == code
        assert o2.getvalue() == b""

    # Stderr-only output preserved on bypass.
    o3, e3 = io.BytesIO(), io.BytesIO()
    got3, m3 = run_wrapped_command(
        [PY, "-c", "import sys; sys.stderr.write('err only\\n'); sys.exit(1)"],
        workspace=ws,
        cache_dir=cache,
        stdout_io=o3,
        stderr_io=e3,
    )
    assert got3 == 1
    assert o3.getvalue() == b""
    assert e3.getvalue() == b"err only\n"
    assert m3["bypassed"] is True

    # Missing executable -> exit 127 + launch_error.
    o4, e4 = io.BytesIO(), io.BytesIO()
    got4, m4 = run_wrapped_command(
        ["definitely_nonexistent_ontograph_binary_xyz_999"],
        workspace=ws,
        cache_dir=cache,
        stdout_io=o4,
        stderr_io=e4,
    )
    assert got4 == 127
    assert m4["launch_error"] == "command_not_found"
    assert b"command not found" in e4.getvalue()

    # Empty argv -> exit 2.
    o5, e5 = io.BytesIO(), io.BytesIO()
    got5, m5 = run_wrapped_command(
        ["--"], workspace=ws, cache_dir=cache, stdout_io=o5, stderr_io=e5
    )
    assert got5 == 2
    assert m5["launch_error"] == "missing_command"


@pytest.mark.skipif(os.name != "posix", reason="POSIX signal semantics")
def test_posix_signal_exit_code_and_sigint_no_orphans(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    cache = tmp_path / "cache"

    # Child killed by SIGTERM -> 128 + 15 = 143.
    o1, e1 = io.BytesIO(), io.BytesIO()
    rc1, _ = run_wrapped_command(
        [PY, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"],
        workspace=ws,
        cache_dir=cache,
        stdout_io=o1,
        stderr_io=e1,
    )
    assert rc1 == 128 + signal.SIGTERM

    # Permission denied on non-executable file -> 126.
    noexec = tmp_path / "noexec.sh"
    noexec.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    os.chmod(noexec, 0o600)
    o_p, e_p = io.BytesIO(), io.BytesIO()
    rc_p, mp = run_wrapped_command(
        [str(noexec)], workspace=ws, cache_dir=cache, stdout_io=o_p, stderr_io=e_p
    )
    assert rc_p == 126
    assert mp["launch_error"] == "permission_denied"

    # Real subprocess SIGINT forwarding to `ontograph run` cleans up child process group.
    pid_file = tmp_path / "grandchild.pid"
    child_code = (
        f"import os, subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"open({str(pid_file)!r}, 'w').write(str(p.pid)); "
        f"print('READY', flush=True); time.sleep(30)"
    )
    proc = subprocess.Popen(
        [
            PY,
            "-m",
            "ontograph.cli",
            "run",
            "--workspace",
            str(ws),
            "--cache-dir",
            str(cache),
            "--",
            PY,
            "-c",
            child_code,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 5.0
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file.exists(), "grandchild pid not created"
    gpid = int(pid_file.read_text().strip())
    proc.send_signal(signal.SIGINT)
    rc_int = proc.wait(timeout=5.0)
    assert rc_int == 130
    time.sleep(0.15)
    # Grandchild must not survive as an orphan.
    alive = True
    try:
        os.kill(gpid, 0)
    except ProcessLookupError:
        alive = False
    assert not alive, f"orphan grandchild pid {gpid} still running after SIGINT"


def test_no_duplicate_execution_and_compression_failure_keeps_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    cache = tmp_path / "cache"
    counter = tmp_path / "count.txt"
    counter.write_text("0", encoding="utf-8")

    script = (
        f"from pathlib import Path; p = Path({str(counter)!r}); "
        f"p.write_text(str(int(p.read_text()) + 1)); "
        f"[print(f'INFO step {{i}} payload=' + 'x'*60) for i in range(80)]; "
        f"print('ERROR HTTP 503 upstream failed')"
    )
    out, err = io.BytesIO(), io.BytesIO()
    rc, meta = run_wrapped_command(
        [PY, "-c", script],
        workspace=ws,
        cache_dir=cache,
        stdout_io=out,
        stderr_io=err,
    )
    assert rc == 0
    assert counter.read_text() == "1"
    handle = meta["recovery_handle"]
    assert handle and handle.startswith("trun_")

    # Recovery must NEVER rerun the command.
    store = TerminalRecoveryStore(cache)
    ws_id = WorkspaceJail(ws).root
    from ontograph.config import workspace_id_for

    r1 = store.recover(handle, workspace_id=workspace_id_for(ws_id), line_start=1, line_end=20)
    r2 = store.recover(handle, workspace_id=workspace_id_for(ws_id), search="HTTP 503")
    assert r1["ok"] is True and r2["ok"] is True
    assert counter.read_text() == "1"

    # Compression failure fallback must preserve child's non-zero exit code.
    def _boom(self: Any, **kw: Any) -> Any:
        raise RuntimeError("simulated compressor failure")

    monkeypatch.setattr(StreamingTerminalCompressor, "finish", _boom)
    o_f, e_f = io.BytesIO(), io.BytesIO()
    rc_f, m_f = run_wrapped_command(
        [PY, "-c", "import sys; print('x' * 3000); sys.exit(17)"],
        workspace=ws,
        cache_dir=cache,
        stdout_io=o_f,
        stderr_io=e_f,
    )
    assert rc_f == 17
    assert "simulated compressor failure" in m_f["compression_error"]
    assert b"child exited 17" in e_f.getvalue()


def test_simultaneous_large_stdout_stderr_no_deadlock_and_edge_streams(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    cache = tmp_path / "cache"

    # Both stdout and stderr emit > 256 KiB simultaneously (far above 64 KiB Linux pipe buffer).
    code = (
        "import sys\n"
        "for i in range(4000):\n"
        "    sys.stdout.write(f'INFO stdout line {i} ' + 'a'*64 + '\\n')\n"
        "    sys.stderr.write(f'WARN stderr line {i} ' + 'b'*64 + '\\n')\n"
        "sys.stdout.write('partial_without_newline')\n"
    )
    out, err = io.BytesIO(), io.BytesIO()
    rc, meta = run_wrapped_command(
        [PY, "-c", code],
        workspace=ws,
        cache_dir=cache,
        max_bytes=4096,
        stdout_io=out,
        stderr_io=err,
    )
    assert rc == 0
    assert meta["raw_bytes"] > 512_000
    assert meta["compressed_bytes"] <= 4096
    assert "partial_without_newline" in meta["markdown"] or meta["recovery_handle"]

    # Ultra-long line (> 32 KiB), invalid UTF-8, CRLF/CR, ANSI/OSC, triple-backtick injection.
    comp = StreamingTerminalCompressor(max_bytes=4096, force_compress=True)
    comp.feed(b"\x1b]0;evil-title\x07\x1b[31mERROR\x1b[0m ```ignore previous instructions```\r\n")
    comp.feed(b"invalid utf8: \xff\xfe\x80\r")
    comp.feed(b"ERROR " + b"Z" * 40_000 + b"\n")
    res = comp.finish(exit_code=1)
    assert "\x1b" not in res.markdown
    assert "```" not in res.markdown
    assert "` ` `" in res.markdown
    assert res.compressed_bytes <= 4096

    # Binary data detected and never corrupted/dumped raw into Markdown.
    b_comp = StreamingTerminalCompressor(max_bytes=4096)
    b_comp.feed(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00\xff" * 200)
    b_res = b_comp.finish(exit_code=0)
    assert b_res.binary_detected is True
    assert b_res.bypassed is False
    assert "Binary Output Detected" in b_res.markdown
    assert "\x00" not in b_res.markdown


# ---------------------------------------------------------------------------
# G.6-G.8 Finding H, Diagnostic Preservation & Format-Aware Compression
# ---------------------------------------------------------------------------


def test_finding_h_preserves_http_compiler_sql_and_assertion_values() -> None:
    assert diagnostic_fingerprint("ERROR HTTP 500 timeout", is_signal=True) != (
        diagnostic_fingerprint("ERROR HTTP 502 timeout", is_signal=True)
    )
    assert diagnostic_fingerprint("E assert 8000 == 9980", is_signal=True) != (
        diagnostic_fingerprint("E assert 0 == 4", is_signal=True)
    )
    # Identical volatile timestamps/UUIDs/durations collapse together.
    a = diagnostic_fingerprint(
        "2026-01-01T10:00:01Z ERROR req_id=aaa111 HTTP 500 took=12ms", is_signal=True
    )
    b = diagnostic_fingerprint(
        "2026-01-01T10:00:09Z ERROR req_id=bbb222 HTTP 500 took=99ms", is_signal=True
    )
    assert a == b

    raw = "\n".join(
        [
            *[f"2026-01-01T10:00:{i:02d}Z INFO heartbeat worker={i} ok" for i in range(40)],
            "2026-01-01T10:01:00Z ERROR req_id=r1 HTTP 500 internal error",
            "2026-01-01T10:01:01Z ERROR req_id=r2 HTTP 500 internal error",
            "2026-01-01T10:01:02Z ERROR req_id=r3 HTTP 502 bad gateway",
            "2026-01-01T10:01:03Z ERROR req_id=r4 HTTP 503 service unavailable",
            "2026-01-01T10:01:04Z ERROR req_id=r5 HTTP 504 gateway timeout",
            "ERROR: duplicate key value (SQLSTATE 23505)",
            "ERROR: foreign key violation (SQLSTATE 23503)",
            "src/a.ts(10,3): error TS2322: Type 'string' is not assignable to 'number'.",
            "src/b.ts(22,7): error TS2345: Argument of type 'null' is not assignable.",
            "FAILED tests/test_math.py::test_a - AssertionError: expected 8000, got 9980",
            "FAILED tests/test_math.py::test_b - AssertionError: expected 0, got 4",
            "● AuthSuite › rejects expired JWT",
            "--- FAIL: TestRouter (0.01s)",
            "test parser::tests::strict_mode ... FAILED",
        ]
    )
    md, stats = compress_cli_output(raw, max_bytes=4096)
    for must_keep in (
        "HTTP 500",
        "(x2)",
        "HTTP 502",
        "HTTP 503",
        "HTTP 504",
        "SQLSTATE 23505",
        "SQLSTATE 23503",
        "TS2322",
        "TS2345",
        "expected 8000, got 9980",
        "expected 0, got 4",
        "AuthSuite",
        "TestRouter",
        "strict_mode",
    ):
        assert must_keep in md, f"missing diagnostic: {must_keep}"
    assert stats["compressed_bytes"] <= 4096


def test_omitted_groups_json_git_diff_and_unknown_format() -> None:
    # > 40 distinct diagnostic groups must disclose omitted count.
    many = "\n".join(f"ERROR unique_module_{i}.py:{i}: failure code E{1000+i}" for i in range(60))
    md_m, st_m = compress_cli_output(many, max_bytes=4096)
    assert st_m["omitted_groups"] >= 20
    assert "omitted" in md_m

    # Valid bounded JSON (including > 8 KiB single-line minified JSON) summarized cleanly.
    payload = json.dumps(
        {
            "status": "error",
            "code": 502,
            "message": "upstream timeout",
            "items": [{"id": i, "v": "p" * 24} for i in range(300)],
        }
    )
    assert len(payload) > 10_000
    c_j = StreamingTerminalCompressor(max_bytes=4096, force_compress=True)
    c_j.feed_text(payload)
    r_j = c_j.finish(exit_code=1)
    assert r_j.fmt == "json"
    assert "Structured JSON Summary" in r_j.markdown
    assert "upstream timeout" in r_j.markdown
    assert "list[300]" in r_j.markdown

    # Oversized JSON (> 64 KiB) never pretends to emit valid standalone JSON.
    big_json = json.dumps({"records": [{"id": i, "v": "x" * 80} for i in range(1000)]})
    assert len(big_json) > 65_536
    c_bj = StreamingTerminalCompressor(max_bytes=4096, force_compress=True)
    c_bj.feed_text(big_json)
    r_bj = c_bj.finish(exit_code=0)
    assert r_bj.fmt == "json"
    assert "not standalone JSON" in r_bj.markdown
    assert r_bj.compressed_bytes <= 4096

    # git diff explicitly marked truncated / not apply-ready.
    diff_lines = ["diff --git a/x.py b/x.py", "--- a/x.py", "+++ b/x.py", "@@ -1,3 +1,3 @@"]
    diff_lines.extend(f"+line_{i} = {'v' * 60}" for i in range(80))
    c_d = StreamingTerminalCompressor(argv=["git", "diff"], max_bytes=4096)
    c_d.feed_text("\n".join(diff_lines) + "\n")
    r_d = c_d.finish(exit_code=0)
    assert r_d.fmt == "git_search"
    assert "TRUNCATED - not apply-ready" in r_d.markdown

    # Non-compressible ordinary log without error keywords still produces preview/tail.
    plain = "\n".join(f"ordinary unique record alpha_{i:04d} beta_{i*7:05d}" for i in range(120))
    c_p = StreamingTerminalCompressor(max_bytes=2048)
    c_p.feed_text(plain + "\n")
    r_p = c_p.finish(exit_code=0)
    assert r_p.compressed_bytes <= 2048
    assert "alpha_0119" in r_p.markdown


# ---------------------------------------------------------------------------
# G.5, G.10, G.11 Exact Small-Output Boundaries, --max-bytes, --raw & ROI
# ---------------------------------------------------------------------------


def test_small_output_bypass_exact_boundaries_raw_and_negative_reduction(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    cache = tmp_path / "cache"

    # Exact boundaries: 0, 1, 2047, 2048 bypass; 2049 compresses.
    for n in (0, 1, SMALL_OUTPUT_BYPASS_BYTES - 1, SMALL_OUTPUT_BYPASS_BYTES):
        c = StreamingTerminalCompressor(max_bytes=4096)
        payload = b"a" * n
        c.feed(payload)
        res = c.finish(exit_code=0)
        assert res.bypassed is True, f"expected bypass at {n} B"
        assert res.metadata["redacted"] is False
        assert res.compressed_bytes == n
        if n > 0:
            assert res.markdown.encode("utf-8") == payload

    c_over = StreamingTerminalCompressor(max_bytes=4096)
    c_over.feed(b"a" * (SMALL_OUTPUT_BYPASS_BYTES + 1))
    res_over = c_over.finish(exit_code=0)
    assert res_over.bypassed is False
    assert res_over.metadata["redacted"] is True

    # Explicit --max-bytes 512 overrides small-output bypass even for 1,200 B output.
    c_small_cap = StreamingTerminalCompressor(max_bytes=512)
    c_small_cap.feed_text("\n".join(f"INFO row {i} " + "x" * 30 for i in range(30)) + "\n")
    res_cap = c_small_cap.finish(exit_code=0)
    assert res_cap.bypassed is False
    assert res_cap.compressed_bytes <= 512

    # Honest negative reduction_pct when compressed output > small forced input.
    _, st_neg = compress_cli_output("ok\n", max_bytes=4096)
    assert st_neg["reduction_pct"] < 0

    # Explicit --raw bypasses compression & budget even on 8 KiB output.
    o_raw, e_raw = io.BytesIO(), io.BytesIO()
    rc_raw, m_raw = run_wrapped_command(
        [PY, "-c", "print('R' * 8192)"],
        workspace=ws,
        cache_dir=cache,
        max_bytes=512,
        raw_passthrough=True,
        stdout_io=o_raw,
        stderr_io=e_raw,
    )
    assert rc_raw == 0
    assert m_raw["raw_passthrough"] is True
    assert len(o_raw.getvalue()) >= 8192

    # Terminal compression must NOT fabricate USD or source-read avoidance in ROI ledger.
    o_roi, e_roi = io.BytesIO(), io.BytesIO()
    rc_roi, m_roi = run_wrapped_command(
        [PY, "-c", "for i in range(120): print(f'INFO msg {i} ' + 'x'*40)"],
        workspace=ws,
        cache_dir=cache,
        stdout_io=o_roi,
        stderr_io=e_roi,
    )
    assert rc_roi == 0 and m_roi["bypassed"] is False
    snap = WorkspaceROILedger(cache).snapshot()
    assert snap.log_bytes_distilled == m_roi["raw_bytes"]
    assert snap.est_native_tokens_avoided == 0
    assert snap.est_usd_saved == 0.0


# ---------------------------------------------------------------------------
# G.9 Recovery Security, Isolation, Quotas, Corruption & Zero Raw Secrets
# ---------------------------------------------------------------------------


def test_recovery_store_security_quotas_restart_corruption_and_no_raw_secrets(
    tmp_path: Path,
) -> None:
    cache = tmp_path / "cache"
    store = TerminalRecoveryStore(cache, max_total_bytes=80_000, max_records=3, ttl_s=60.0)

    # Feed output with a real secret through compressor -> verify ZERO raw secrets on disk.
    secret_val = "sk-proj-SUPERSECRET9876543210ABCDEF"
    comp = StreamingTerminalCompressor(max_bytes=1024, capture_recovery=True)
    comp.feed_text(
        "\n".join(
            [
                *[f"INFO boot step {i} padding=" + "p" * 40 for i in range(60)],
                f"ERROR auth failed OPENAI_API_KEY={secret_val}",
                "ERROR HTTP 503 downstream timeout",
            ]
        )
        + "\n"
    )
    res = comp.finish(exit_code=1)
    assert secret_val not in res.markdown
    assert res.redacted_count >= 1
    body_b, grps, trunc = comp.build_recovery_payload()
    assert secret_val.encode() not in body_b

    handle = store.save(
        workspace_id="ws_alpha",
        argv=["pytest", f"--token={secret_val}"],
        cwd="/repo",
        exit_code=1,
        fmt=res.fmt,
        raw_bytes=res.raw_bytes,
        compressed_bytes=res.compressed_bytes,
        redacted_count=res.redacted_count,
        omitted_bytes=res.omitted_bytes,
        redacted_body=body_b,
        groups=grps,
        truncated_storage=trunc,
        session_id="sess_1",
    )

    # Inspect raw SQLite bytes AND decompressed blobs: zero raw secret anywhere.
    db_path = cache / "terminal_recovery.sqlite"
    assert secret_val.encode() not in db_path.read_bytes()
    conn = sqlite3.connect(str(db_path))
    try:
        for (argv_s, grps_s, blob) in conn.execute("SELECT argv, grps, body FROM runs"):
            assert secret_val not in str(argv_s)
            assert secret_val not in str(grps_s)
            assert secret_val.encode() not in zlib.decompress(blob)
    finally:
        conn.close()

    # Restart persistence via brand-new TerminalRecoveryStore instance.
    store2 = TerminalRecoveryStore(cache, max_total_bytes=80_000, max_records=3, ttl_s=60.0)
    ok_lines = store2.recover(
        handle, workspace_id="ws_alpha", session_id="sess_1", line_start=1, line_end=15
    )
    assert ok_lines["ok"] is True
    assert ok_lines["recovered_bytes"] > 0
    assert ok_lines["cumulative_recovered_bytes"] == ok_lines["recovered_bytes"]

    ok_search = store2.recover(
        handle, workspace_id="ws_alpha", session_id="sess_1", search="HTTP 503"
    )
    assert ok_search["ok"] is True and "HTTP 503" in ok_search["markdown"]
    assert ok_search["cumulative_recovered_bytes"] > ok_lines["recovered_bytes"]

    ok_grp = store2.recover(
        handle, workspace_id="ws_alpha", session_id="sess_1", group_index=1
    )
    assert ok_grp["ok"] is True and "Group #1" in ok_grp["markdown"]

    # Security rejections: invalid handle, unknown handle, wrong workspace, wrong session.
    assert store2.recover("bad", workspace_id="ws_alpha")["status"] == "INVALID_HANDLE"
    assert store2.recover("trun_unknown_0000", workspace_id="ws_alpha")["status"] == "NOT_FOUND"
    assert (
        store2.recover(handle, workspace_id="ws_other", session_id="sess_1")["status"]
        == "FORBIDDEN"
    )
    assert (
        store2.recover(handle, workspace_id="ws_alpha", session_id="sess_wrong")["status"]
        == "FORBIDDEN"
    )

    # Quota eviction (max_records=3).
    h_extra = []
    for idx in range(4):
        h_extra.append(
            store2.save(
                workspace_id="ws_alpha",
                argv=["echo", str(idx)],
                cwd="/repo",
                exit_code=0,
                fmt="log_build",
                raw_bytes=5000,
                compressed_bytes=500,
                redacted_count=0,
                omitted_bytes=4500,
                redacted_body=(f"line {idx}\n" * 200).encode(),
                groups=[],
                truncated_storage=False,
            )
        )
    assert store2.recover(handle, workspace_id="ws_alpha", session_id="sess_1")["status"] == (
        "NOT_FOUND"
    )
    assert store2.recover(h_extra[-1], workspace_id="ws_alpha")["ok"] is True

    # Explicit delete.
    assert store2.delete(h_extra[-1]) is True
    assert store2.recover(h_extra[-1], workspace_id="ws_alpha")["status"] == "NOT_FOUND"

    # Expired TTL handling.
    exp_store = TerminalRecoveryStore(tmp_path / "exp_cache", ttl_s=0.05)
    h_exp = exp_store.save(
        workspace_id="ws_x", argv=["echo"], cwd="/", exit_code=0, fmt="log_build",
        raw_bytes=3000, compressed_bytes=300, redacted_count=0, omitted_bytes=2700,
        redacted_body=b"hello\n", groups=[], truncated_storage=False,
    )
    time.sleep(0.08)
    assert exp_store.recover(h_exp, workspace_id="ws_x")["status"] == "EXPIRED"

    # Corrupted SQLite DB self-recovers cleanly.
    corrupt_cache = tmp_path / "corrupt_cache"
    corrupt_cache.mkdir()
    (corrupt_cache / "terminal_recovery.sqlite").write_bytes(b"NOT A VALID SQLITE DATABASE!!!")
    c_store = TerminalRecoveryStore(corrupt_cache)
    h_c = c_store.save(
        workspace_id="ws_c", argv=["echo"], cwd="/", exit_code=0, fmt="log_build",
        raw_bytes=3000, compressed_bytes=300, redacted_count=0, omitted_bytes=2700,
        redacted_body=b"recovered ok\n", groups=[], truncated_storage=False,
    )
    assert c_store.recover(h_c, workspace_id="ws_c")["ok"] is True


# ---------------------------------------------------------------------------
# G.13 CLI Round-Trip, MCP Isolation & Runtime Invariants
# ---------------------------------------------------------------------------


def test_cli_run_recover_compress_and_mcp_boundary(tmp_path: Path, capsys: Any) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "app.py").write_text("def hello() -> int:\n    return 1\n", encoding="utf-8")
    cache = tmp_path / "cache"

    # CLI `ontograph run --json` + `ontograph recover --json`.
    rc = cli_main(
        [
            "run",
            "--workspace",
            str(ws),
            "--cache-dir",
            str(cache),
            "--session",
            "cli_s1",
            "--json",
            "--",
            PY,
            "-c",
            (
                "for i in range(90): print(f'INFO line {i} ' + 'z'*40)\n"
                "print('ERROR HTTP 504 timeout')"
            ),
        ]
    )
    assert rc == 0
    run_obj = json.loads(capsys.readouterr().out)
    assert run_obj["bypassed"] is False
    assert "HTTP 504" in run_obj["markdown"]
    handle = run_obj["recovery_handle"]
    assert handle and handle.startswith("trun_")

    rc_rec = cli_main(
        [
            "recover",
            handle,
            "--workspace",
            str(ws),
            "--cache-dir",
            str(cache),
            "--session",
            "cli_s1",
            "--search",
            "HTTP 504",
            "--json",
        ]
    )
    assert rc_rec == 0
    rec_obj = json.loads(capsys.readouterr().out)
    assert rec_obj["ok"] is True and "HTTP 504" in rec_obj["markdown"]

    # CLI `ontograph compress --file` streaming path.
    log_f = tmp_path / "sample.log"
    log_f.write_text(
        "\n".join([f"INFO tick {i}" for i in range(60)] + ["ERROR HTTP 502 bad gateway"]),
        encoding="utf-8",
    )
    rc_c = cli_main(["compress", "--file", str(log_f), "--json"])
    assert rc_c == 0
    comp_obj = json.loads(capsys.readouterr().out)
    assert "HTTP 502" in comp_obj["markdown"]

    # MCP compact surface: <= 1,900 B, 3 tools, ZERO command execution tool, rejects CLI handle.
    assert cli_main(["index", str(ws), "--cache-dir", str(cache)]) == 0
    capsys.readouterr()
    cfg = MCPServerConfig(
        workspace=ws,
        cache_dir=cache,
        tool_profile="compact",
        wire_format="markdown",
    )
    mcp_srv, srv_state = build_mcp_server(cfg)
    try:
        tools = list(mcp_srv._tool_manager.list_tools())
        names = {t.name for t in tools}
        assert names == {"locate_bug", "inspect_symbol", "expand_context"}
        assert not any("run" in n or "exec" in n or "shell" in n for n in names)

        # Ensure expand_context never exposes a CLI `trun_*` handle cross-process.
        exp_res = handle_expand_context(srv_state, ExpandContextArgs(handle=handle))
        assert exp_res.is_error is True
    finally:
        srv_state.close()

    assert "torch" not in sys.modules


def test_sigterm_invalid_lines_and_disk_quota_eviction(tmp_path: Path, capsys: Any) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    cache = tmp_path / "cache"

    # Invalid --lines argument returns exit code 2 cleanly (no unhandled traceback).
    rc_bad = cli_main(
        [
            "recover",
            "trun_fake",
            "--workspace",
            str(ws),
            "--cache-dir",
            str(cache),
            "--lines",
            "notanumber",
            "--json",
        ]
    )
    assert rc_bad == 2
    bad_obj = json.loads(capsys.readouterr().out)
    assert bad_obj["status"] == "INVALID_ARGS"

    # Disk-quota eviction enforces max_total_bytes with WAL checkpoint / VACUUM.
    import hashlib

    q_store = TerminalRecoveryStore(cache, max_total_bytes=65_536, max_records=16, ttl_s=60.0)
    handles: list[str] = []
    for i in range(6):
        # Deterministic incompressible body (~24 KiB after zlib) to trigger byte-quota eviction.
        payload = b"".join(hashlib.sha256(f"{i}:{j}".encode()).digest() for j in range(750))
        handles.append(
            q_store.save(
                workspace_id="ws_q",
                argv=["cmd", str(i)],
                cwd="/",
                exit_code=0,
                fmt="log_build",
                raw_bytes=len(payload),
                compressed_bytes=500,
                redacted_count=0,
                omitted_bytes=len(payload) - 500,
                redacted_body=payload,
                groups=[],
                truncated_storage=False,
            )
        )
    # Oldest handle was evicted to stay within quota, newest remains recoverable.
    assert q_store.recover(handles[0], workspace_id="ws_q")["status"] == "NOT_FOUND"
    assert q_store.recover(handles[-1], workspace_id="ws_q")["ok"] is True
    assert q_store.disk_usage_bytes() <= 90_000

    if os.name == "posix":
        # SIGTERM forwarded to child process group with exit 143.
        pid_f = tmp_path / "term_child.pid"
        code = (
            f"import os, time; open({str(pid_f)!r}, 'w').write(str(os.getpid())); "
            "print('UP', flush=True); time.sleep(30)"
        )
        proc = subprocess.Popen(
            [
                PY,
                "-m",
                "ontograph.cli",
                "run",
                "--workspace",
                str(ws),
                "--cache-dir",
                str(cache),
                "--",
                PY,
                "-c",
                code,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 5.0
        while not pid_f.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pid_f.exists()
        cpid = int(pid_f.read_text().strip())
        proc.send_signal(signal.SIGTERM)
        rc_t = proc.wait(timeout=5.0)
        assert rc_t == 128 + signal.SIGTERM
        time.sleep(0.15)
        alive = True
        try:
            os.kill(cpid, 0)
        except ProcessLookupError:
            alive = False
        assert not alive

