from __future__ import annotations

from collections import defaultdict
import json
import logging
from pathlib import Path
import random
import sys
from typing import Any, Callable, TextIO

from indexer.graph_store import GraphStore
from indexer.languages import LANGUAGE_CONFIGS

logger = logging.getLogger(__name__)


def read_source_lines(repo_root: Path, rel_path: str) -> list[str] | None:
    full = repo_root / rel_path
    if not full.is_file():
        return None
    try:
        return full.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        logger.warning("unable to read %s: %s", full, exc)
        return None


def archived_lines(store: GraphStore, path: str) -> list[str]:
    return store.archive.source(store.get_meta("snapshot"),path).decode("utf8","replace").splitlines()


def format_context(lines: list[str], start_1: int, end_1: int, highlight_1: int | None = None) -> list[str]:
    lo = max(1, start_1)
    hi = min(len(lines), end_1)
    out: list[str] = []
    for ln in range(lo, hi + 1):
        marker = ">" if (highlight_1 is not None and ln == highlight_1) else " "
        out.append(f"  {marker} {ln:5d} | {lines[ln - 1]}")
    return out


def edge_identity_key(row: dict[str, Any]) -> tuple[str, str, int, str, str, int]:
    return (
        str(row["caller_path"]),
        str(row["caller_qname"]),
        int(row["caller_start"]),
        str(row["callee_path"]),
        str(row["callee_qname"]),
        int(row["callee_start"]),
    )


def _load_existing_results(out_path: Path) -> list[dict[str, Any]]:
    if not out_path.is_file():
        return []
    try:
        raw = json.loads(out_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [item for item in raw if isinstance(item, dict)]
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("could not read existing handcheck results %s: %s", out_path, exc)
    return []


def _save_results(out_path: Path, records: list[dict[str, Any]]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")


def _select_sample(
    store: GraphStore,
    n: int,
    language: str | None,
    seed: int,
    already_seen: set[tuple[str, str, int, str, str, int]],
    include_guesses: bool = False,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    if language is not None:
        pool = [
            r
            for r in store.sample_call_rows(language=language, include_guesses=include_guesses)
            if edge_identity_key(r) not in already_seen
        ]
        if len(pool) <= n:
            return pool
        return rng.sample(pool, n)

    selected: list[dict[str, Any]] = []
    full_langs = sorted(name for name, cfg in LANGUAGE_CONFIGS.items() if cfg.tier == "full")
    for lang in full_langs:
        pool = [
            r
            for r in store.sample_call_rows(language=lang, include_guesses=include_guesses)
            if edge_identity_key(r) not in already_seen
        ]
        if not pool:
            continue
        if len(pool) <= n:
            selected.extend(pool)
        else:
            selected.extend(rng.sample(pool, n))
    return selected


def summarize_verdicts(records: list[dict[str, Any]]) -> str:
    by_lang: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_tier: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    total_correct = 0
    total_judged = 0

    for rec in records:
        verdict = rec.get("verdict")
        if verdict not in ("yes", "no"):
            continue
        ok = 1 if verdict == "yes" else 0
        lang = str(rec.get("language", "unknown"))
        tier = str(rec.get("tier") or "unknown")
        by_lang[lang][0] += ok
        by_lang[lang][1] += 1
        by_tier[tier][0] += ok
        by_tier[tier][1] += 1
        total_correct += ok
        total_judged += 1

    lines = ["=== Hand-check accuracy summary ==="]
    if total_judged == 0:
        lines.append("no judged edges yet")
        return "\n".join(lines)

    pct = (total_correct / total_judged) * 100.0
    lines.append(f"overall: {total_correct} / {total_judged} ({pct:.1f}%)")
    lines.append("by language:")
    for lang in sorted(by_lang):
        c, j = by_lang[lang]
        lines.append(f"  {lang}: {c} / {j} ({(c / j) * 100.0:.1f}%)")
    lines.append("by tier:")
    for tier in sorted(by_tier):
        c, j = by_tier[tier]
        lines.append(f"  {tier}: {c} / {j} ({(c / j) * 100.0:.1f}%)")
    return "\n".join(lines)


def _prompt_verdict(input_fn: Callable[[str], str], out_stream: TextIO) -> str:
    while True:
        try:
            ans = input_fn("[y]es correct / [n]o wrong / [s]kip / [q]uit: ").strip().lower()
        except EOFError:
            return "quit"
        if ans in ("y", "yes"):
            return "yes"
        if ans in ("n", "no"):
            return "no"
        if ans in ("s", "skip", ""):
            return "skip"
        if ans in ("q", "quit"):
            return "quit"
        print("please enter y, n, s, or q", file=out_stream)


def run_handcheck(
    repo_root: Path,
    store: GraphStore,
    n: int = 10,
    language: str | None = None,
    seed: int = 1,
    out_path: Path = Path("handcheck_results.json"),
    input_fn: Callable[[str], str] = input,
    out_stream: TextIO | None = None,
    include_guesses: bool = False,
) -> list[dict[str, Any]]:
    stream = out_stream if out_stream is not None else sys.stdout
    records = _load_existing_results(out_path)
    already_seen = {
        edge_identity_key(r)
        for r in records
        if r.get("snapshot") == store.get_meta("snapshot") and all(
            k in r
            for k in (
                "caller_path",
                "caller_qname",
                "caller_start",
                "callee_path",
                "callee_qname",
                "callee_start",
            )
        )
    }

    sample = _select_sample(
        store,
        n=n,
        language=language,
        seed=seed,
        already_seen=already_seen,
        include_guesses=include_guesses,
    )
    if not sample:
        print("no unjudged CALLS edges matched the selection.", file=stream)
        print(summarize_verdicts(records), file=stream)
        return records

    for idx, row in enumerate(sample, start=1):
        caller_lines = archived_lines(store, row["caller_path"])
        callee_lines = archived_lines(store, row["callee_path"])
        if caller_lines is None or callee_lines is None:
            print(
                f"[{idx}/{len(sample)}] skipping stale/missing source file: "
                f"{row['caller_path']} -> {row['callee_path']}",
                file=stream,
            )
            continue

        call_line = store.find_call_line(
            int(row["caller_id"]),
            str(row["callee_name"]),
            callee_qname=str(row["callee_qname"]),
            tier=row["tier"],
        )
        focus_line = call_line if call_line is not None else int(row["caller_start"])
        if focus_line > len(caller_lines) or int(row["callee_start"]) > len(callee_lines):
            print(
                f"[{idx}/{len(sample)}] skipping stale line numbers: "
                f"{row['caller_path']}:{focus_line} -> {row['callee_path']}:{row['callee_start']}",
                file=stream,
            )
            continue

        print(f"\n--- Edge {idx}/{len(sample)} [{row['caller_language']}] ---", file=stream)
        print(
            f"CALLER: {row['caller_path']}:{focus_line}  {row['caller_qname']}  "
            f"| {row['caller_sig']}",
            file=stream,
        )
        for ctx in format_context(caller_lines, focus_line - 2, focus_line + 3, highlight_1=focus_line):
            print(ctx, file=stream)

        callee_start = int(row["callee_start"])
        print(
            f"CALLEE: {row['callee_path']}:{callee_start}  {row['callee_qname']}  "
            f"| {row['callee_sig']}",
            file=stream,
        )
        for ctx in format_context(callee_lines, callee_start, callee_start + 5, highlight_1=callee_start):
            print(ctx, file=stream)
        print(
            f"RESOLUTION: tier={row['tier']} confidence={float(row['confidence']):.2f}",
            file=stream,
        )

        verdict = _prompt_verdict(input_fn, stream)
        if verdict == "quit":
            break

        records.append(
            {
                "language": row["caller_language"],
                "tier": row["tier"],
                "confidence": float(row["confidence"]),
                "verdict": verdict,
                "snapshot": store.get_meta("snapshot"),
                "reviewer_provenance": "unspecified_interactive",
                "caller_path": row["caller_path"],
                "caller_qname": row["caller_qname"],
                "caller_start": int(row["caller_start"]),
                "call_line": focus_line,
                "callee_path": row["callee_path"],
                "callee_qname": row["callee_qname"],
                "callee_start": callee_start,
            }
        )
        _save_results(out_path, records)

    print("\n" + summarize_verdicts(records), file=stream)
    return records
