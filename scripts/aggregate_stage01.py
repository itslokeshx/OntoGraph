"""Build coverage and integrity summaries from raw Stage 01 evaluation reports."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from scripts.summarize_stage01 import load
from scripts.oracle_stage01 import PRIMARY


def emit(base, name, data):
    (base / f"{name}.json").write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")


def run(base: Path):
    groups = {name: load(base / name) for name in ("real", "controlled")}
    coverage = {}
    structure = {}
    integrity = {}
    for group, reports in groups.items():
        for name, row in reports.items():
            identity = f"{group}/{name}"
            audit = row["audit"]
            counts = audit["counts"]
            coverage[identity] = {
                "commit":row["commit"], "snapshot":audit["snapshot"],
                "in_scope":counts.get("in_scope_source",0), "byte_exact":counts.get("source_exact",0),
                "read_errors":counts.get("read_error",0), "stored":counts.get("source_preserved",0),
                "git_inventory":row.get("git_inventory"), "classification_evidence":audit["groups"]["classification"],
            }
            structure[identity] = {
                "snapshot":audit["snapshot"], "stored_nodes":counts.get("syntax_nodes",0),
                "independently_replayed_nodes":counts.get("replayed_nodes"),
                "gaps":counts.get("gaps",0), "error_nodes":counts.get("parser_error_nodes",0),
                "unparsed_sources":counts.get("unparsed_source_files",0), "call_outcomes":audit["outcomes"],
            }
            integrity[identity] = {
                "valid":audit["valid"], "snapshot":audit["snapshot"], **audit["integrity"],
                "failures":audit["failures"],
            }
    totals = {
        k: sum(row[k] for row in coverage.values()) for k in ("in_scope", "byte_exact", "read_errors", "stored")
    }
    totals["git_committed_entries"] = sum(r["git_inventory"]["committed_entries"] for r in groups["real"].values())
    totals["git_missing_or_unaccounted"] = sum(
        len(r["git_inventory"]["missing_or_unaccounted"]) for r in groups["real"].values()
    )
    emit(base,"source_coverage", {"report_version":1, "totals":totals,"repositories":coverage})
    node_totals = Counter()
    for name, row in structure.items():
        if name.startswith("real/"):
            node_totals.update({k:v for k,v in row.items() if isinstance(v,int)})
    emit(base,"syntax_coverage", {"report_version":1, "real_repository_totals":node_totals,"repositories":structure})
    emit(base,"integrity_validation",{"report_version":1,"repositories":integrity})
    emit(base,"structural_evaluation",{"report_version":1,"controlled":{l:r["metrics"] for l,r in groups["controlled"].items()}})
    oracles=load(base/"oracles")
    comparison={l:{"repository":n, **oracles[l], "outcomes":groups["real"][n]["target_outcomes"]} for n,l in PRIMARY.items()}
    emit(base,"relationship_evaluation",{"report_version":1,"languages":comparison})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reports",type=Path,nargs="?",default=Path("reports/stage01"))
    run(parser.parse_args().reports)
