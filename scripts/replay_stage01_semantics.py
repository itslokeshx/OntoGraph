"""Compare resolver versions on pinned oracle sites using copies of published databases."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, nullcontext
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter

from indexer.audit import audit
from indexer.graph_store import GraphStore
from indexer.resolver import resolve_scope
from scripts.evaluate_stage01 import environment
from scripts.oracle_stage01 import PRIMARY


def site_rows(store, language):
    query = """
        SELECT f.path,c.start_byte,c.end_byte,c.outcome,c.rule,d.path,
               n.start_line,n.name,n.end_line,n.start_byte,n.end_byte,c.caller_node_id
        FROM raw_calls c JOIN files f ON c.file_id=f.id
        LEFT JOIN nodes n ON n.id=c.target LEFT JOIN files d ON d.id=n.file_id
        WHERE f.language=?
    """
    return {tuple(row[:3]): tuple(row[3:]) for row in store._conn.execute(query, (language,))}


def correct(expected, actual):
    path, line, name = expected[3:6]
    outcome, _, dest, first, symbol, last, start, end, _ = actual
    if outcome != "internal" or dest != path:
        return False
    anchor = expected[-2]
    if anchor is None:
        return first <= line <= last and name == symbol
    left, right = anchor
    return start is not None and (start <= left < right <= end or left <= start < right == end)


EMPTY = ("unresolved", None, None, None, None, None, None, None, None)


def metrics(gold, rows):
    tp = fp = 0
    missing = Counter()
    for site, expected in gold.items():
        actual = rows.get(site, EMPTY)
        if correct(expected, actual):
            tp += 1
        else:
            fp += actual[0] == "internal"
            if site not in rows:
                missing["no_exact_raw_span"] += 1
            elif actual[-1] is None and actual[1] is None:
                missing["raw_site_without_compact_caller"] += 1
            else:
                missing[actual[0]] += 1
    return {
        "tp": tp, "fp": fp, "fn": len(gold) - tp, "eligible": len(gold),
        "conditional_precision": tp / (tp + fp) if tp + fp else None,
        "conditional_recall": tp / len(gold) if gold else None,
        "internal_predictions": sum(row[0] == "internal" for row in rows.values()),
        "internal_predictions_outside_oracle": sum(
            row[0] == "internal" and site not in gold for site, row in rows.items()
        ),
        "remaining_by_outcome": dict(missing),
    }


def compiler_comparison(store, language, gold):
    rows = store._conn.execute("""
        SELECT c.path,c.start,c.end,c.declaration FROM compiler_sites c JOIN inventory i USING(snapshot,path)
        WHERE c.snapshot=? AND i.language=? AND c.declaration!='null'
    """, (store.get_meta("snapshot"), language))
    tp = fp = explicit = components = 0
    for path, start, end, data in rows:
        target = json.loads(data)
        if len(target) > 6 and target[6] == "component_site":
            components += 1
            continue
        explicit += 1
        expected = gold.get((path, start, end))
        if expected is None:
            continue
        anchor = expected[-2]
        same_target = target[0] == expected[3] and target[3] == expected[4]
        if anchor is not None:
            # The frozen TS oracle benchmarks implementation spans. A standalone
            # signature provides a declaration and cannot be compared on that basis.
            if target[5] is None:
                continue
            dest, left, right = target[5]
            same_target = dest == expected[3] and [left, right] == anchor
        tp += same_target
        fp += not same_target
    return {"explicit_declarations": explicit, "jsx_component_declarations": components,
            "oracle_positive_matches": tp, "oracle_positive_disagreements": fp,
            "oracle_positive_sites": len(gold)}


def replay(database, oracle_dir, language, check_archive, updated_database=None):
    gold_payload = gzip.decompress((oracle_dir / f"{language}.jsonl.gz").read_bytes())
    frozen = json.loads((oracle_dir / f"{language}.json").read_text())
    checksum = sha256(gold_payload).hexdigest()
    if checksum != frozen["rows_sha256"]:
        raise ValueError("oracle rows fail checksum")
    gold = {tuple(row[:3]): row for row in map(json.loads, gold_payload.splitlines())}
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True)) as original:
        copy = Path(tmp) / "replay.sqlite"
        with closing(sqlite3.connect(copy)) as dest:
            original.backup(dest)
        with GraphStore.open(copy) as store:
            snapshot = store.get_meta("snapshot")
            if snapshot != frozen["snapshot"]:
                raise ValueError("database snapshot differs from frozen oracle snapshot")
            before_rows = site_rows(store, language)
            before = metrics(gold, before_rows)
            if any(before[k] != frozen[k] for k in ("tp", "fp", "fn", "eligible")):
                raise ValueError("archive does not reproduce the published baseline")
            paths = []
            elapsed = None
            if updated_database is None:
                paths = [path for path, row in store.files_by_path().items() if row.language == language]
                started = perf_counter()
                with store.transaction():
                    resolve_scope(store, paths)
                elapsed = perf_counter() - started
            source = GraphStore.open(updated_database) if updated_database else nullcontext(store)
            with source as updated:
                updated_snapshot = updated.get_meta("snapshot")
                if updated_database and updated.archive.manifest(updated_snapshot) != store.archive.manifest(snapshot):
                    raise ValueError("fresh index was built from a different inventory")
                after_rows = site_rows(updated, language)
                after = metrics(gold, after_rows)
                gained = sum(correct(expected, after_rows.get(site, EMPTY)) and
                             not correct(expected, before_rows.get(site, EMPTY)) for site, expected in gold.items())
                lost = sum(correct(expected, before_rows.get(site, EMPTY)) and
                           not correct(expected, after_rows.get(site, EMPTY)) for site, expected in gold.items())
                compiler = compiler_comparison(updated, language, gold)
                compiler_before = compiler_comparison(store, language, gold)
                if check_archive:
                    integrity = audit(updated, Path(updated.get_meta("repo_root")), disk=False)
                    if not integrity["valid"]:
                        raise ValueError(integrity["failures"][:5])
                else:
                    integrity = updated.integrity_check()
                    if any(integrity.values()):
                        raise ValueError(integrity)
            return dict(repository=frozen["repository"], target_commit=frozen["commit"], snapshot=snapshot,
                        language=language, oracle_sha256=checksum, before=before, after=after,
                        gained=gained, lost=lost, elapsed_seconds=elapsed, re_resolved_files=len(paths),
                        compiler_before=compiler_before, compiler_after=compiler, updated_snapshot=updated_snapshot,
                        measurement="fresh_index" if updated_database else "archived_resolver_replay",
                        checked_archive=check_archive, environment=environment())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("databases", type=Path)
    parser.add_argument("--oracles", type=Path, default=Path("reports/stage01/oracles"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--name", choices=PRIMARY, action="append")
    parser.add_argument("--updated-databases", type=Path, help="Use fresh indexes present in this directory")
    parser.add_argument("--check-archive", action="store_true")
    args = parser.parse_args()
    results = []
    for repository in args.name or PRIMARY:
        name = f"{repository}.stage01.sqlite"
        updated = args.updated_databases / name if args.updated_databases else None
        if updated is not None and not updated.is_file():
            updated = None
        result = replay(args.databases / name, args.oracles,
                        PRIMARY[repository], args.check_archive, updated)
        results.append(result)
        print(repository, result["before"]["tp"], result["after"]["tp"], result["after"]["fp"], flush=True)
    args.output.write_text(json.dumps(results, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
