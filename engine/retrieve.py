"""CPU retrieval against a published OntoGraph snapshot."""

import argparse
import json
from pathlib import Path

from engine.ego import build_ego
from engine.features import MiniLM
from engine.ranker import RepoContext, rank


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("issue")
    parser.add_argument("-k", type=int, default=10)
    parser.add_argument("--active-file", action="append", default=[])
    parser.add_argument(
        "--detail", choices=["compact", "evidence", "diagnostic"], default="compact"
    )
    parser.add_argument(
        "--variant",
        choices=["bm25", "semantic", "hybrid", "global", "personalized", "graph"],
        default="graph",
    )
    parser.add_argument("--fusion", choices=["weighted", "rrf"], default="weighted")
    parser.add_argument("--allow-model-download", action="store_true")
    parser.add_argument("--ego", action="store_true")
    args = parser.parse_args()
    context = RepoContext.prepare(
        args.database,
        MiniLM(offline=not args.allow_model_download),
        active_files=tuple(args.active_file),
        variant=args.variant,
        fusion=args.fusion,
    )
    result = rank(context, args.issue, args.k, detail=args.detail)
    if args.ego:
        result["ego_graph"] = build_ego(args.database, result)[0]
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
