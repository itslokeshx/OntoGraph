"""Measure one generated workload per process to keep RSS measurements local."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import resource
import subprocess
import sys
import time

from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from scripts.evaluate_stage01 import environment
from scripts.make_synthetic_repo import generate_synthetic_repo


def measure(fn):
    start=time.perf_counter()
    result=fn()
    return result,(time.perf_counter()-start)*1000


def workload(root, size):
    path=root/f"src-{size}"
    if path.exists():
        raise FileExistsError(path)
    generate_synthetic_repo(path,size,with_git=False)
    db=root/f"scale-{size}.db"
    result,full=measure(lambda:index_repo(path,db,mine_cochange=False))
    noop_stats,noop=measure(lambda:index_repo(path,db,mine_cochange=False))
    assert noop_stats.noop
    core=path/"pkg0/core_shared.py"
    core.write_bytes(core.read_bytes().replace(b" * 2",b" * 3"))
    _,edit=measure(lambda:index_repo(path,db,mine_cochange=False))
    core.rename(path/"pkg0/renamed_core.py")
    _,rename=measure(lambda:index_repo(path,db,mine_cochange=False))
    (path/"pkg0/renamed_core.py").unlink()
    _,delete=measure(lambda:index_repo(path,db,mine_cochange=False))
    with GraphStore.open(db) as store:
        manifest=store.archive.manifest(result.snapshot)
        def reconstruct():
            for e in manifest:
                data=store.archive.source(result.snapshot,e.path)
                assert sha256(data).hexdigest()==e.digest
        _,source=measure(reconstruct)
        nodes,lookup=measure(lambda:store.find_functions("compute_p0_m0"))
        _,neighbors=measure(lambda:store.neighbors(nodes[0].id, ["CALLS"]))
        _,export=measure(store.canonical_dump)
        storage=store._conn.execute("SELECT sum(length(content)) FROM source_objects").fetchone()[0]
        syntax=store._conn.execute("SELECT sum(length(packed)) FROM syntax_trees").fetchone()[0]
    rss=resource.getrusage(resource.RUSAGE_SELF)
    return dict(files=size,initial_snapshot=result.snapshot,full_ms=full,noop_ms=noop,edit_ms=edit,
                rename_file_ms=rename,delete_ms=delete,source_verify_ms=source,symbol_lookup_ms=lookup,
                neighbors_ms=neighbors,export_ms=export,archive_bytes=storage,syntax_bytes=syntax,
                database_bytes=db.stat().st_size,peak_rss_kib=rss.ru_maxrss,
                input_blocks=rss.ru_inblock,output_blocks=rss.ru_oublock,user_cpu_s=rss.ru_utime,
                system_cpu_s=rss.ru_stime,full_stages=result.timings,environment=environment())


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--size",type=int)
    p.add_argument("--output",type=Path,default=Path("reports/stage01/scale"))
    a=p.parse_args();a.root.mkdir(parents=True,exist_ok=True);a.output.mkdir(parents=True,exist_ok=True)
    if a.size:
        r=workload(a.root,a.size)
        (a.output/f"{a.size}.json").write_text(json.dumps(r,indent=2)+"\n")
    else:
        for n in (100,250,500,1000,5000):
            subprocess.run([sys.executable,"-m","scripts.profile_stage01",*sys.argv[1:],"--size",str(n)],check=True)
