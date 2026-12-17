"""Summarize paired trials and freeze a development-only configuration."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import statistics

import numpy as np

from engine.features import CONFIG
from eval.metrics import aggregate_metrics, bootstrap_ci
from eval.phase2_manifest import canonical, digest
from eval.phase2_run import VARIANTS, select_entries


def summarize(records):
    groups = defaultdict(list)
    for row in records:
        for obs in row["observations"]:
            groups[tuple(obs["config"])].append((row, obs))
    tables = {}
    for key, pairs in sorted(groups.items()):
        metrics = aggregate_metrics([o["metrics"] for _, o in pairs])
        eligible = [(r, o) for r, o in pairs if r["gold"]]
        if not eligible:
            continue
        coverage = {}
        for size in eligible[0][1]["graphs"]:
            coverage[size] = {}
            for stage in ("seeds", "before_cap", "after_cap", "equal_budget"):
                part = [o["graphs"][size][stage] for r, o in eligible]
                coverage[size][stage] = dict(
                    any=statistics.mean(float(p["any"]) for p in part),
                    all=statistics.mean(float(p["all"]) for p in part),
                    per_file=sum(p["hits"] for p in part)
                    / sum(len(r["gold"]) for r, o in eligible),
                )
        strata = {}
        for r, o in eligible:
            for group in (r["repo"], r["language"], "traceback=" + str(o["traceback"])):
                strata.setdefault(group, []).append(o["metrics"])
        tables["/".join(key)] = dict(
            **metrics,
            coverage=coverage,
            strata={k: aggregate_metrics(v) for k, v in strata.items()},
            latency_seconds=np.percentile(
                [o["latency"] for _, o in pairs], [50, 95]
            ).tolist(),
            payload_bytes=np.percentile(
                [o["bytes"] for _, o in pairs], [50, 95]
            ).tolist(),
            payload_model_tokens=np.percentile(
                [o["tokens"] for _, o in pairs], [50, 95]
            ).tolist(),
        )
    return tables


def main():
    p = argparse.ArgumentParser()
    p.add_argument("work", type=Path)
    p.add_argument("manifest_summary", type=Path)
    p.add_argument("output", type=Path)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--freeze", action="store_true")
    group.add_argument("--use-freeze", type=Path)
    p.add_argument("--split", default="development")
    args = p.parse_args()
    manifest_sha = json.loads(args.manifest_summary.read_text())["sha256"]
    source = args.manifest_summary.with_name("manifest.jsonl").read_text()
    if digest(source) != manifest_sha:
        raise ValueError("Manifest checksum mismatch")
    expected = select_entries(
        source, args.split, 20 if args.split == "development" else None
    )
    ids = [r["id"] for r in expected]
    frozen = None
    if args.use_freeze:
        frozen = json.loads(args.use_freeze.read_text())
        if (
            frozen.pop("sha256") != digest(canonical(frozen))
            or frozen["manifest_sha"] != manifest_sha
        ):
            raise ValueError("Invalid frozen development configuration")
    if not ids or (args.split != "development" and frozen is None):
        p.error("Final split reports require --use-freeze")
    configs = {tuple(row) for row in (frozen["configurations"] if frozen else VARIANTS)}
    complete = []
    failed = {}
    pending = []
    for iid in ids:
        path = args.work / (iid + ".json")
        if not path.exists():
            pending.append(iid)
            continue
        row = json.loads(path.read_text())
        if row["id"] != iid or row["split"] != args.split:
            raise ValueError(f"Invalid result identity for {iid}")
        if row["status"] == "complete":
            if frozen and row.get("freeze_sha") != digest(args.use_freeze.read_text()):
                raise ValueError(f"Frozen configuration mismatch for {iid}")
            observations = [tuple(o["config"]) for o in row["observations"]]
            if len(observations) != len(configs) or set(observations) != configs:
                raise ValueError(f"Incomplete baseline comparison for {iid}")
            complete.append(row)
        else:
            failed[iid] = row.get("error", "unknown error")
    if len({r.get("implementation") for r in complete}) > 1:
        raise ValueError("Results mix multiple benchmark implementations")
    tables = summarize(complete)
    winner = (
        frozen["winner"]
        if frozen
        else max(
            tables,
            key=lambda k: (tables[k]["recall"]["5"], tables[k]["mrr"], k),
            default=None,
        )
    )
    summary = dict(
        split=args.split,
        expected=len(ids),
        attempted=len(complete) + len(failed),
        completed=len(complete),
        unscorable=[r["id"] for r in complete if not r["gold"]],
        failed=failed,
        pending=pending,
        selected=winner,
        variants=tables,
        peak_rss_kib=max((r["peak_rss_kib"] for r in complete), default=None),
    )
    for field in ("index_seconds", "sync_seconds", "cache_bytes"):
        if complete:
            summary[field + "_p50_p95"] = np.percentile(
                [r[field] for r in complete], [50, 95]
            ).tolist()
    paired = []
    for r in complete:
        by = {"/".join(o["config"]): o for o in r["observations"]}
        if r["gold"] and winner:
            paired.append(
                by[winner]["metrics"]["recall"]["5"]
                - by["bm25/weighted/max"]["metrics"]["recall"]["5"]
            )
    if paired:
        summary["paired_recall5_delta_ci_vs_bm25"] = bootstrap_ci(paired)
    if args.split == "validation":
        summary["coverage_gate"] = (
            "BLOCKED"
            if failed or pending or winner not in tables
            else (
                "PASS"
                if tables[winner]["coverage"]["10"]["after_cap"]["any"] >= 0.70
                else "FAIL"
            )
        )
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if args.freeze:
        if args.split != "development" or failed or pending or not winner:
            raise ValueError(
                "Freeze requires the complete 20-case development smoke run"
            )
        spec = dict(
            version=1,
            model=CONFIG,
            manifest_sha=manifest_sha,
            selection="development macro Recall@5, then MRR",
            winner=winner,
            development_ids=ids,
            configurations=[list(k) for k in VARIANTS],
        )
        spec["sha256"] = digest(canonical(spec))
        (args.output / "freeze.json").write_text(json.dumps(spec, indent=2) + "\n")


if __name__ == "__main__":
    main()
