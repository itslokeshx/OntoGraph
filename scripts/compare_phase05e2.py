import argparse
import hashlib
import json
from pathlib import Path

from ontograph.api import SyncOptions, pin_snapshot, sync
from ontograph.inference.engine import InferenceEngine
from ontograph.inputs.contracts import DiagnosticInput

DATA = Path(__file__).resolve().parents[1] / "eval/phase05e2"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    if args.build:
        if args.cache.exists():
            parser.error("Use a new disposable cache for the control")
        sync(args.repo, SyncOptions(cache_dir=args.cache))
    engine = InferenceEngine()
    frozen = []
    original = engine.rank

    def capture(inputs, **kwargs):
        frozen[:] = [inputs]
        return original(inputs, **kwargs)

    engine.rank = capture
    results = {}
    with pin_snapshot(args.repo, cache_dir=args.cache) as snap:
        for key, case in json.loads((DATA / "queries.json").read_text()).items():
            located = engine.locate_input(
                args.repo, DiagnosticInput(query=case["query"]), mode="auto", cache_dir=args.cache
            )
            assert located.snapshot_id == snap.snapshot_id and located.total_pool_size
            inputs = frozen[0]
            modes = {}
            for mode in ("light", "fast", "graph", "auto"):
                scores, meta = original(inputs, mode=mode)
                modes[mode] = [
                    meta.actual_ranker,
                    meta.selection_reason,
                    meta.degraded,
                    hashlib.sha256(scores.tobytes()).hexdigest(),
                ]
            results[key] = {
                "pool": len(inputs.paths),
                "order": hashlib.sha256(json.dumps(inputs.paths).encode()).hexdigest(),
                "features": hashlib.sha256(inputs.features.tobytes()).hexdigest(),
                "modes": modes,
            }
    print(json.dumps(results, sort_keys=True))


if __name__ == "__main__":
    main()
