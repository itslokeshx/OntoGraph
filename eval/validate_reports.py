"""Read-only automated consistency validator for OntoGraph v1.1 evidence bundles."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

REQUIRED_V11_FILES: tuple[str, ...] = (
    "STATUS.md",
    "baseline_vs_current.md",
    "requirements_matrix.md",
    "m14_baseline_profile.json",
    "m14_churn_probe.json",
    "m15_profile.json",
    "freshness.json",
    "storage_breakdown.json",
    "reader_memory.json",
    "recovery.json",
    "full_stack_paths.json",
    "provider_validation.json",
    "partial_files.json",
    "reference_counts.json",
    "review_queue.jsonl",
    "challenge_queue.jsonl",
    "review_manifest.json",
    "timings.jsonl",
    "m20_benchmarks.json",
    "m20_real_repos.json",
    "green_gate.md",
    "known_limitations.md",
    "reproduce.md",
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_v11_bundle(
    v11_dir: Path,
    *,
    orig_queue_path: Path = Path("reports/phase01/independent_review_queue.jsonl"),
) -> dict[str, Any]:
    """Validate all v1.1 reports, JSONL receipts, queues, and equations strictly read-only."""
    errors: list[str] = []
    checks: dict[str, bool] = {}

    missing = [fn for fn in REQUIRED_V11_FILES if not (v11_dir / fn).is_file()]
    checks["required_files_present"] = len(missing) == 0
    if missing:
        errors.append(f"missing_files:{missing}")

    # Queue preservation & blank verdicts check
    q_v11 = v11_dir / "review_queue.jsonl"
    if orig_queue_path.is_file() and q_v11.is_file():
        same_bytes = _sha256_file(orig_queue_path) == _sha256_file(q_v11)
        items = [
            json.loads(line)
            for line in q_v11.read_text(encoding="utf-8").splitlines()
            if line
        ]
        all_blank = len(items) == 240 and all(it.get("verdict") is None for it in items)
        checks["queue_preserved_240_blank"] = same_bytes and all_blank
        if not (same_bytes and all_blank):
            errors.append(
                f"queue_check_failed:same_bytes={same_bytes},len={len(items)},blank={all_blank}"
            )

    # Review manifest no self-approval check
    rm_path = v11_dir / "review_manifest.json"
    if rm_path.is_file():
        rm = json.loads(rm_path.read_text(encoding="utf-8"))
        ok_rm = (
            rm.get("gate_status") == "PENDING_INDEPENDENT_REVIEW"
            and rm.get("total_primary_items") == 240
            and rm.get("reviewed") == 0
        )
        checks["review_manifest_pending"] = ok_rm
        if not ok_rm:
            errors.append(f"review_manifest_invalid:{rm.get('gate_status')}")

    # Reference counts mutually exclusive reconciliation
    rc_path = v11_dir / "reference_counts.json"
    if rc_path.is_file():
        rc = json.loads(rc_path.read_text(encoding="utf-8"))
        ok_rc = bool(rc.get("overall", {}).get("reconciled")) and all(
            bool(r.get("reconciled")) for r in rc.get("repositories", [])
        )
        checks["reference_counts_reconciled"] = ok_rc
        if not ok_rc:
            errors.append("reference_counts_unreconciled")

    # Continuous single-repo 7-hop UI->DB path integrity
    fs_path = v11_dir / "full_stack_paths.json"
    if fs_path.is_file():
        fs = json.loads(fs_path.read_text(encoding="utf-8"))
        hops = fs.get("hops", [])
        ok_hops = len(hops) == 7 and fs.get("total_indexed_files", 0) >= 100
        for i in range(len(hops)):
            if not hops[i].get("source_sha256") or len(hops[i].get("byte_span", [])) != 2:
                ok_hops = False
            if i > 0 and hops[i - 1].get("dst") != hops[i].get("src"):
                ok_hops = False
        checks["continuous_7_hop_path"] = ok_hops
        if not ok_hops:
            errors.append("full_stack_chain_broken")

    # Recovery 12-row matrix
    rec_path = v11_dir / "recovery.json"
    if rec_path.is_file():
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        rows = rec.get("matrix_rows", [])
        ok_rec = len(rows) == 12 and all(r.get("status") == "PASS" for r in rows)
        checks["recovery_12_rows_pass"] = ok_rec
        if not ok_rec:
            errors.append("recovery_matrix_incomplete")

    # Reader memory monotonicity (VmHWM >= VmRSS) & < 500 MiB
    mem_path = v11_dir / "reader_memory.json"
    if mem_path.is_file():
        mem = json.loads(mem_path.read_text(encoding="utf-8"))
        samples = mem.get("isolated_reader_5k", {}).get("samples", {})
        ok_mem = bool(samples) and all(
            int(s["vm_hwm_bytes"]) >= int(s["vm_rss_bytes"])
            and int(s["vm_hwm_bytes"]) < 500 * 1024 * 1024
            for s in samples.values()
        )
        checks["reader_memory_consistent_under_500mb"] = ok_mem
        if not ok_mem:
            errors.append("reader_memory_invariant_failed")

    # timings.jsonl parse check
    tj_path = v11_dir / "timings.jsonl"
    if tj_path.is_file():
        lines = [line for line in tj_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        ok_tj = len(lines) > 0
        for line in lines:
            obj = json.loads(line)
            if float(obj.get("wall_ms", -1)) < 0:
                ok_tj = False
        checks["timings_jsonl_valid"] = ok_tj
        if not ok_tj:
            errors.append("timings_jsonl_invalid")

    # m20_real_repos pinned SHAs & reconciliation (verify against legacy M12 actual commits too)
    rr_path = v11_dir / "m20_real_repos.json"
    if rr_path.is_file():
        rr = json.loads(rr_path.read_text(encoding="utf-8"))
        repos = rr.get("repositories", [])
        legacy_rr_path = Path("reports/phase01/real_repo_results.json")
        legacy_commits: dict[str, str] = {}
        if legacy_rr_path.is_file():
            legacy_data = json.loads(legacy_rr_path.read_text(encoding="utf-8"))
            for item in legacy_data.get("repositories", []):
                if isinstance(item, dict) and "name" in item and "commit" in item:
                    legacy_commits[str(item["name"])] = str(item["commit"])
        matched_manifest = sum(1 for r in repos if r.get("matches_pinned") is True)
        matched_legacy = (
            sum(1 for r in repos if legacy_commits.get(str(r.get("name"))) == r.get("cloned_head"))
            if legacy_commits
            else 0
        )
        mismatched = [str(r.get("name")) for r in repos if r.get("matches_pinned") is not True]
        reconciled_ok = all(
            r.get("site_reconciliation", {}).get("reconciled") is True for r in repos
        )
        # Accept either 8/8 manifest match or the single documented M12 fastapi manifest typo
        # when 8/8 cloned HEADs match the actual measured M12 real_repo_results.json commits.
        sha_ok = matched_manifest == 8 or (
            matched_manifest == 7
            and mismatched == ["fastapi"]
            and matched_legacy == 8
        )
        ok_rr = len(repos) == 8 and sha_ok and reconciled_ok
        checks["real_repos_8_reconciled_and_verified"] = ok_rr
        checks["real_repos_manifest_all_8_exact"] = matched_manifest == 8
        if not ok_rr:
            errors.append(
                f"real_repos_check_failed:matched_manifest={matched_manifest},"
                f"matched_legacy={matched_legacy},mismatched={mismatched},"
                f"reconciled={reconciled_ok}"
            )

    # No G1-G self-approval inside green_gate.md
    gg_path = v11_dir / "green_gate.md"
    if gg_path.is_file():
        txt = gg_path.read_text(encoding="utf-8")
        bad_g1g = bool(re.search(r"G1-G[^\n]*\bPASS\b", txt)) and (
            "PENDING_INDEPENDENT_REVIEW" not in txt
        )
        checks["no_g1g_self_approval"] = not bad_g1g
        if bad_g1g:
            errors.append("g1g_self_approval_detected")

    return {"valid": len(errors) == 0, "checks": checks, "errors": errors}


if __name__ == "__main__":
    import sys

    res = validate_v11_bundle(Path(sys.argv[1] if len(sys.argv) > 1 else "reports/phase01/v1.1"))
    print(json.dumps(res, indent=2))
    raise SystemExit(0 if res["valid"] else 1)
