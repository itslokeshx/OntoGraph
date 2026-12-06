"""Deterministic portable snapshot records and separate, trusted compact projection."""
from hashlib import sha256
import base64
import json

from indexer.audit import file_view
from indexer.models import TRUSTED_EDGE_CONFIDENCE


def projection(store):
    result = store.canonical_dump()
    result["edges"] = [e for e in result["edges"] if e[4] >= TRUSTED_EDGE_CONFIDENCE]
    declarations = []
    for row in store._conn.execute(
            "SELECT path,start,end,declaration FROM compiler_sites WHERE snapshot=? AND declaration!='null' "
            "ORDER BY path,start,end",(store.get_meta("snapshot"),)):
        target = json.loads(row[3])
        edge = {"site": list(row[:3]), "declaration": target[:3], "kind": target[4]}
        if len(target) > 6:
            edge["site_kind"] = target[6]
        declarations.append(edge)
    return {"compiler_declaration_edges":declarations,"version":1,"snapshot":store.get_meta("snapshot"),"policy":"structural-resolver/trusted",
            "nodes_and_edges":result}


def records(store, *, embed=False):
    current = store.get_meta("snapshot")
    row = store._conn.execute("SELECT * FROM snapshots WHERE id=?",(current,)).fetchone()
    yield {"record":"snapshot","version":1,**dict(row)}
    for entry in store.archive.manifest(current):
        view = file_view(store,entry,syntax=embed,identifiers=embed)
        if entry.digest and embed:
            view["source_base64"] = base64.b64encode(store.archive.content(entry.digest)).decode("ascii")
        yield {"record":"file",**view}
    yield {"record":"structural_projection",**store.canonical_dump()}


def digest(store):
    h = sha256()
    for record in records(store,embed=True):
        h.update(json.dumps(record,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode()+b"\n")
    return h.hexdigest()
