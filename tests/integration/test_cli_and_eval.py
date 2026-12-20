"""End-to-end tests for public Python API, CLI commands, and eval audit/review modules."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from eval.audit import audit_repository
from eval.equivalence import compare_incremental_vs_fresh
from eval.review_edges import score_review_queue

import ontograph


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "ontograph", *args],
        capture_output=True,
        text=True,
        check=True,
    )


def test_cli_end_to_end_lifecycle(tmp_path: Path) -> None:
    repo = shutil.copytree(Path(__file__).parents[1] / "fixtures/full_stack_web", tmp_path / "app")
    cache = tmp_path / "cache"

    doc = json.loads(_run_cli("doctor", "--json").stdout)
    assert doc["ok"] is True
    assert doc["fts5"] is True

    idx = json.loads(_run_cli("index", str(repo), "--cache-dir", str(cache), "--json").stdout)
    assert idx["indexed_files"] >= 12
    assert idx["failed_files"] == 0
    assert idx["distinct_canonical_edges"] > 0

    stats = json.loads(_run_cli("stats", str(repo), "--cache-dir", str(cache), "--json").stdout)
    assert stats["ready"] is True
    assert stats["generation"] == 1

    srch = json.loads(
        _run_cli("search", str(repo), "submitOrder", "--cache-dir", str(cache), "--json").stdout
    )
    assert any("submit.ts" in h["path"] for h in srch["hits"])

    sym = json.loads(
        _run_cli("symbol", str(repo), "submitOrder", "--cache-dir", str(cache), "--json").stdout
    )
    assert len(sym["matches"]) == 1
    submit_id = sym["matches"][0]["node_id"]

    nbrs = json.loads(
        _run_cli(
            "neighbors", str(repo), str(submit_id), "--cache-dir", str(cache), "--json"
        ).stdout
    )
    assert any(n["relation_name"] == "HTTP_LINK" for n in nbrs["neighbors"])

    trace = json.loads(
        _run_cli(
            "trace",
            str(repo),
            str(submit_id),
            "--depth",
            "2",
            "--direction",
            "out",
            "--cache-dir",
            str(cache),
            "--json",
        ).stdout
    )
    assert any(s["hop"] == 2 and s["qualname"] == "save" for s in trace["steps"])

    aud = json.loads(
        _run_cli("audit", str(repo), "--reparse", "--cache-dir", str(cache), "--json").stdout
    )
    assert aud["valid"] is True
    assert aud["byte_recovery_pct"] == 100.0

    src_check = json.loads(
        _run_cli("verify-source", str(repo), "--cache-dir", str(cache), "--json").stdout
    )
    assert src_check["valid"] is True

    queue_file = tmp_path / "queue.jsonl"
    samp = json.loads(
        _run_cli(
            "sample-edges",
            str(repo),
            "--n",
            "10",
            "--seed",
            "7",
            "--out",
            str(queue_file),
            "--cache-dir",
            str(cache),
            "--json",
        ).stdout
    )
    assert samp["count"] >= 5
    assert all(s["verdict"] is None for s in samp["samples"])

    hc = json.loads(
        _run_cli("handcheck", str(repo), "--file", str(queue_file), "--json").stdout
    )
    assert hc["gate_status"] == "PENDING_INDEPENDENT_REVIEW"
    assert hc["reviewed"] == 0

    exported = json.loads(_run_cli("export", str(repo), "--cache-dir", str(cache)).stdout)
    assert exported["generation"] == 1
    assert len(exported["graph_topology"]) > 0


def test_python_api_and_eval_helpers(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    (repo / "b.py").write_text(
        "from a import alpha\n\ndef beta():\n    return alpha()\n", encoding="utf-8"
    )
    c_inc = tmp_path / "c_inc"
    c_fresh = tmp_path / "c_fresh"

    ontograph.sync(repo, ontograph.SyncOptions(cache_dir=c_inc))
    (repo / "c.py").write_text("def gamma():\n    return 2\n", encoding="utf-8")
    ontograph.sync(repo, ontograph.SyncOptions(cache_dir=c_inc))

    eq = compare_incremental_vs_fresh(repo, c_inc, c_fresh)
    assert eq["equivalent"] is True
    rep = audit_repository(repo, cache_dir=c_inc, reparse=True)
    assert rep["valid"] is True

    # Verify uncertain/skipped never count as correct in score_review_queue
    scored = score_review_queue(
        [
            {"verdict": "CORRECT", "language": "python", "relation_family": "CALLS"},
            {"verdict": "UNCERTAIN", "language": "python", "relation_family": "CALLS"},
            {"verdict": "SKIPPED", "language": "python", "relation_family": "CALLS"},
        ]
    )
    assert scored["reviewed"] == 1
    assert scored["uncertain"] == 1
    assert scored["skipped"] == 1
    assert scored["gate_status"] == "PENDING_INDEPENDENT_REVIEW"
