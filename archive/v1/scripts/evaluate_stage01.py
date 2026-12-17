"""Reproduce indexing and coverage measurements for pinned real checkouts."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
import os
from pathlib import Path
import platform
import resource
import sqlite3
import subprocess
import sys
import time

from indexer.audit import audit
from indexer.graph_store import SCHEMA_VERSION, GraphStore
from indexer.indexer import index_repo
from indexer.inventory import path_key
from indexer.languages import language_for_path
from indexer.parsing import analysis_fingerprint, installed_versions


def git(path, *args):
    return subprocess.check_output(["git","-c","core.fsmonitor=false",*args],cwd=path,text=True).strip()


def committed_inventory(root, commit, entries):
    """Compare the published inventory with the pinned Git tree independently of discovery."""
    tree = subprocess.check_output(["git", "ls-tree", "-r", "-z", commit], cwd=root)
    by_path = {entry.path: entry for entry in entries}
    missing = []
    source_totals = Counter()
    exclusions = Counter()
    tracked = set()
    for row in tree.split(b"\0"):
        if not row:
            continue
        info, name = row.split(b"\t", 1)
        mode = info.split()[0]
        path = os.fsdecode(name)
        key = path_key(path)
        tracked.add(key)
        language = language_for_path(path) if mode in {b"100644", b"100755"} else None
        if language:
            source_totals[language.name] += 1
        entry = by_path.get(key)
        if entry is None or not entry.tracked or entry.status == "absent":
            missing.append(key)
        elif entry.status == "excluded":
            exclusions[entry.reason] += 1
    return {
        "committed_entries": len(tracked),
        "committed_source_by_language": dict(sorted(source_totals.items())),
        "exclusions": dict(sorted(exclusions.items())),
        "missing_or_unaccounted": sorted(missing),
        "unexpected_manifest_entries": sorted(by_path.keys() - tracked),
    }


def target_outcomes(store, language):
    query = """
        SELECT c.outcome,count(*) FROM raw_calls c
        JOIN files f ON c.file_id=f.id WHERE f.language=? GROUP BY c.outcome
    """
    results = dict(store._conn.execute(query, (language,)))
    total = store._conn.execute(
        "SELECT coalesce(sum(t.calls),0) FROM inventory i JOIN syntax_trees t USING(digest,language) "
        "WHERE i.snapshot=? AND i.language=? AND t.configuration=?",
        (store.get_meta("snapshot"), language, store.get_meta("analysis_configuration")),
    ).fetchone()[0]
    extra = total - sum(results.values())
    if extra < 0:
        raise ValueError("raw outcomes exceed canonical call-site count")
    results["unresolved"] = results.get("unresolved", 0) + extra
    return results


def evaluate(spec, root, output, compiler):
    path = root / spec["name"]
    if not path.exists():
        subprocess.run(["git","-c","core.hooksPath=/dev/null","init","-q",str(path)],check=True)
        git(path,"fetch","-q","--depth=1",spec["url"],spec["commit"])
        git(path,"-c","core.hooksPath=/dev/null","checkout","-q","--detach","FETCH_HEAD")
    if git(path,"rev-parse","HEAD") != spec["commit"] or git(path,"status","--porcelain"):
        raise ValueError("checkout must be clean and match the manifest")
    output.mkdir(parents=True,exist_ok=True)
    db = root.parent / (spec["name"] + ".stage01.sqlite")
    t = time.perf_counter()
    stats = index_repo(path, db, force=True, mine_cochange=False, typescript_compiler=compiler)
    full = time.perf_counter()-t
    with GraphStore.open(db) as store:
        t = time.perf_counter()
        result = audit(store,path,reparse=True)
        audit_sec = time.perf_counter()-t
        entries = store.archive.manifest(stats.snapshot)
        independent = committed_inventory(path, spec["commit"], entries)
        target = [e for e in entries if e.language==spec["language"] and e.source and e.digest]
        # Conservative second denominator for the minimum-100 gate: remove identical contents
        # and obvious generated/vendored fixtures. Keep the full archive and report both.
        distinct = set()
        for e in target:
            prefix = store.archive.content(e.digest)[:1500].lower()
            parts = Path(e.path.lower()).parts
            if any(p in {"generated","vendor","vendored","third_party","third-party","amalgamated","fuzz","dist"} for p in parts):
                continue
            if any(k in prefix for k in (b"@generated",b"code generated",b"auto-generated",b"automatically generated")):
                continue
            distinct.add(e.digest)
        sums = dict(store._conn.execute("SELECT 'source',coalesce(sum(length(content)),0) FROM source_objects "
                                        "UNION ALL SELECT 'syntax',coalesce(sum(length(packed)),0) FROM syntax_trees"))
        provider = store.get_meta("provider_result")
        outcomes = target_outcomes(store, spec["language"])
    res = dict(**spec, index=asdict(stats), audit=result, git_inventory=independent,
               target_sources=len(target), unique_target_after_filters=len(distinct), target_outcomes=outcomes,
               excluded=sum(e.status=="excluded" for e in entries), unsupported=sum(e.classification=="unsupported" for e in entries),
               full_seconds=full,audit_seconds=audit_sec,storage_bytes=sums, db_bytes=db.stat().st_size,
               peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
               compiler=json.loads(provider) if provider else None, environment=environment())
    (output / (spec["name"] + ".json")).write_text(json.dumps(res,sort_keys=True,indent=1)+"\n")
    print(spec["name"],len(target),len(distinct),round(full,2),result["valid"],result["failures"][:2],flush=True)


def environment():
    return dict(indexer=git(Path(__file__).resolve().parents[1],"rev-parse","HEAD"), parsers=installed_versions(),
                platform=platform.platform(),python=sys.version, workers=1,schema=SCHEMA_VERSION,
                analysis_digest=analysis_fingerprint(), sqlite=sqlite3.sqlite_version,
                cpu_count=os.cpu_count(),
                cpu=next((x.split(":",1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                          if x.startswith("model name")),platform.machine()),seed=1,command=sys.argv)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--manifest",type=Path,default=Path("reports/stage01/repositories.json"))
    p.add_argument("--output",type=Path,default=Path("reports/stage01/real"))
    p.add_argument("--name")
    p.add_argument("--typescript-compiler",type=Path)
    a=p.parse_args()
    a.root.mkdir(parents=True,exist_ok=True)
    for spec in json.loads(a.manifest.read_text()):
        if a.name and spec["name"] != a.name:
            continue
        if not a.name:
            subprocess.run([sys.executable,"-m","scripts.evaluate_stage01",*sys.argv[1:],"--name",spec["name"]],check=True)
        else:
            compiler = a.typescript_compiler if spec["language"] in {"javascript","typescript","tsx"} else None
            evaluate(spec,a.root,a.output,compiler)

if __name__=="__main__":
    main()
