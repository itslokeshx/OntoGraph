import concurrent.futures
import multiprocessing
import os
from pathlib import Path
import random
import signal
import sqlite3
import subprocess

import pytest

from indexer.audit import audit
from indexer.export import digest
from indexer.graph_store import GraphStore
from indexer.indexer import index_repo
from indexer.models import StageError


def fingerprint(root, db, jobs=1):
    index_repo(root,db,jobs=jobs,mine_cochange=False)
    with GraphStore.open(db) as store:
        return digest(store)


def terminate_in_resolver(repo, db):
    import indexer.indexer as indexer
    def terminate(*args, **kwargs):
        os.kill(os.getpid(),signal.SIGKILL)
    indexer.resolve_scope=terminate
    index_repo(repo,db,force=True,mine_cochange=False)


def test_real_process_death_and_concurrent_writers(tmp_path):
    root=tmp_path/"repo";root.mkdir()
    for i in range(4):
        (root/f"m{i}.py").write_text(f"def f{i}(x):\n    return x + {i}\n")
    db=tmp_path/"published"
    initial=fingerprint(root,db)
    (root/"m0.py").write_text("from m1 import f1\ndef f0(): return f1(2)\n")
    child=multiprocessing.get_context("fork").Process(target=terminate_in_resolver,args=(root,db))
    child.start();child.join(10)
    assert child.exitcode==-signal.SIGKILL
    with GraphStore.open(db) as s:
        assert digest(s)==initial
    with concurrent.futures.ProcessPoolExecutor(2) as pool:
        results=list(pool.map(fingerprint,[root,root],[db,db]))
    assert results[0]==results[1]==fingerprint(root,tmp_path/"fresh",4)
    assert results[0]!=initial


def test_seeded_mutations_equal_full_archive_at_each_step(tmp_path):
    root=tmp_path/"repo";root.mkdir()
    db=tmp_path/"inc"
    rng=random.Random(148)
    for i in range(12):
        path=root/f"mod{rng.randrange(3)}.ts"
        action=rng.randrange(4)
        if action==0 and path.exists():
            path.unlink()
        elif action==1 and path.exists():
            path.rename(root/f"move{i}.ts")
        elif action==2:
            (root/"tsconfig.json").write_text('{"compilerOptions":{"baseUrl":".","paths":{"@m":["mod2"]}}}')
            path.write_text('import {paint} from "@m";\nexport const render = () => paint();')
        else:
            path.write_text("export function paint() {return "+str(i)+";}")
        a=fingerprint(root,db,2)
        assert a==fingerprint(root,tmp_path/f"full{i}",4)


def test_seeded_arbitrary_bytes_and_bom_roundtrip(tmp_path):
    root=tmp_path/"repo";root.mkdir()
    rng=random.Random(9)
    for i in range(20):
        (root/f"{i}.py").write_bytes(rng.randbytes(i*12))
    db=tmp_path/"db";index_repo(root,db,mine_cochange=False)
    with GraphStore.open(db) as store:
        report=audit(store,root,reparse=True)
        assert report["valid"],report["failures"]
        assert report["counts"]["source_exact"]==20
        assert report["counts"]["syntax_nodes"]==report["counts"]["replayed_nodes"]


def test_read_errors_and_changed_files_at_publication(tmp_path,monkeypatch):
    from indexer import indexer
    root=tmp_path/"repo";root.mkdir();path=root/"a.py";path.write_text("f(1)")
    db=tmp_path/"db";before=fingerprint(root,db)
    path.write_text("f(2)")
    old_resolve=indexer.resolve_scope
    def change(*args,**kwargs):
        result=old_resolve(*args,**kwargs)
        path.write_text("f(3)")
        return result
    monkeypatch.setattr(indexer,"resolve_scope",change)
    with pytest.raises(StageError,match="working tree changed"):
        index_repo(root,db,mine_cochange=False)
    with GraphStore.open(db) as store:
        assert digest(store)==before


def test_git_inventory_boundary_and_path_bytes(tmp_path):
    root=tmp_path/"root";root.mkdir()
    subprocess.run(["git","init","-q"],cwd=root,check=True)
    (root/".gitignore").write_text("ignored.py\n")
    (root/"ignored.py").write_text("f()")
    (root/"missing.py").touch()
    subprocess.run(["git","add","missing.py"],cwd=root,check=True)
    (root/"missing.py").unlink()
    outside=tmp_path/"private";outside.mkdir();(outside/"Cargo.toml").write_text("secret")
    (root/"Cargo.toml").write_text('[workspace]\nmembers=["../private", "linked"]')
    (root/"linked").symlink_to(outside)
    key=os.fsdecode(b"x\xff.py")
    (root/"pkg").mkdir()
    (root/"pkg"/key).write_bytes(b"f()\n")
    (root/"pkg"/"~bytes~78ff2e7079").write_bytes(b"literal")
    db=tmp_path/"db";index_repo(root,db,mine_cochange=False)
    with GraphStore.open(db) as s:
        entries=s.archive.manifest(s.get_meta("snapshot"))
        assert {e.reason for e in entries}>={"gitignore","tracked_missing","symlink"}
        encoded=next(e for e in entries if e.path=="pkg/~bytes~78ff2e7079")
        assert len({e.path for e in entries if e.path.startswith("pkg/")})==2
        assert s.archive.source(s.get_meta("snapshot"),encoded.path)==b"f()\n"
        assert s._conn.execute("SELECT COUNT(*) FROM source_objects WHERE content=?",(b"secret",)).fetchone()[0]==0


def test_failed_schema_upgrade_and_backup(tmp_path, monkeypatch):
    from indexer import indexer
    root=tmp_path/"repo";root.mkdir();(root/"a.py").write_text("f()")
    db=tmp_path/"old"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT)")
        c.executemany("INSERT INTO meta VALUES (?,?)",[("schema_version","3"),("repo_root",str(root))])
    def fail(*args,**kwargs):
        raise OSError("injected storage failure")
    with monkeypatch.context() as m:
        m.setattr(indexer,"resolve_scope",fail)
        with pytest.raises(OSError):
            index_repo(root,db,force=True,mine_cochange=False)
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]=="3"
    index_repo(root,db,force=True,mine_cochange=False)
    for backup in tmp_path.glob("old.backup-*.sqlite"):
        with sqlite3.connect(backup) as c:
            assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]=="3"
    assert list(tmp_path.glob("old.backup-*.sqlite"))
