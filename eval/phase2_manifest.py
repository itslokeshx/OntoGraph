"""Prepare pinned public benchmark inputs and keep patch-derived labels separate."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from eval.metrics import parse_gold_files_from_patch

SWE = "princeton-nlp/SWE-bench", "e48e2bd1e9fecd5bbd641e9414ac59da9f2e69f6"
LITE = "princeton-nlp/SWE-bench_Lite", "6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2"
MULTI = "ByteDance-Seed/Multi-SWE-bench", "56ff018c04a38e27ada1e9d0a6d5839a51f88f0d"
SOURCES = [
    ("lite", LITE, "data/test-00000-of-00001.parquet", "lite.parquet"),
    (
        "development",
        MULTI,
        "js/expressjs__express_dataset.jsonl",
        "expressjs__express.jsonl",
    ),
    ("development", MULTI, "js/iamkun__dayjs_dataset.jsonl", "iamkun__dayjs.jsonl"),
    ("holdout", MULTI, "cpp/fmtlib__fmt_dataset.jsonl", "fmtlib__fmt.jsonl"),
    ("holdout", MULTI, "java/google__gson_dataset.jsonl", "google__gson.jsonl"),
    ("validation", MULTI, "go/cli__cli_dataset.jsonl", "cli__cli.jsonl"),
    (
        "validation",
        MULTI,
        "js/sveltejs__svelte_dataset.jsonl",
        "sveltejs__svelte.jsonl",
    ),
    ("train", MULTI, "js/axios__axios_dataset.jsonl", "axios__axios.jsonl"),
    ("train", SWE, "data/train-00000-of-00001.parquet", "train.parquet"),
]


def digest(data):
    return sha256(data.encode()).hexdigest()


def records(path):
    if path.suffix == ".parquet":
        import pyarrow.parquet as pq

        cols = ["repo", "base_commit", "instance_id", "problem_statement", "patch"]
        for batch in pq.ParquetFile(path).iter_batches(batch_size=64, columns=cols):
            yield from batch.to_pylist()
    else:
        with path.open() as stream:
            for line in stream:
                item = json.loads(line)
                yield dict(
                    repo=item["org"] + "/" + item["repo"],
                    instance_id=item["instance_id"],
                    base_commit=item["base"]["sha"],
                    patch=item["fix_patch"],
                    problem_statement="\n".join(
                        (issue.get("title") or "") + "\n" + (issue.get("body") or "")
                        for issue in item["resolved_issues"]
                    ),
                )


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def build(cache, out, pilot):
    from huggingface_hub import hf_hub_download

    out.mkdir(parents=True, exist_ok=True)
    seen = set()
    repos = {}
    manifests = []
    skips = Counter()
    ledger = []
    pilot_ids = set(json.loads(pilot.read_text()))
    for split, (dataset, revision), filename, local in SOURCES:
        path = cache / local
        if not path.exists():
            path = Path(
                hf_hub_download(
                    dataset, filename, revision=revision, repo_type="dataset"
                )
            )
        language = filename.split("/")[0] if dataset == MULTI[0] else "python"
        for row in records(path):
            iid, repo, commit, query, patch = (
                row[k]
                for k in (
                    "instance_id",
                    "repo",
                    "base_commit",
                    "problem_statement",
                    "patch",
                )
            )
            query = query.strip()
            changes = [
                s
                for s in patch.splitlines()
                if s.startswith(("+", "-")) and not s.startswith(("+++", "---"))
            ]
            keys = (
                ("id", iid),
                ("base", repo, commit),
                ("query", digest(" ".join(query.casefold().split()))),
                ("fix", digest("\n".join(changes))),
            )
            reason = None
            if not query or not changes or not re.fullmatch("[0-9a-f]{40}", commit):
                reason = "missing_input"
            elif split != "lite" and iid in pilot_ids:
                reason = "prior_pilot"
            elif repos.get(repo, split) != split:
                reason = "repository_overlap"
            elif seen.intersection(keys):
                reason = "duplicate_id_snapshot_issue_or_fix"
            if reason:
                skips[split, reason] += 1
                ledger.append([split, iid, reason])
                continue
            seen.update(keys)
            repos[repo] = split
            inputs = dict(id=iid, repo=repo, base=commit, query=query)
            labels = dict(
                paths=parse_gold_files_from_patch(patch),
                added=re.findall(r"^--- /dev/null\n\+\+\+ b/(.+)$", patch, re.M),
                renamed=re.findall(r"^rename from (.+)\nrename to (.+)$", patch, re.M),
            )
            for name, data in (("inputs", inputs), ("labels", labels)):
                target = out / name / (iid + ".json")
                target.parent.mkdir(exist_ok=True)
                target.write_text(canonical(data))
            manifests.append(
                dict(
                    id=iid,
                    repo=repo,
                    base=commit,
                    split=split,
                    language=language,
                    input_sha=digest(canonical(inputs)),
                    labels_sha=digest(canonical(labels)),
                    issue_sha=keys[2][1],
                    fix_sha=keys[3][1],
                    prior_pilot=iid in pilot_ids,
                )
            )
    path = out / "manifest.jsonl"
    path.write_text("".join(canonical(r) + "\n" for r in manifests))
    (out / "exclusions.jsonl").write_text("".join(canonical(r) + "\n" for r in ledger))
    summary = dict(
        version=1,
        sha256=digest(path.read_text()),
        counts=dict(Counter(r["split"] for r in manifests)),
        excluded={str(k): v for k, v in skips.items()},
        repositories=repos,
        sources=SOURCES,
    )
    (out / "manifest-summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("cache", "output", "pilot_ids"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    build(args.cache, args.output, args.pilot_ids)
