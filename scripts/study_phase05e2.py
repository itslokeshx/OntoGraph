import argparse
import json
import random
import statistics
from pathlib import Path

ARMS = ("native", "previous", "revised")


def schedule(tasks, repeats, seed):
    rng = random.Random(seed)
    if len(tasks) != len(set(tasks)) or not tasks or repeats < 1:
        raise ValueError("Supply distinct task IDs and positive repeats")
    order = list(tasks)
    rng.shuffle(order)
    rows = []
    for task in order:
        arms = list(ARMS)
        rng.shuffle(arms)
        for i in range(repeats):
            for arm in arms:
                rows.append(
                    dict(trial=f"{rng.getrandbits(64):016x}", task=task, arm=arm, repeat=i + 1)
                )
            arms = arms[1:] + arms[:1]
    return rows


def paired(records, field, reference, success_only):
    effects = {}
    for task in sorted({r["task"] for r in records}):
        pair = []
        for arm in (reference, "revised"):
            values = [
                r[field]
                for r in records
                if r["task"] == task and r["arm"] == arm and (r["correct"] or not success_only)
            ]
            if not values or any(v is None for v in values):
                break
            pair.append(statistics.median(values))
        if len(pair) == 2 and pair[0] > 0:
            effects[task] = 1 - pair[1] / pair[0]
    if not effects:
        return {"n": 0}
    rng = random.Random(52)
    vals = list(effects.values())
    draws = sorted(statistics.median(rng.choices(vals, k=len(vals))) for _ in range(2000))
    return dict(
        n=len(vals),
        by_task=effects,
        median=statistics.median(vals),
        interval95=[draws[49], draws[1949]] if len(vals) >= 10 else None,
    )


def summarize(plan, scores):
    if len(scores) != len(plan) or set(scores) != {r["trial"] for r in plan}:
        raise ValueError("Include every planned trial including failures")
    records = []
    for row in plan:
        score = scores[row["trial"]]
        if not isinstance(score["correct"], bool) or (
            score["correct"] and score["status"] != "complete"
        ):
            raise ValueError("Only complete trials can be scored correct")
        records.append(dict(score, **row))
    out = {"arms": {}, "paired": {}}
    for arm in ARMS:
        group = [r for r in records if r["arm"] == arm]
        out["arms"][arm] = {
            "n": len(group),
            "correct": sum(r["correct"] for r in group),
            "incomplete": sum(r["status"] != "complete" for r in group),
        }
    for field in ("total_input_tokens", "elapsed_ms"):
        out["paired"][field] = {
            ref: {
                "all": paired(records, field, ref, False),
                "correct_only": paired(records, field, ref, True),
            }
            for ref in ARMS[:2]
        }
    return out


def parse_export(path, includes_reads):
    from eval.phase05e_harness import parse_opencode_session_export

    data = json.loads(path.read_text())
    messages = data["messages"]

    def role(msg):
        return msg.get("info", msg).get("role")

    users = [i for i, m in enumerate(messages) if role(m) == "user"]
    if not users:
        raise ValueError("Expected a user turn")
    first = messages[users[0] : users[1] if len(users) > 1 else len(messages)]
    requests = [m for m in first if role(m) == "assistant"]
    if not requests or any(not m.get("info", m).get("tokens") for m in requests):
        raise ValueError("Missing assistant token records")
    parsed = parse_opencode_session_export({"messages": requests})
    metrics = {
        k: parsed[k]
        for k in (
            "fresh_input_tokens",
            "cached_input_tokens",
            "cache_write_tokens",
            "total_input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "mcp_calls_total",
            "native_read_calls",
            "native_tool_calls_total",
            "duplicate_evidence_count",
        )
    }
    if includes_reads:
        metrics["total_input_tokens"] = metrics["fresh_input_tokens"]
        metrics["fresh_input_tokens"] -= metrics["cached_input_tokens"]
        if metrics["fresh_input_tokens"] < 0:
            raise ValueError("Check provider cache accounting")
    metrics["requests"] = len(requests)
    return metrics


def main():
    parser = argparse.ArgumentParser()
    command = parser.add_subparsers(dest="command", required=True)
    plan = command.add_parser("schedule")
    plan.add_argument("tasks", nargs="+")
    plan.add_argument("--repeats", type=int, default=3)
    plan.add_argument("--seed", type=int, default=52)
    parse = command.add_parser("parse")
    parse.add_argument("export", type=Path)
    parse.add_argument("--input", choices=("inclusive", "fresh"), required=True)
    score = command.add_parser("summarize")
    score.add_argument("plan", type=Path)
    score.add_argument("scores", type=Path)
    args = parser.parse_args()
    if args.command == "schedule":
        result = schedule(args.tasks, args.repeats, args.seed)
    elif args.command == "parse":
        result = parse_export(args.export, args.input == "inclusive")
    else:
        result = summarize(json.loads(args.plan.read_text()), json.loads(args.scores.read_text()))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
