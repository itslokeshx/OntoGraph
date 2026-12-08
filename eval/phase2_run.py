"""Resumable baseline comparisons. Keep all generated artifacts outside checkouts."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import resource
import sqlite3
import subprocess
import tempfile
import time

from engine.ego import build_ego
from engine.features import MiniLM, ontology, synchronize, sidecar
from engine.ranker import RepoContext, rank
from eval.metrics import compute_instance_metrics
from eval.phase2_manifest import canonical, digest
from indexer.indexer import index_repo

VARIANTS = [
    ("bm25", "weighted", "max"),
    ("semantic", "weighted", "max"),
    ("semantic", "weighted", "mean"),
    ("hybrid", "weighted", "max"),
    ("hybrid", "rrf", "max"),
    ("global", "weighted", "max"),
    ("personalized", "weighted", "max"),
    ("graph", "weighted", "max"),
    ("graph", "rrf", "max"),
]


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *args],
        text=True,
        timeout=900,
    ).strip()


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(data, f, sort_keys=True, separators=(",", ":"))
        tmp = f.name
    os.replace(tmp, path)


def verified(path, checksum):
    text = path.read_text()
    if digest(text) != checksum:
        raise ValueError(f"Checksum mismatch: {path}")
    return json.loads(text)


def test_path(path):
    parts = Path(path).parts
    return any(p in {"tests", "test", "__tests__"} for p in parts) or bool(
        re.search(r"(?:^test_|[._]test[._]|_test\.)", parts[-1])
    )


def run_one(work, manifests, entry, encoder, configurations):
    iid = entry["id"]
    inputs = verified(manifests / "inputs" / (iid + ".json"), entry["input_sha"])
    name, commit = inputs["repo"], inputs["base"]
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", name) or not re.fullmatch(
        r"[0-9a-f]{40}", commit
    ):
        raise ValueError("Invalid upstream identity")
    project = work / "repos" / name.replace("/", "__")
    project.parent.mkdir(exist_ok=True)
    if not project.exists():
        git(
            project.parent,
            "clone",
            "--quiet",
            "--no-checkout",
            "https://github.com/" + name,
            project.name,
        )
    git(project, "checkout", "--quiet", "--detach", commit)
    if git(project, "rev-parse", "HEAD") != commit or git(
        project, "status", "--porcelain", "--ignored"
    ):
        raise ValueError("Checkout differs from the benchmark pre-fix commit")
    db = work / (project.name + ".sqlite")
    started = time.perf_counter()
    stats = index_repo(project, db, base_commit=commit)
    index_time = time.perf_counter() - started
    started = time.perf_counter()
    updated = synchronize(db, encoder)
    sync_time = time.perf_counter() - started
    ctx = RepoContext(db, encoder)
    observations = []
    for variant, fusion, pooling in configurations:
        started = time.perf_counter()
        result = rank(
            replace(ctx, variant=variant, fusion=fusion, pooling=pooling),
            inputs["query"],
            300,
            detail="diagnostic",
        )
        latency = time.perf_counter() - started
        graphs = {}
        for seed_k in (5, 10, 15) if entry["split"] == "development" else (10,):
            graph, coverage = build_ego(db, result, seed_k=seed_k)
            if seed_k == 10:
                graph_dir = work / "graphs" / iid
                graph_dir.mkdir(parents=True, exist_ok=True)
                write(
                    graph_dir / ("-".join((variant, fusion, pooling)) + ".json"), graph
                )
            graphs[str(seed_k)] = coverage
        ranked = [r["path"] for r in result["files"]]
        compact = {
            "snapshot": result["snapshot"],
            "status": result["status"],
            "files": [
                {"path": r["path"], "score": r["score"]} for r in result["files"][:10]
            ],
        }
        wire = canonical(compact)
        observations.append(
            dict(
                config=[variant, fusion, pooling],
                ranked=ranked,
                graphs=graphs,
                traceback=result["traceback"],
                latency=latency,
                bytes=len(wire.encode()),
                tokens=len(
                    encoder.tokenizer.encode(
                        wire, add_special_tokens=False, verbose=False
                    )
                ),
            )
        )
    labels = verified(manifests / "labels" / (iid + ".json"), entry["labels_sha"])
    tracked = set(git(project, "ls-files").splitlines())
    gold = sorted(
        p
        for p in labels["paths"]
        if p in tracked and not test_path(p) and p not in labels["added"]
    )
    for obs in observations:
        obs["metrics"] = compute_instance_metrics(obs["ranked"], gold)
        for coverage in obs["graphs"].values():
            coverage["equal_budget"] = obs["ranked"][: len(coverage["after_cap"])]
            for key in ("seeds", "before_cap", "after_cap", "equal_budget"):
                candidates = coverage[key]
                hits = set(gold).intersection(candidates)
                coverage[key] = dict(
                    n=len(candidates),
                    hits=len(hits),
                    any=bool(hits),
                    all=bool(gold) and len(hits) == len(gold),
                )
    return dict(
        id=iid,
        repo=name,
        base=commit,
        split=entry["split"],
        snapshot=stats.snapshot,
        language=entry["language"],
        gold=gold,
        labels=labels,
        index_seconds=index_time,
        sync_seconds=sync_time,
        updated=updated,
        peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        source_files=stats.sources_preserved,
        cache_bytes=sidecar(db).stat().st_size,
        observations=observations,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("manifests", type=Path)
    p.add_argument("work", type=Path)
    p.add_argument(
        "--split",
        default="development",
        choices=["development", "train", "validation", "holdout", "lite"],
    )
    p.add_argument("--limit", type=int)
    p.add_argument("--freeze", type=Path)
    a = p.parse_args()
    a.work.mkdir(parents=True, exist_ok=True)
    source = (a.manifests / "manifest.jsonl").read_text()
    summary = json.loads((a.manifests / "manifest-summary.json").read_text())
    if digest(source) != summary["sha256"]:
        raise ValueError("Manifest checksum mismatch")
    cfg = VARIANTS
    if a.split != "development":
        if not a.freeze:
            p.error("Supply the development selection with --freeze")
        freeze = json.loads(a.freeze.read_text())
        if (
            freeze.pop("sha256") != digest(canonical(freeze))
            or freeze["manifest_sha"] != summary["sha256"]
            or freeze["model"] != encoder_config()
        ):
            raise ValueError("Development configuration mismatch")
        cfg = freeze["configurations"]
    encoder = MiniLM()
    entries = [r for r in map(json.loads, source.splitlines()) if r["split"] == a.split]
    if a.split in {"train", "validation"}:
        by_repo = {}
        for row in sorted(entries, key=lambda r: digest(r["id"])):
            by_repo.setdefault(row["repo"], []).append(row)
        ordered = []
        for i in range(max(map(len, by_repo.values()), default=0)):
            ordered.extend(
                by_repo[repo][i] for repo in sorted(by_repo) if i < len(by_repo[repo])
            )
        entries = ordered[: 1000 if a.split == "train" else 100]
    entries = entries[: a.limit]
    for row in entries:
        output = a.work / (row["id"] + ".json")
        run_key = digest(
            canonical(
                [
                    summary["sha256"],
                    row["id"],
                    cfg,
                    encoder.config,
                    git(Path(__file__).resolve().parents[1], "rev-parse", "HEAD"),
                ]
            )
        )
        if output.exists() and json.loads(output.read_text()).get("run_key") == run_key:
            continue
        try:
            result = run_one(a.work, a.manifests, row, encoder, cfg)
            result.update(status="complete", run_key=run_key)
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
            sqlite3.Error,
        ) as exc:
            result = dict(id=row["id"], split=a.split, status="failed", error=str(exc))
        write(output, result)
        print(row["id"], result["status"], result.get("error", ""), flush=True)


def encoder_config():
    from engine.features import CONFIG

    return CONFIG


if __name__ == "__main__":
    main()
