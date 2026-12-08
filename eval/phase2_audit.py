"""Independent manifest and candidate-graph integrity checks without a model."""

from collections import defaultdict
import argparse
import hashlib
import json
from pathlib import Path


def audit_manifest(directory):
    manifest = directory / "manifest.jsonl"
    checksum = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert (
        checksum
        == json.loads((directory / "manifest-summary.json").read_text())["sha256"]
    )
    sets = defaultdict(dict)
    counts = defaultdict(int)
    repos = defaultdict(set)
    for line in manifest.open():
        r = json.loads(line)
        split = r["split"]
        counts[split] += 1
        repos[split].add(r["repo"])
        for key in ("id", "base", "fix_sha", "issue_sha"):
            value = (r["repo"], r[key]) if key == "base" else r[key]
            if value in sets[key]:
                raise ValueError(f"Repeated {key} in {split}: {r['id']}")
            sets[key][value] = split
        for folder, field in (("inputs", "input_sha"), ("labels", "labels_sha")):
            data = (directory / folder / (r["id"] + ".json")).read_bytes()
            if hashlib.sha256(data).hexdigest() != r[field]:
                raise ValueError(f"Invalid {folder} checksum")
            if folder == "inputs":
                item = json.loads(data)
                if set(item) != {"query", "repo", "id", "base"} or any(
                    item[k] != r[k] for k in ("repo", "base", "id")
                ):
                    raise ValueError("Invalid input fields")
    overlaps = {
        a + "/" + b: sorted(repos[a] & repos[b]) for a in repos for b in repos if a < b
    }
    if any(overlaps.values()):
        raise ValueError(overlaps)
    return dict(
        manifest_sha=checksum, counts=dict(counts), repository_overlaps=overlaps
    )


def audit_graph(graph):
    nodes = graph["nodes"]
    assert len(nodes) <= 300 and [n["id"] for n in nodes] == list(range(len(nodes)))
    for n in nodes:
        parent = nodes[n["parent"]]
        assert parent["path"] == n["path"] and parent["type"] == "File"
        assert n["hop"] in (None, 0, 1, 2)
    for a, b, kind, weight, confidence, tier in graph["relations"]:
        assert 0 <= a < len(nodes) and 0 <= b < len(nodes) and confidence >= 0.5


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("manifests", type=Path)
    parser.add_argument("--graphs", type=Path)
    args = parser.parse_args()
    result = audit_manifest(args.manifests)
    if args.graphs:
        files = list(args.graphs.glob("*/*.json"))
        for path in files:
            audit_graph(json.loads(path.read_text()))
        result["checked_graphs"] = len(files)
    print(json.dumps(result, indent=2))
