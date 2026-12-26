"""Phase J validation tests: J.2 preflight hardening, J.3 honest 3-category ROI accounting,
J.4/J.5 manifest integrity, and J.10 Tokens-per-Solved-Task metric correctness.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from ontograph.config import workspace_id_for
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.intelligence.adapters import _handle_session_event, handle_hook_stdin
from ontograph.intelligence.session_ledger import (
    SharedSessionLedger,
    resolve_session_identity,
)
from ontograph.intelligence.terminal import TerminalRecoveryStore, run_wrapped_command
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    ExpandContextArgs,
    FindSymbolArgs,
    LocateBugArgs,
    TaskContextArgs,
    TraceDependenciesArgs,
    handle_compress_output,
    handle_expand_context,
    handle_find_symbol,
    handle_get_task_context,
    handle_locate_bug,
    handle_trace_dependencies,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.roi import (
    TOKEN_ESTIMATOR_ID,
    WorkspaceROILedger,
    format_roi_markdown,
    normalize_provider_usage,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_mini_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "billing.py").write_text(
        "def compute_tax_cents(amount: int, bps: int) -> int:\n"
        "    return (amount * bps) // 10000\n\n"
        "def apply_discount(subtotal: int, pct: int) -> int:\n"
        "    return (subtotal * min(pct, 80)) // 100\n",
        encoding="utf-8",
    )
    (root / "checkout.py").write_text(
        "from billing import compute_tax_cents, apply_discount\n\n"
        "def finalize_order(items: list[int], pct: int = 0) -> int:\n"
        "    sub = sum(items)\n"
        "    disc = apply_discount(sub, pct)\n"
        "    return sub - disc + compute_tax_cents(sub - disc, 750)\n",
        encoding="utf-8",
    )
    return root


def test_j2_trusted_session_guard_and_wal_disk_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _make_mini_repo(tmp_path / "repo")
    cdir = tmp_path / "cache"
    ws_id = workspace_id_for(ws)
    monkeypatch.setenv("ONTOGRAPH_CACHE_DIR", str(cdir))

    # Unsupported/untrusted client MUST NOT be granted trusted cross-surface session sharing
    # purely because its session_id string matches regex syntax!
    out_gen = handle_hook_stdin(
        "generic",
        json.dumps(
            {
                "event": "compaction",
                "workspace": str(ws),
                "session_id": "ses_looks_valid_12345",
            }
        ),
    )
    assert out_gen == {}
    out1 = _handle_session_event(
        "generic",
        {
            "event": "compaction",
            "workspace": str(ws),
            "session_id": "ses_looks_valid_12345",
        },
    )
    assert out1["reason"] == "untrusted_session"

    out2 = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "compaction",
                "workspace": str(ws),
                "session_id": "ses_looks_valid_12345",
                "untrusted_session": True,
            }
        ),
    )
    assert out2["reason"] == "untrusted_session"

    # Trusted host (opencode) with valid session_id succeeds cleanly.
    out3 = handle_hook_stdin(
        "opencode",
        json.dumps(
            {
                "event": "compaction",
                "workspace": str(ws),
                "session_id": "ses_real_opencode_01",
            }
        ),
    )
    assert out3["epoch"] == 2

    # Disk usage accounting includes main DB + WAL + SHM files.
    ledger = SharedSessionLedger(cdir)
    ident = resolve_session_identity(
        workspace_id=ws_id,
        host_app="opencode",
        host_session_id="ses_wal_test_01",
        trusted_source=True,
    )
    ledger.record_source_delivery(
        ident,
        rel_path="billing.py",
        content_sha256="a" * 64,
        snapshot_gen=1,
        line_start=1,
        line_end=5,
        lines=["a", "b", "c", "d", "e"],
        repr_kind="complete_original",
        complete=True,
        redacted=False,
        delivery_state="confirmed_model_visible",
        surface="mcp",
        host_call_id="c1",
    )
    wal_sum = sum(
        Path(str(ledger.db_path) + suf).stat().st_size
        for suf in ("", "-wal", "-shm")
        if Path(str(ledger.db_path) + suf).exists()
    )
    assert ledger.disk_usage_bytes() == wal_sum and wal_sum > 0


def test_j3_honest_three_category_roi_and_no_hypothetical_inflation(tmp_path: Path) -> None:
    ws = _make_mini_repo(tmp_path / "repo")
    cdir = tmp_path / "cache"
    sync_workspace(ws, options=SyncOptions(cache_dir=cdir))

    cfg = MCPServerConfig(
        workspace=ws,
        cache_dir=cdir,
        tool_profile="compact",
        wire_format="markdown",
        auto_index=False,
        live_sync=False,
    )
    state = MCPAppState(cfg)
    try:
        handle_locate_bug(state, LocateBugArgs(query="finalize_order"), session_scope="s1")
        handle_find_symbol(state, FindSymbolArgs(symbol="compute_tax_cents"), session_scope="s1")
        handle_get_task_context(state, TaskContextArgs(query="fix checkout"), session_scope="s1")
        handle_trace_dependencies(
            state, TraceDependenciesArgs(target="finalize_order"), session_scope="s1"
        )
        handle_expand_context(state, ExpandContextArgs(handle="nonexistent"), session_scope="s1")
        # Inline user-supplied log MUST NOT inflate bytes_removed!
        noisy = "\n".join(f"INFO line {i} ok" for i in range(120)) + "\nERROR boom 500\n"
        handle_compress_output(state, noisy)

        snap = state.roi.snapshot()
        doc = snap.to_dict()
        # Zero hypothetical `candidates * 4096` or fake `$` pricing!
        assert snap.calls_total >= 5
        assert snap.est_native_tokens_avoided == 0
        assert snap.est_usd_saved == 0.0
        assert snap.bytes_removed == 0
        assert snap.log_bytes_distilled >= len(noisy.encode("utf-8"))

        # Three distinct categories present in JSON and Markdown!
        assert set(doc["observed_local"]) >= {
            "calls_total",
            "original_output_bytes",
            "bytes_delivered",
            "bytes_removed",
            "source_spans_omitted",
            "duplicate_evidence_avoided",
            "terminal_bytes_compressed",
            "recovery_bytes_delivered",
        }
        assert doc["estimated_tokens"]["approximate"] is True
        assert doc["estimated_tokens"]["estimator"] == TOKEN_ESTIMATOR_ID
        assert doc["provider_reported"]["available"] is False
        assert doc["provider_reported"]["status"] == "unavailable"
        assert doc["provider_reported"]["fresh_input_tokens"] is None
        assert doc["provider_reported"]["cost_usd"] is None

        md = format_roi_markdown(snap)
        assert "## Observed Local Data" in md
        assert "## Estimated Tokens (Approximate)" in md
        assert "## Provider-Reported Usage" in md
        assert "unavailable" in md.lower()
        assert "$" not in md
    finally:
        state.close()

    # Terminal wrapper + recovery records actual observed compressed & recovery bytes.
    import io
    import sys

    out_io, err_io = io.BytesIO(), io.BytesIO()
    rc, meta = run_wrapped_command(
        [sys.executable, "-c", "for i in range(150): print(f'PASSED test_{i} ' + 'x'*40)"],
        workspace=ws,
        cache_dir=cdir,
        stdout_io=out_io,
        stderr_io=err_io,
        session_id="ses_term_j3",
    )
    assert rc == 0 and meta["bypassed"] is False and meta["recovery_handle"]
    rec = TerminalRecoveryStore(cdir).recover(
        str(meta["recovery_handle"]),
        workspace_id=workspace_id_for(ws),
        session_id="ses_term_j3",
        line_start=1,
        line_end=5,
    )
    assert rec["ok"] is True
    snap2 = WorkspaceROILedger(cdir).snapshot()
    assert snap2.terminal_bytes_compressed == meta["raw_bytes"]
    assert snap2.bytes_removed > 0
    assert snap2.recovery_bytes_delivered == rec["recovered_bytes"]
    assert snap2.est_usd_saved == 0.0


def test_j3_provider_usage_normalization_and_no_double_counting() -> None:
    # 1. OpenCode / Anthropic semantics: cached tokens EXCLUDED from `input`.
    u_oc = normalize_provider_usage(
        {"input": 1867, "output": 4, "reasoning": 20, "cache": {"read": 6144, "write": 0}},
        semantics="cached_excluded_from_input",
    )
    assert u_oc["available"] is True
    assert u_oc["fresh_input_tokens"] == 1867
    assert u_oc["cache_read_tokens"] == 6144
    assert u_oc["total_input_tokens"] == 8011
    assert u_oc["total_tokens"] == 8035

    # 2. OpenAI / Gemini semantics: cached tokens INCLUDED inside `prompt_tokens`.
    u_oai = normalize_provider_usage(
        {"prompt_tokens": 8000, "cached_tokens": 6000, "completion_tokens": 200},
        semantics="cached_included_in_input",
    )
    assert u_oai["available"] is True
    assert u_oai["total_input_tokens"] == 8000
    assert u_oai["fresh_input_tokens"] == 2000
    assert u_oai["cache_read_tokens"] == 6000
    assert u_oai["total_tokens"] == 8200

    # 3. Mock provider MUST be reported unavailable, never real usage!
    u_mock = normalize_provider_usage(
        {"input": 500, "output": 50},
        is_mock_provider=True,
    )
    assert u_mock["available"] is False
    assert u_mock["status"] == "unavailable"
    assert u_mock["fresh_input_tokens"] is None
    assert u_mock["total_input_tokens"] is None


def test_j4_j5_j10_manifest_integrity_and_tokens_per_solved_task() -> None:
    manifest_path = REPO_ROOT / "benchmarks" / "phase_j_manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["frozen_before_stage4"] is True
    assert manifest["provider_policy"]["discard_failed_runs"] is False
    assert manifest["provider_policy"]["historical_masking_default"] is False
    assert len(manifest["live_tasks"]) == 8

    cats = {t["category"][0] for t in manifest["live_tasks"]}
    assert cats == {"A", "B", "C", "D", "E", "F", "G", "H"}

    # Verify J.10 primary metric formula includes failed runs in numerator & undefined at 0 solved.
    def tokens_per_solved_task(runs: list[dict[str, object]]) -> float | None:
        solved = sum(1 for r in runs if r["solved"])
        if solved == 0:
            return None
        total = sum(int(r["total_tokens"]) for r in runs)  # type: ignore[call-overload]
        return total / solved

    assert tokens_per_solved_task([{"solved": False, "total_tokens": 5000}]) is None
    res = tokens_per_solved_task(
        [
            {"solved": True, "total_tokens": 10_000},
            {"solved": False, "total_tokens": 20_000},
            {"solved": True, "total_tokens": 12_000},
        ]
    )
    assert res is not None and math.isclose(res, 21_000.0)
