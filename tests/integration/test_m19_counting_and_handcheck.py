"""M19 tests: exact site reconciliation, preserved 240 queue, handcheck resume & rubric."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from eval.review_edges import (
    compute_site_counts_reconciliation,
    run_interactive_handcheck,
    score_review_queue,
)


def test_m19_site_count_reconciliation_and_conflation_guard() -> None:
    """Mutually exclusive buckets reconcile cleanly and expose legacy non-unresolved inflation."""
    ref_counts = json.loads(
        Path("reports/phase01/v1.1/reference_counts.json").read_text(encoding="utf-8")
    )
    assert ref_counts["overall"]["reconciled"] is True
    for repo in ref_counts["repositories"]:
        assert repo["reconciled"] is True
        assert (
            repo["total_raw_sites"]
            == repo["trusted_internal_sites"]
            + repo["speculative_sites"]
            + repo["ambiguous_sites"]
            + repo["external_sites"]
            + repo["unresolved_sites"]
            + repo["other_tier_sites"]
        )

    # Old JS express+mocha example: total 23,421 raw sites MUST NOT lump external/ambig/spec
    js_rec = compute_site_counts_reconciliation(
        {
            "AMBIGUOUS": 3827,
            "EXACT_BINDING": 47,
            "EXTERNAL": 4768,
            "IMPORT_BINDING": 1167,
            "INHERITED": 14,
            "LEXICAL_SCOPE": 864,
            "SPECULATIVE": 599,
            "TYPED_MEMBER": 17,
            "UNRESOLVED": 12118,
        },
        distinct_canonical_trusted_edges=12130,
    )
    assert js_rec["total_raw_sites"] == 23421
    assert js_rec["reconciled"] is True
    assert js_rec["trusted_internal_sites"] == 2109
    assert js_rec["legacy_non_unresolved_conflated"] == 11303
    assert js_rec["legacy_inflation_delta"] == 9194


def test_m19_preserved_240_blank_queue_and_manifest() -> None:
    """All 240 original blank review items remain unmutated with PENDING gate status."""
    orig = Path("reports/phase01/independent_review_queue.jsonl")
    copy_q = Path("reports/phase01/v1.1/review_queue.jsonl")
    assert orig.read_bytes() == copy_q.read_bytes()
    items = [json.loads(line) for line in copy_q.read_text(encoding="utf-8").splitlines() if line]
    assert len(items) == 240
    assert all(it.get("verdict") is None for it in items)

    summary = score_review_queue(items, strict_rubric=True)
    assert summary["gate_status"] == "PENDING_INDEPENDENT_REVIEW"
    assert summary["reviewed"] == 0
    assert summary["pending"] == 240

    manifest = json.loads(
        Path("reports/phase01/v1.1/review_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["gate_status"] == "PENDING_INDEPENDENT_REVIEW"
    assert manifest["total_primary_items"] == 240
    assert manifest["total_challenge_items"] > 0


def test_m19_interactive_resume_and_synthetic_threshold(tmp_path: Path) -> None:
    """Offline resume CLI saves per item and enforces strict rubric & gate thresholds."""
    qfile = tmp_path / "sample_q.jsonl"
    shutil.copyfile("reports/phase01/v1.1/review_queue.jsonl", qfile)
    # Trim copy to first 4 items spanning review flow
    first4 = qfile.read_text(encoding="utf-8").splitlines()[:4]
    qfile.write_text("\n".join(first4) + "\n", encoding="utf-8")

    # Session 1: adjudicate 2 items then quit
    inputs1 = iter(["c", "i", "q"])
    res1 = run_interactive_handcheck(
        qfile,
        reviewer="test_alice",
        resume=True,
        input_fn=lambda _p: next(inputs1),
        output_fn=lambda _m: None,
    )
    assert res1["reviewed"] == 2 and res1["pending"] == 2

    # Session 2: resume from item 3 without overwriting items 1-2
    inputs2 = iter(["u", "c"])
    res2 = run_interactive_handcheck(
        qfile,
        reviewer="test_bob",
        resume=True,
        input_fn=lambda _p: next(inputs2),
        output_fn=lambda _m: None,
    )
    assert res2["correct"] == 2
    assert res2["incorrect"] == 1
    assert res2["uncertain"] == 1
    assert res2["pending"] == 0
    assert res2["gate_status"] == "PENDING_INDEPENDENT_REVIEW"

    # Strict rubric rejects invalid verdict strings
    with pytest.raises(ValueError, match="Invalid verdict"):
        score_review_queue([{"review_id": "x1", "verdict": "MAYBE"}], strict_rubric=True)

    # Synthetic threshold unit checks ONLY in memory (real queue untouched)
    def _synth(n_ok: int, n_bad: int) -> list[dict[str, object]]:
        return [
            {
                "review_id": f"s-{i}",
                "language": "python",
                "relation_family": "CALLS",
                "resolver_tier": "IMPORT_BINDING",
                "verdict": "CORRECT" if i < n_ok else "INCORRECT",
            }
            for i in range(n_ok + n_bad)
        ]

    assert score_review_queue(_synth(99, 0))["gate_status"] == "PENDING_INDEPENDENT_REVIEW"
    assert score_review_queue(_synth(94, 6))["gate_status"] == "FAIL"
    assert score_review_queue(_synth(95, 5))["gate_status"] == "PASS"
