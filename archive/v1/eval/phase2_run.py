"""Resumable baseline comparisons. Keep all generated artifacts outside checkouts."""

import argparse
from contextlib import ExitStack
from dataclasses import replace
from itertools import groupby
import json
import os
from pathlib import Path
import re
import shutil
import resource
import sqlite3
import subprocess
import tempfile
import time

from engine.ego import build_ego
from engine.features import MiniLM, synchronize, sidecar
from engine.ranker import RepoContext, rank
from eval.phase2_audit import audit_graph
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


def run_one(work, manifests, entry, encoder, configurations, scratch, retained):
    iid = entry["id"]
    inputs = verified(manifests / "inputs" / (iid + ".json"), entry["input_sha"])
    name, commit = inputs["repo"], inputs["base"]
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", name) or not re.fullmatch(
        r"[0-9a-f]{40}", commit
    ):
        raise ValueError("Invalid upstream identity")
    project = scratch / "repos" / name.replace("/", "__")
    project.parent.mkdir(exist_ok=True)
    if not project.exists():
        git(
            project.parent,
            "clone",
            "--quiet",
            "--no-checkout",
            "--filter=blob:none",
            "--no-tags",
            "https://github.com/" + name,
            project.name,
        )
    try:
        git(project, "cat-file", "-e", commit + "^{commit}")
    except subprocess.CalledProcessError:
        git(project, "fetch", "--quiet", "--no-tags", "origin", commit)
    git(project, "checkout", "--quiet", "--detach", commit)
    if git(project, "rev-parse", "HEAD") != commit or git(
        project, "status", "--porcelain", "--ignored"
    ):
        raise ValueError("Checkout differs from the benchmark pre-fix commit")
    db = scratch / (project.name + ".sqlite")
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
            if seed_k == 10 and (
                retained is None or retained == "/".join((variant, fusion, pooling))
            ):
                audit_graph(graph)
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
    p.add_argument(
        "--scratch",
        type=Path,
        help="Keep only the current repository checkout and indexes here",
    )
    p.add_argument(
        "--reserve-gib",
        type=float,
        default=1,
        help="Minimum free space before starting another case",
    )
    a = p.parse_args()
    a.work.mkdir(parents=True, exist_ok=True)
    source = (a.manifests / "manifest.jsonl").read_text()
    summary = json.loads((a.manifests / "manifest-summary.json").read_text())
    if digest(source) != summary["sha256"]:
        raise ValueError("Manifest checksum mismatch")
    retained = None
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
        retained = freeze["winner"]
    encoder = MiniLM()
    entries = select_entries(source, a.split, a.limit)
    root = Path(__file__).resolve().parents[1]
    revision = git(root, "rev-parse", "HEAD")
    implementation = digest(
        canonical(
            [
                [str(path.relative_to(root)), digest(path.read_text())]
                for folder in ("engine", "eval", "indexer", "config")
                for path in sorted((root / folder).rglob("*"))
                if path.suffix in {".py", ".json", ".toml", ".cjs", ".java"}
            ]
        )
    )
    plan = dict(
        split=a.split,
        manifest_sha=summary["sha256"],
        revision=revision,
        implementation=implementation,
        configurations=cfg,
        ids=[row["id"] for row in entries],
        freeze_sha=digest(a.freeze.read_text()) if a.freeze else None,
    )
    write(a.work / "plan.meta", plan)
    for _, batch in groupby(
        sorted(entries, key=lambda row: row["repo"]), lambda row: row["repo"]
    ):
        with ExitStack() as stack:
            scratch = a.work
            if a.scratch:
                a.scratch.mkdir(parents=True, exist_ok=True)
                scratch = Path(
                    stack.enter_context(tempfile.TemporaryDirectory(dir=a.scratch))
                )
            for row in batch:
                output = a.work / (row["id"] + ".json")
                run_key = digest(
                    canonical(
                        [
                            summary["sha256"],
                            row["id"],
                            cfg,
                            encoder.config,
                            implementation,
                            plan["freeze_sha"],
                        ]
                    )
                )
                if (
                    output.exists()
                    and json.loads(output.read_text()).get("run_key") == run_key
                ):
                    continue
                try:
                    if (
                        min(shutil.disk_usage(p).free for p in (scratch, a.work))
                        < a.reserve_gib * 2**30
                    ):
                        raise SystemExit(
                            "Insufficient free space for another case; resume with additional scratch capacity"
                        )
                    result = run_one(
                        a.work, a.manifests, row, encoder, cfg, scratch, retained
                    )
                    result.update(
                        status="complete",
                        run_key=run_key,
                        implementation=implementation,
                        freeze_sha=plan["freeze_sha"],
                    )
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                    subprocess.SubprocessError,
                    sqlite3.Error,
                ) as exc:
                    result = dict(
                        id=row["id"], split=a.split, status="failed", error=str(exc)
                    )
                write(output, result)
                print(row["id"], result["status"], result.get("error", ""), flush=True)


def select_entries(source, split, limit=None):
    entries = [r for r in map(json.loads, source.splitlines()) if r["split"] == split]
    if split in {"train", "validation"}:
        by_repo = {}
        for row in sorted(entries, key=lambda r: digest(r["id"])):
            by_repo.setdefault(row["repo"], []).append(row)
        ordered = []
        for i in range(max(map(len, by_repo.values()), default=0)):
            ordered.extend(
                by_repo[repo][i] for repo in sorted(by_repo) if i < len(by_repo[repo])
            )
        entries = ordered[: 1000 if split == "train" else 100]
    return entries[:limit]


def encoder_config():
    from engine.features import CONFIG

    return CONFIG


if __name__ == "__main__":
    main()
