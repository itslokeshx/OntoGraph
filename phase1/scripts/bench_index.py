from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import time
from typing import Sequence

from indexer.indexer import index_repo


def _bump_write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    now = time.time_ns() + 10_000_000
    os.utime(path, ns=(now, now))


def _find_leaf_and_core(repo: Path) -> tuple[Path, Path]:
    core = repo / "pkg0" / "core_shared.py"
    py_files = sorted(
        p for p in repo.rglob("*.py") if p.name != "__init__.py" and p != core
    )
    if not py_files:
        raise RuntimeError(f"no Python files found in {repo}")
    leaf = py_files[-1]
    if not core.is_file():
        core = py_files[0]
    return leaf, core


def run_benchmark(repo: Path, runs: int = 3) -> dict[str, object]:
    full_times: list[float] = []
    noop_times: list[float] = []
    edit_times: list[float] = []
    rename_times: list[float] = []
    full_stages: list[dict[str, float]] = []
    edit_stages: list[dict[str, float]] = []
    rename_stages: list[dict[str, float]] = []
    edit_resolved_counts: list[int] = []
    rename_resolved_counts: list[int] = []
    summary_counts: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="ontograph_bench_") as tmp_str:
        tmp = Path(tmp_str)
        work = tmp / "repo"
        shutil.copytree(repo, work)
        db = tmp / "bench.db"
        leaf, core = _find_leaf_and_core(work)
        orig_leaf = leaf.read_text(encoding="utf-8")
        orig_core = core.read_text(encoding="utf-8")

        for run_idx in range(runs):
            _bump_write(leaf, orig_leaf)
            _bump_write(core, orig_core)

            t0 = time.perf_counter()
            st_full = index_repo(work, db_path=db, force=True, mine_cochange=True)
            full_times.append(time.perf_counter() - t0)
            full_stages.append(dict(st_full.timings))
            summary_counts = {
                "files": st_full.files_total,
                "functions": st_full.functions,
                "edges_total": sum(st_full.edges_by_type.values()),
                "edges_by_type": st_full.edges_by_type,
                "imports_raw": st_full.imports_raw,
                "calls_raw": st_full.calls_raw,
                "calls_resolved_by_tier": st_full.calls_resolved_by_tier,
                "ambiguous_calls": st_full.ambiguous_calls,
                "unresolved_calls": st_full.unresolved_calls,
            }

            t0 = time.perf_counter()
            st_noop = index_repo(work, db_path=db, mine_cochange=True)
            noop_times.append(time.perf_counter() - t0)
            if not st_noop.noop:
                raise RuntimeError("expected no-op re-index on unchanged repo")

            edited_leaf = orig_leaf + f"\n_BENCH_TAG = {run_idx + 100}\n"
            _bump_write(leaf, edited_leaf)
            t0 = time.perf_counter()
            st_edit = index_repo(work, db_path=db, mine_cochange=True)
            edit_times.append(time.perf_counter() - t0)
            edit_stages.append(dict(st_edit.timings))
            edit_resolved_counts.append(st_edit.files_resolved)

            if "shared_core_entry" in orig_core:
                renamed_core = orig_core.replace("shared_core_entry", f"shared_core_v{run_idx}")
            else:
                renamed_core = orig_core.replace("def ", f"def renamed_{run_idx}_", 1)
            _bump_write(core, renamed_core)
            t0 = time.perf_counter()
            st_rename = index_repo(work, db_path=db, mine_cochange=True)
            rename_times.append(time.perf_counter() - t0)
            rename_stages.append(dict(st_rename.timings))
            rename_resolved_counts.append(st_rename.files_resolved)

    def _med_stages(items: list[dict[str, float]]) -> dict[str, float]:
        keys = sorted({k for d in items for k in d})
        return {k: round(statistics.median(d.get(k, 0.0) for d in items) * 1000.0, 2) for k in keys}

    return {
        "repo": str(repo.resolve()),
        "runs": runs,
        "counts": summary_counts,
        "median_ms": {
            "full_index": round(statistics.median(full_times) * 1000.0, 2),
            "noop_reindex": round(statistics.median(noop_times) * 1000.0, 2),
            "single_file_body_edit": round(statistics.median(edit_times) * 1000.0, 2),
            "widely_called_fn_rename": round(statistics.median(rename_times) * 1000.0, 2),
        },
        "files_resolved_median": {
            "single_file_body_edit": int(statistics.median(edit_resolved_counts)),
            "widely_called_fn_rename": int(statistics.median(rename_resolved_counts)),
        },
        "stage_breakdown_ms": {
            "full_index": _med_stages(full_stages),
            "single_file_body_edit": _med_stages(edit_stages),
            "widely_called_fn_rename": _med_stages(rename_stages),
        },
    }


def _print_table(result: dict[str, object]) -> None:
    counts = result["counts"]
    med = result["median_ms"]
    stages = result["stage_breakdown_ms"]
    fres = result["files_resolved_median"]
    assert isinstance(counts, dict) and isinstance(med, dict) and isinstance(stages, dict) and isinstance(fres, dict)

    print(f"Repository: {result['repo']} (runs={result['runs']})")
    print(
        f"Graph size: files={counts['files']} functions={counts['functions']} "
        f"edges_total={counts['edges_total']}"
    )
    print(f"Edges by type: {counts['edges_by_type']}")
    print("")
    print(f"{'Scenario':32s} {'Median (ms)':>12s} {'Files resolved':>15s}")
    print("-" * 62)
    print(f"{'1. Full index (--force)':32s} {med['full_index']:12.2f} {counts['files']:15d}")
    print(f"{'2. No-op re-index':32s} {med['noop_reindex']:12.2f} {0:15d}")
    print(f"{'3. Single-file body edit':32s} {med['single_file_body_edit']:12.2f} {fres['single_file_body_edit']:15d}")
    print(f"{'4. Widely-called fn rename':32s} {med['widely_called_fn_rename']:12.2f} {fres['widely_called_fn_rename']:15d}")
    print("")
    print("Stage breakdown (median ms):")
    for label, sdict in stages.items():
        parts = " ".join(f"{k}={v:.1f}ms" for k, v in sdict.items())
        print(f"  {label}: {parts}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench_index.py")
    parser.add_argument("repo", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = run_benchmark(args.repo, runs=args.runs)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        _print_table(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
