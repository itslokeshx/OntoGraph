"""Auditable file, syntax and relationship views of one published graph."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import zlib

from indexer.graph_store import GraphStore, REVERSE_EDGE_TYPE, WEB_EDGES
from indexer.inventory import discover, physical_path, read_bytes
from indexer.languages import LANGUAGE_CONFIGS
from indexer.merkle_sync import MAX_FILE_BYTES
from indexer.models import GrammarUnavailable, StageError
from indexer.snapshots import manifest_id
from indexer.structure import facts
from indexer.syntax import replay, unpack, validate
from indexer.parsing import parse_bytes


def _tree(store, entry):
    return store._conn.execute(
        "SELECT packed,nodes,gaps,errors,diagnostic FROM syntax_trees "
        "WHERE digest=? AND language=? AND configuration=?",
        (entry.digest, entry.language, store.get_meta("analysis_configuration"))).fetchone()


def site_evidence(store, path):
    query = """
        SELECT c.start_byte,c.end_byte,c.outcome,c.rule,c.callee_name,c.qualifier,
               c.receiver_type,c.argument_count,c.lexical_kind,c.lexical_target,c.lexical_symbol,
               tf.path target_path,n.qualified_name target_name,n.start_line target_line,
               n.start_byte target_start,n.end_byte target_end,tf.sha256 target_digest
        FROM raw_calls c JOIN files f ON c.file_id=f.id
        LEFT JOIN nodes n ON c.target=n.id LEFT JOIN files tf ON tf.id=n.file_id
        WHERE f.path=? ORDER BY c.start_byte,c.end_byte
    """
    evidence = {(r[0], r[1]): dict(r) for r in store._conn.execute(query, (path,))}
    for start,end,dest,name,line in store._conn.execute(
            "SELECT c.start_byte,c.end_byte,t.path,n.qualified_name,n.start_line FROM call_candidates a "
            "JOIN raw_calls c ON a.site=c.id JOIN files f ON f.id=c.file_id JOIN nodes n ON a.target=n.id "
            "JOIN files t ON n.file_id=t.id WHERE f.path=? ORDER BY c.id,t.path,n.qualified_name,n.start_line",(path,)):
        evidence[(start,end)].setdefault("candidates",[]).append([dest,name,line])
    return evidence


def file_view(store, entry, *, syntax=False, identifiers=False):
    result = asdict(entry)
    tree = _tree(store, entry)
    if tree is None or tree["packed"] is None:
        result["diagnostic"] = tree["diagnostic"] if tree else "no grammar analysis"
        return result
    rows, gaps = unpack(tree["packed"])
    data = store.archive.content(entry.digest)
    if syntax:
        result.update(nodes=rows, gaps=gaps)
    result["diagnostic"] = tree["diagnostic"]
    evidence = site_evidence(store, entry.path)
    declarations = {(r[0], r[1]):json.loads(r[2]) for r in store._conn.execute(
        "SELECT start,end,declaration FROM compiler_sites WHERE snapshot=? AND path=?",
        (store.get_meta("snapshot"),entry.path))}
    imports = [dict(r) for r in store._conn.execute(
        "SELECT i.raw,i.kind,i.line,i.start_byte,i.end_byte,i.outcome,i.targets FROM raw_imports i "
        "JOIN files f ON f.id=i.file_id WHERE f.path=? ORDER BY i.start_byte,i.raw,i.kind",(entry.path,))]
    for imp in imports:
        imp["targets"] = json.loads(imp["targets"])
    result["imports"] = imports
    records = []
    identity = sha256(json.dumps([store.get_meta("repo_root"), entry.path, entry.digest,
                                  entry.language, store.get_meta("analysis_configuration")]).encode()).hexdigest()
    for fact in facts(rows, data, LANGUAGE_CONFIGS[entry.language]):
        if fact["kind"] == "identifier" and not identifiers:
            continue
        fact["id"] = f"{identity}:{fact['node']}"
        fact["owner_id"] = f"{identity}:{fact['owner']}" if fact["owner"] is not None else None
        span = (fact["start"], fact["end"])
        if fact["kind"] == "call":
            decision = evidence.get(span)
            fact["evidence"] = decision or {"outcome": "unresolved", "rule": "no_semantic_binding"}
            fact["backend"] = "structural-resolver" if decision else "tree-sitter"
        if fact["kind"] in {"call", "component_site"} and span in declarations:
            declaration = declarations.pop(span)
            fact["compiler_declaration"] = declaration
            if declaration is not None:
                fact["compiler_backend"] = "javac" if entry.language == "java" else "typescript"
        records.append(fact)
    if declarations:
        result["unmatched_compiler_sites"] = [
            {"span": list(span), "declaration": declaration} for span, declaration in sorted(declarations.items())
        ]
    result["facts"] = records
    return result


def audit(store: GraphStore, root: Path, *, disk: bool = True, syntax: bool = True, reparse: bool = False) -> dict:
    conn = store._conn
    current = store.get_meta("snapshot")
    snap = conn.execute("SELECT * FROM snapshots WHERE id=?", (current,)).fetchone()
    if snap is None:
        raise StageError("audit", "database has no published snapshot")
    inventory = store.archive.manifest(current)
    failures = []
    counts = Counter()
    outcomes = Counter()
    groups = {name:defaultdict(Counter) for name in ("language","directory","classification")}
    def fail(path, reason):
        failures.append({"path": path,"reason": reason})
    if manifest_id(Path(snap["repository"]), snap["configuration"], snap["git_base"], inventory) != current:
        fail("", "snapshot digest mismatch")
    if disk:
        observed = {e.path:e for e in discover(root, store.db_path)}
        indexed = {e.path:e for e in inventory}
        for path in sorted(observed.keys() | indexed.keys()):
            if observed.get(path) != indexed.get(path):
                fail(path,"working-tree inventory differs")
    for e in inventory:
        counts[e.status] += 1
        counts["entries"] += 1
        for group, key in (("language",e.language),("directory",str(Path(e.path).parent)),("classification",e.classification)):
            groups[group][key][e.status] += 1
        if e.source and e.status in {"read_error","preserved"}:
            counts["in_scope_source"] += 1
        if not e.digest:
            continue
        data = store.archive.content(e.digest)
        if len(data) != e.size or sha256(data).hexdigest() != e.digest:
            fail(e.path, "source object digest or length mismatch")
        elif disk and e.source:
            try:
                equal = data == read_bytes(root, physical_path(e.path))
            except OSError:
                equal = False
            if equal:
                counts["source_exact"] += 1
            else:
                fail(e.path, "source round-trip mismatch")
        if not e.source:
            continue
        counts["source_preserved"] += 1
        t = _tree(store, e)
        if t is None or t["packed"] is None:
            counts["unparsed_source_files"] += 1
            continue
        counts["syntax_nodes"] += t["nodes"]
        counts["gaps"] += t["gaps"]
        counts["parser_error_nodes"] += t["errors"]
        counts["files_with_diagnostics"] += int(bool(t["diagnostic"]))
        if syntax:
            try:
                rows, gaps = unpack(t["packed"])
                validate(rows, gaps, len(data))
                if reparse:
                    replay(rows, parse_bytes(LANGUAGE_CONFIGS[e.language].grammar,data))
                    counts["replayed_nodes"] += len(rows)
                if (len(rows), len(gaps), sum(bool(r[5] & 6) for r in rows)) != (t["nodes"],t["gaps"],t["errors"]):
                    fail(e.path, "syntax receipt mismatch")
                evidence = site_evidence(store, e.path)
                for item in facts(rows, data, LANGUAGE_CONFIGS[e.language]):
                    if item["kind"] == "call":
                        decision = evidence.pop((item["start"], item["end"]), {})
                        outcomes[decision.get("outcome","unresolved")] += 1
                if evidence:
                    fail(e.path, "raw call without canonical syntax site")
            except (GrammarUnavailable, ValueError, TypeError, IndexError, zlib.error) as exc:
                fail(e.path, str(exc))
    integrity = store.integrity_check()
    integrity["sqlite"] = [r[0] for r in conn.execute("PRAGMA integrity_check")]
    inverse = dict(REVERSE_EDGE_TYPE)
    inverse.update({v:k for k,v in inverse.items()})
    for edge, reverse in inverse.items():
        count = conn.execute("SELECT count(*) FROM edges e WHERE type=? AND NOT EXISTS "
                             "(SELECT 1 FROM edges r WHERE r.src=e.dst AND r.dst=e.src AND r.type=? "
                             "AND r.weight=e.weight AND r.confidence=e.confidence AND r.tier IS e.tier)",
                             (edge,reverse)).fetchone()[0]
        if count:
            fail("", f"{edge}: {count} missing or inconsistent inverses")
    bad_ranges = conn.execute(
        "SELECT count(*) FROM nodes n JOIN files f ON n.file_id=f.id WHERE n.type IN ('Function','UIElement') "
        "AND (n.start_byte IS NULL OR n.end_byte IS NULL OR n.start_byte<0 "
        "OR n.end_byte<n.start_byte OR n.end_byte>f.size_bytes)").fetchone()[0]
    if bad_ranges:
        fail("", f"{bad_ranges} invalid declaration or UI byte ranges")
    mismatch = conn.execute("SELECT count(*) FROM files f LEFT JOIN inventory i ON i.snapshot=? AND i.path=f.path "
                            "WHERE i.digest IS NOT f.sha256", (current,)).fetchone()[0]
    if mismatch:
        fail("", f"{mismatch} file hashes disagree with current manifest")
    missing = conn.execute(
        "SELECT count(*) FROM inventory i LEFT JOIN files f ON i.path=f.path "
        "WHERE i.snapshot=? AND i.digest IS NOT NULL AND i.size<=? AND f.id IS NULL",
        (current, MAX_FILE_BYTES),
    ).fetchone()[0]
    if missing:
        fail("", f"{missing} eligible inventory entries lack projection file nodes")
    if syntax:
        call_total = conn.execute(
            "SELECT coalesce(sum(t.calls),0) FROM inventory i JOIN syntax_trees t USING(digest,language) "
            "WHERE i.snapshot=? AND i.language!='text' AND t.configuration=?",
            (current, snap["configuration"]),
        ).fetchone()[0]
        if sum(outcomes.values()) != call_total:
            fail("", f"{sum(outcomes.values())} represented call outcomes for {call_total} archived sites")
    wrong_types = conn.execute("""SELECT count(*) FROM edges e JOIN nodes s ON e.src=s.id JOIN nodes d ON e.dst=d.id
        WHERE CASE e.type WHEN 'CALLS' THEN s.type!='Function' OR d.type!='Function'
          WHEN 'CALLED_BY' THEN s.type!='Function' OR d.type!='Function'
          WHEN 'DEFINES' THEN s.type!='File' OR d.type!='Function' OR s.file_id!=d.file_id
          WHEN 'DEFINED_BY' THEN s.type!='Function' OR d.type!='File' OR s.file_id!=d.file_id
          WHEN 'RENDERS' THEN s.type!='Function' OR d.type!='Function'
          WHEN 'RENDERED_BY' THEN s.type!='Function' OR d.type!='Function'
          WHEN 'UI_BINDS_HANDLER' THEN s.type!='UIElement' OR d.type!='Function'
          WHEN 'HANDLER_BOUND_BY' THEN s.type!='Function' OR d.type!='UIElement'
          WHEN 'FETCHES_API_ROUTE' THEN s.type!='Function' OR d.type!='Function'
          WHEN 'HANDLES_ROUTE' THEN s.type!='Function' OR d.type!='Function'
          ELSE e.type NOT IN ('IMPORTS','IMPORTED_BY','GIT_CO_CHANGE') OR s.type!='File' OR d.type!='File' END""").fetchone()[0]
    if wrong_types:
        fail("", f"{wrong_types} illegal edge types or endpoints")
    unsupported_edges = conn.execute("""SELECT count(*) FROM edges e WHERE e.type='CALLS' AND NOT EXISTS (
        SELECT 1 FROM raw_calls c WHERE c.caller_node_id=e.src AND c.target=e.dst AND c.rule=e.tier)""").fetchone()[0]
    if unsupported_edges:
        fail("", f"{unsupported_edges} calls lack supporting evidence")
    web_types = (*WEB_EDGES, *WEB_EDGES.values())
    marks = ",".join("?" for _ in web_types)
    missing_web_sites = conn.execute(
        f"SELECT count(*) FROM edges e WHERE e.type IN ({marks}) "
        "AND NOT EXISTS (SELECT 1 FROM web_edge_sites w WHERE w.edge_id=e.id)", web_types,
    ).fetchone()[0]
    invalid_web_sites = conn.execute(
        "SELECT count(*) FROM web_edge_sites w JOIN files f ON f.id=w.file_id "
        "WHERE w.start_byte<0 OR w.start_byte>=w.end_byte OR w.end_byte>f.size_bytes "
        "OR (json_extract(w.details,'$.registration_file') IS NOT NULL AND NOT EXISTS ("
        "SELECT 1 FROM files target WHERE target.path=json_extract(w.details,'$.registration_file') "
        "AND json_extract(w.details,'$.registration_span[0]')>=0 "
        "AND json_extract(w.details,'$.registration_span[0]')<json_extract(w.details,'$.registration_span[1]') "
        "AND json_extract(w.details,'$.registration_span[1]')<=target.size_bytes))"
    ).fetchone()[0]
    if missing_web_sites or invalid_web_sites:
        fail("", f"{missing_web_sites} web edges without evidence, {invalid_web_sites} invalid web spans")
    invalid_compiler_sites = conn.execute("""
        SELECT count(*) FROM compiler_sites c LEFT JOIN inventory src
          ON src.snapshot=c.snapshot AND src.path=c.path
        LEFT JOIN inventory dst ON dst.snapshot=c.snapshot
          AND dst.path=json_extract(c.declaration,'$[0]')
        WHERE c.snapshot=? AND (
          src.digest IS NULL OR c.start<0 OR c.start>=c.end OR c.end>src.size OR
          (c.declaration!='null' AND (
            dst.digest IS NULL OR json_extract(c.declaration,'$[1]') IS NULL OR
            json_extract(c.declaration,'$[1]')<0 OR json_extract(c.declaration,'$[2]') IS NULL OR
            json_extract(c.declaration,'$[1]')>=json_extract(c.declaration,'$[2]') OR
            json_extract(c.declaration,'$[2]')>dst.size))
        )
    """, (current,)).fetchone()[0]
    if invalid_compiler_sites:
        fail("", f"{invalid_compiler_sites} compiler sites have invalid source or target spans")
    return dict(version=1, snapshot=current, counts=dict(counts), groups=groups, outcomes=outcomes,
                integrity=integrity, failures=failures,
                valid=not failures and integrity["sqlite"]==["ok"] and not any(v for k,v in integrity.items() if k!="sqlite"))
