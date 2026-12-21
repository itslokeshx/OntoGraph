"""Regression tests for Phase 3B Step 4 query compaction and deterministic offline mode."""

from __future__ import annotations

import concurrent.futures
from pathlib import Path

import numpy as np

from ontograph.api import IndexPolicy, SyncOptions, sync
from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
from ontograph.retrieval.query_compaction import MAX_QUERY_TEXT_CHARS, compact_query_text
from ontograph.retrieval.service import RetrievalService


def _make_repo(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / name
    cache = tmp_path / f"{name}_cache"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, txt in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    sync(repo, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cache))
    return repo, cache


def test_query_compaction_noop_under_limit() -> None:
    short = "TypeError: cannot read property 'id' of undefined in checkout.ts"
    res = compact_query_text(short)
    assert res.was_compacted is False
    assert res.text == short
    assert res.original_sha256 == res.compacted_sha256
    assert res.omitted_lines == 0


def test_query_compaction_preserves_head_tail_errors_frames_and_dedups_logs() -> None:
    head = (
        "# Checkout fails on retry\n"
        "## Expected behavior\n"
        "Payment completes cleanly via `processCharge()`.\n"
        "## Actual behavior\n"
        "Throws `ValueError: invalid invoice currency` after repeated retries.\n"
    )
    noisy_logs = "".join(
        f"2026-12-21T10:00:{i % 60:02d}Z INFO heartbeat worker_id=123456 status=ok\n"
        for i in range(400)
    )
    middle_trace = (
        "Traceback (most recent call last):\n"
        '  File "src/payments/charge.py", line 42, in processCharge\n'
        "    raise ValueError('bad currency')\n"
        "ValueError: bad currency\n"
    )
    filler = "".join(
        f"plain filler line number {i} without diagnostic signal\n" for i in range(400)
    )
    tail = (
        "## Final conclusion\n"
        "Reproduces reliably on staging after commit abcdef1234 in src/api/checkout.ts:88.\n"
    )
    raw = head + noisy_logs + middle_trace + filler + tail
    assert len(raw) > MAX_QUERY_TEXT_CHARS

    r1 = compact_query_text(raw)
    r2 = compact_query_text(raw)
    assert r1 == r2  # Strictly deterministic
    assert r1.was_compacted is True
    assert len(r1.text) <= MAX_QUERY_TEXT_CHARS
    assert r1.deduped_lines > 0
    assert "Checkout fails on retry" in r1.text
    assert "Expected behavior" in r1.text
    assert "Actual behavior" in r1.text
    assert "src/payments/charge.py" in r1.text
    assert "ValueError: bad currency" in r1.text
    assert "Final conclusion" in r1.text
    assert "src/api/checkout.ts:88" in r1.text
    assert r1.preserved_error_lines > 0
    assert r1.preserved_frame_lines > 0
    assert r1.preserved_file_ref_lines > 0


def test_query_compaction_handles_single_giant_line() -> None:
    giant = "ERROR_HEAD_" + ("x" * 50_000) + "_TAIL_SENTINEL"
    res = compact_query_text(giant)
    assert res.was_compacted is True
    assert len(res.text) <= MAX_QUERY_TEXT_CHARS
    assert res.text.startswith("ERROR_HEAD_")
    assert res.text.endswith("_TAIL_SENTINEL")


def test_deterministic_offline_matches_non_degraded_prod_and_ignores_tight_deadline(
    tmp_path: Path,
) -> None:
    files: dict[str, str] = {
        f"src/mod_{i:02d}.py": (
            f"from src.mod_{(i + 1) % 30:02d} import fn_{(i + 1) % 30:02d}\n"
            f"def fn_{i:02d}(x):\n"
            f"    # shared token billing retry\n"
            f"    return x + {i}\n"
        )
        for i in range(30)
    }
    repo, cache = _make_repo(tmp_path, "det_offline", files)
    svc = RetrievalService()

    # Production with comfortable deadline completes without deadline degradation.
    prod_req = RetrievalRequest(
        workspace_root=str(repo),
        cache_dir=str(cache),
        query_text="billing retry fn_05",
        profile=RetrievalProfile.DEFAULT,
        emit_receipt=True,
        deadline_ms=10_000.0,
    )
    r_prod, _, b_prod = svc.retrieve(
        prod_req,
        emit_projection=True,
        emit_features=True,
        include_reverse_edges=True,
        deterministic_offline=False,
    )
    assert "graph_deadline_truncated" not in r_prod.degraded_reasons

    # Offline mode with intentionally tiny deadline_ms=1.0 must NOT truncate or diverge!
    tiny_req = RetrievalRequest(
        workspace_root=str(repo),
        cache_dir=str(cache),
        query_text="billing retry fn_05",
        profile=RetrievalProfile.DEFAULT,
        emit_receipt=True,
        deadline_ms=1.0,
    )
    r_off, _, b_off = svc.retrieve(
        tiny_req,
        emit_projection=True,
        emit_features=True,
        include_reverse_edges=True,
        deterministic_offline=True,
    )
    assert "graph_deadline_truncated" not in r_off.degraded_reasons
    assert r_off.status == r_prod.status
    assert [c.path for c in r_off.full_pool] == [c.path for c in r_prod.full_pool]
    assert b_prod is not None and b_off is not None
    assert np.array_equal(b_off["features"], b_prod["features"])
    assert b_off["projection"] == b_prod["projection"]

    # Production with tiny deadline_ms=0.001 still enforces deadline safeguard.
    fast_prod_req = RetrievalRequest(
        workspace_root=str(repo),
        cache_dir=str(cache),
        query_text="billing retry fn_05",
        profile=RetrievalProfile.DEFAULT,
        deadline_ms=0.001,
    )
    r_exp, _, _ = svc.retrieve(fast_prod_req, deterministic_offline=False)
    assert r_exp.status.value == "DEADLINE_EXCEEDED"

    # Concurrent CPU load reproducibility check across 6 threads.
    def _run_once(_idx: int) -> tuple[list[str], bytes, object]:
        rr, _, bb = svc.retrieve(
            tiny_req,
            emit_projection=True,
            emit_features=True,
            include_reverse_edges=True,
            deterministic_offline=True,
        )
        assert bb is not None
        return [c.path for c in rr.full_pool], bb["features"].tobytes(), bb["projection"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        outs = list(pool.map(_run_once, range(6)))
    ref = outs[0]
    for item in outs[1:]:
        assert item == ref
