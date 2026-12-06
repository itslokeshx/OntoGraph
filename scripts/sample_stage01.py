"""Create reproducible review queues stratified across call-site outcomes and rules."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
import gzip
import json
from pathlib import Path
import random

from indexer.audit import file_view
from indexer.graph_store import GraphStore
from indexer.structure import ANONYMOUS
from scripts.evaluate_stage01 import environment
from scripts.oracle_stage01 import PRIMARY


def sample(db: Path, oracle_path: Path, language: str, limit: int, seed: int) -> dict:
    with gzip.open(oracle_path, "rt") as rows:
        gold = {tuple(row[:3]): row[3:] for row in map(json.loads, rows)}
    groups = defaultdict(list)
    with GraphStore.open(db) as store:
        snapshot = store.get_meta("snapshot")
        for entry in store.archive.manifest(snapshot):
            if entry.language != language or not entry.digest:
                continue
            view = file_view(store, entry)
            facts = {fact["node"]: fact for fact in view.get("facts", [])}
            for fact in facts.values():
                if fact["kind"] != "call":
                    continue
                evidence = fact["evidence"]
                owner = facts.get(fact["owner"])
                anonymous = owner is not None and owner["grammar"] in ANONYMOUS
                target = evidence.get("target_path")
                locality = "none" if target is None else ("local" if target == entry.path else "cross_file")
                stratum = (
                    evidence["outcome"], evidence["rule"] or "no_rule", locality,
                    "anonymous" if anonymous else "other",
                )
                oracle = gold.get((entry.path, fact["start"], fact["end"]))
                groups[stratum].append({
                    "path": entry.path, "source_sha256": entry.digest, "id": fact["id"],
                    "span": [fact["start"], fact["end"]], "line": fact["line"],
                    "callee_span": fact.get("callee"),
                    "caller": None if not owner else {
                        "id": owner["id"], "span": [owner["start"], owner["end"]], "name": owner["name"],
                    },
                    "evidence": evidence, "compiler_declaration": fact.get("compiler_declaration"),
                    "oracle_comparison": oracle, "reviewer_provenance": "unreviewed", "verdict": None,
                })
    rng = random.Random(seed)
    frequencies = {"|".join(stratum): len(rows) for stratum, rows in sorted(groups.items())}
    pending = deque()
    for stratum, records in sorted(groups.items()):
        rng.shuffle(records)
        pending.append((stratum, records))
    selected = []
    while pending and len(selected) < limit:
        stratum, records = pending.popleft()
        selected.append({"stratum": "|".join(stratum), **records.pop()})
        if records:
            pending.append((stratum, records))
    return {
        "schema": 1, "language": language, "snapshot": snapshot, "sampling_seed": seed,
        "population_counts": frequencies, "sample_counts": dict(Counter(r["stratum"] for r in selected)),
        "oracle_overlaps": sum(row["oracle_comparison"] is not None for row in selected),
        "human_verdicts": 0, "records": selected, "environment": environment(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("--oracles", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for repository, language in PRIMARY.items():
        result = sample(args.work/f"{repository}.stage01.sqlite", args.oracles/f"{language}.jsonl.gz",
                        language, args.limit, args.seed)
        (args.output/f"{language}.json").write_text(json.dumps(result, indent=1, sort_keys=True)+"\n")
        print(language, len(result["records"]), result["oracle_overlaps"], flush=True)


if __name__ == "__main__":
    main()
