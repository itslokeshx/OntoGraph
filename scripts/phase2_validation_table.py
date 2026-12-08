import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("summary", type=Path)
    args = parser.parse_args()
    summary = json.loads(args.summary.read_text())
    if summary["split"] != "validation":
        parser.error("Supply the frozen validation summary")

    print("# Frozen validation coverage")
    print()
    print(
        f"Completed {summary['completed']}/{summary['expected']}. Gate: {summary['coverage_gate']}."
    )
    variant = summary["variants"].get(summary["selected"])
    if not variant:
        return

    print(f"Scored {variant['count']} eligible issues using `{summary['selected']}`.")
    print()
    print("| Metric | 10-seed graph after cap | Equal-budget flat ranking |")
    print("| --- | ---: | ---: |")
    coverage = variant["coverage"]["10"]
    for key, label in (
        ("any", "Any gold"),
        ("all", "All gold"),
        ("per_file", "Per-file gold"),
    ):
        print(
            f"| {label} | {coverage['after_cap'][key]:.2%} | {coverage['equal_budget'][key]:.2%} |"
        )
    print()
    print(
        "Flat ranking uses the same number of unique file paths as the post-cap graph for each issue."
    )


if __name__ == "__main__":
    main()
