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
    p.add_argument("--freeze", action="store_true")
    args = p.parse_args()
    rows = [json.loads(path.read_text()) for path in sorted(args.work.glob("*.json"))]
    complete = [r for r in rows if r.get("status") == "complete"]
    tables = summarize(complete)
    args.output.mkdir(parents=True, exist_ok=True)
    summary = dict(
        completed=len(complete),
        failed=[r["id"] for r in rows if r.get("status") == "failed"],
        variants=tables,
        peak_rss_kib=max(r["peak_rss_kib"] for r in complete),
    )
    winner = max(tables, key=lambda k: (tables[k]["recall"]["5"], tables[k]["mrr"], k))
    paired = []
    for r in complete:
        by = {"/".join(o["config"]): o for o in r["observations"]}
        if r["gold"] and "bm25/weighted/max" in by:
            paired.append(
                by[winner]["metrics"]["recall"]["5"]
                - by["bm25/weighted/max"]["metrics"]["recall"]["5"]
            )
    summary["paired_recall5_delta_ci_vs_bm25"] = bootstrap_ci(paired)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if args.freeze:
        if any(r["split"] != "development" for r in rows) or summary["failed"]:
            raise ValueError("Freeze requires successful development trials")
        spec = dict(
            version=1,
            model=CONFIG,
            manifest_sha=json.loads(args.manifest_summary.read_text())["sha256"],
            selection="development macro Recall@5, then MRR",
            winner=winner,
            development_ids=[r["id"] for r in complete],
            configurations=[k.split("/") for k in tables],
        )
        spec["sha256"] = digest(canonical(spec))
        (args.output / "freeze.json").write_text(json.dumps(spec, indent=2) + "\n")


if __name__ == "__main__":
    main()
