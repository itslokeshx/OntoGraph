"""Read-only ontology access and a versioned, transactional retrieval index."""

from collections import defaultdict
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
import json
import os
import re
from struct import pack
import sqlite3

import numpy as np

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
CONFIG = "bm25-fields-v1/token-ids-v1/" + REVISION
HISTORY_BYTES = 128 * 1024 * 1024
BATCH_HISTORY_BYTES = 64 * 1024 * 1024


def terms(text):
    for identifier in re.findall(r"[^\W]+", text, re.UNICODE):
        yield identifier.casefold()
        parts = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", identifier)
        parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", parts)
        for part in parts.replace("_", " ").split():
            if part.casefold() != identifier.casefold():
                yield part.casefold()


class MiniLM:
    config = CONFIG

    def __init__(self, offline=True):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(
            MODEL, revision=REVISION, device="cpu", local_files_only=offline
        )
        self.model.eval()
        self.tokenizer = self.model.tokenizer

    def chunk_batches(self, path, text):
        tokenizer = self.tokenizer
        prefix = tokenizer.encode(path, add_special_tokens=False)[:48]
        size = (
            self.model.max_seq_length
            - len(prefix)
            - tokenizer.num_special_tokens_to_add()
        )
        ids = tokenizer.encode(
            text, add_special_tokens=False, truncation=False, verbose=False
        )
        starts = range(0, max(1, len(ids)), size)
        for i in range(0, len(starts), 16):
            yield [
                [
                    tokenizer.cls_token_id,
                    *prefix,
                    *ids[s : s + size],
                    tokenizer.sep_token_id,
                ]
                for s in starts[i : i + 16]
            ]

    def encode_batch(self, inputs):
        import torch

        batch = self.tokenizer.pad(
            {"input_ids": inputs}, return_tensors="pt", verbose=False
        )
        with torch.inference_mode():
            vectors = self.model(dict(batch))["sentence_embedding"]
            return torch.nn.functional.normalize(vectors, dim=1).cpu().numpy()

    def encode_chunks(self, path, text):
        for inputs in self.chunk_batches(path, text):
            yield from self.encode_batch(inputs)

    def encode_cached_chunks(self, path, text, cache):
        for inputs in self.chunk_batches(path, text):
            key = sha256()
            for row in inputs:
                key.update(pack(f"<{len(row) + 1}I", len(row), *row))
            input_sha = key.hexdigest()
            embedding = checked_embedding(
                cache.execute(
                    "SELECT embedding,checksum FROM embedding_batches WHERE input_sha=?",
                    (input_sha,),
                ).fetchone()
            )
            if embedding is not None and len(embedding[0]) == len(inputs) * 1536:
                yield from np.frombuffer(embedding[0], dtype="<f4").reshape(-1, 384)
                continue
            batch = self.encode_batch(inputs).astype("<f4", copy=False)
            blob = batch.tobytes()
            cache.execute(
                "INSERT OR REPLACE INTO embedding_batches(input_sha,embedding,checksum) VALUES(?,?,?)",
                (input_sha, blob, sha256(blob).hexdigest()),
            )
            yield from batch

    def query(self, text):
        return self.model.encode(
            text, normalize_embeddings=True, show_progress_bar=False
        )


DDL = (
    "CREATE TABLE IF NOT EXISTS metadata(k TEXT PRIMARY KEY,v TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS docs(path TEXT PRIMARY KEY,digest TEXT,embedding BLOB,checksum TEXT)",
    "CREATE VIRTUAL TABLE IF NOT EXISTS postings USING fts5(path UNINDEXED, filename, symbols, body)",
    "CREATE TABLE IF NOT EXISTS links(src TEXT,dst TEXT,kind TEXT,weight REAL,PRIMARY KEY(src,dst,kind))",
    "CREATE TABLE IF NOT EXISTS embedding_history(id INTEGER PRIMARY KEY, input_sha TEXT UNIQUE, embedding BLOB NOT NULL, checksum TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS embedding_batches(id INTEGER PRIMARY KEY, input_sha TEXT UNIQUE, embedding BLOB NOT NULL, checksum TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS centrality(path TEXT PRIMARY KEY,score REAL)",
)


@contextmanager
def ontology(path):
    with closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        yield db


def pagerank(paths, links, seeds=None, iterations=30):
    if not paths:
        return {}
    seed = seeds or dict.fromkeys(paths, 1.0)
    total = sum(seed.values())
    bias = {p: seed.get(p, 0.0) / total for p in paths}
    scores = bias.copy()
    outgoing = defaultdict(float)
    for a, b, w in links:
        outgoing[a] += w
    for _ in range(iterations):
        dangling = sum(scores[p] for p in paths if not outgoing[p])
        nxt = {p: (0.15 + 0.85 * dangling) * bias[p] for p in paths}
        for a, b, w in links:
            nxt[b] += 0.85 * scores[a] * w / outgoing[a]
        scores = nxt
    return scores


def sidecar(path):
    path = Path(path).resolve()
    with ontology(path) as graph:
        root = Path(
            graph.execute("SELECT value FROM meta WHERE key='repo_root'").fetchone()[0]
        )
    if path.is_relative_to(root):
        folder = (
            Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ontograph"
        )
        folder.mkdir(parents=True, exist_ok=True)
        if folder.resolve().is_relative_to(root):
            raise ValueError("Set XDG_CACHE_HOME outside the indexed checkout")
        return folder / (sha256(str(path).encode()).hexdigest() + ".features.db")
    return Path(str(path) + ".features.db")


def checked_embedding(row):
    if row:
        blob, checksum = row
        if blob and len(blob) % 1536 == 0 and sha256(blob).hexdigest() == checksum:
            return blob, checksum
    return None


def trim_embeddings(cache, table, max_bytes):
    cache.execute(
        f"""
        DELETE FROM {table} WHERE id IN (
            SELECT id FROM (
                SELECT id, sum(length(embedding)) OVER (ORDER BY id DESC) AS bytes
                FROM {table}
            ) WHERE bytes > ?
        )
        """,
        (max_bytes,),
    )


def synchronize(path, encoder):
    path = Path(path).resolve()
    target = sidecar(path)
    if target.is_symlink() or target.exists() and target.samefile(path):
        raise ValueError("Unsafe feature sidecar path")
    with ontology(path) as graph, closing(sqlite3.connect(target, timeout=60)) as cache:
        cache.execute("PRAGMA journal_mode=WAL")
        cache.execute("BEGIN IMMEDIATE")
        for statement in DDL:
            cache.execute(statement)
        meta = dict(graph.execute("SELECT key,value FROM meta"))
        old = dict(cache.execute("SELECT k,v FROM metadata"))
        identity = json.dumps(
            [
                str(path),
                meta["repo_root"],
                meta["analysis_configuration"],
                encoder.config,
            ]
        )
        if old.get("identity") != identity:
            for table in (
                "docs",
                "postings",
                "links",
                "centrality",
                "metadata",
                "embedding_history",
                "embedding_batches",
            ):
                cache.execute("DELETE FROM " + table)
        saved = {}
        for p, digest, blob, checksum in cache.execute(
            "SELECT path,digest,embedding,checksum FROM docs"
        ):
            saved[p] = digest if checked_embedding((blob, checksum)) else None
        paths = {}
        updated = 0
        encode_cached = getattr(encoder, "encode_cached_chunks", None)
        for file_id, p, digest in graph.execute(
            """
                SELECT f.id,i.path,i.digest FROM inventory i LEFT JOIN files f ON f.path=i.path
                WHERE i.snapshot=? AND i.digest IS NOT NULL ORDER BY i.path
            """,
            (meta["snapshot"],),
        ):
            paths[p] = digest
            if saved.get(p) == digest:
                continue
            raw = graph.execute(
                "SELECT content FROM source_objects WHERE digest=?", (digest,)
            ).fetchone()[0]
            if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
                body = raw.decode("utf-32", "replace")
            elif raw.startswith((b"\xfe\xff", b"\xff\xfe")):
                body = raw.decode("utf-16", "replace")
            elif b"\x00" in raw:
                paths.pop(p)
                continue
            else:
                body = raw.decode("utf-8", "replace")
            symbols = "\n".join(
                " ".join(row)
                for row in graph.execute(
                    "SELECT qualified_name,signature FROM nodes WHERE file_id=? AND type!='File' ORDER BY start_byte",
                    (file_id,),
                )
            )
            lexical = [" ".join(terms(x)) for x in (p, symbols, body)]
            cache.execute("DELETE FROM postings WHERE path=?", (p,))
            cache.execute("INSERT INTO postings VALUES(?,?,?,?)", (p, *lexical))
            text = symbols + "\n" + body
            input_hash = sha256(p.encode("utf-8", "surrogatepass") + b"\0")
            input_hash.update(text.encode("utf-8"))
            input_sha = input_hash.hexdigest()
            embedding = checked_embedding(
                cache.execute(
                    "SELECT embedding,checksum FROM embedding_history WHERE input_sha=?",
                    (input_sha,),
                ).fetchone()
            )
            if embedding is None:
                chunks = (
                    encode_cached(p, text, cache)
                    if encode_cached is not None
                    else encoder.encode_chunks(p, text)
                )
                vectors = np.asarray(list(chunks), dtype="<f4")
                if (
                    vectors.ndim != 2
                    or not vectors.shape[0]
                    or vectors.shape[1] != 384
                    or not np.isfinite(vectors).all()
                ):
                    raise ValueError("Invalid encoder output")
                blob = vectors.tobytes()
                embedding = blob, sha256(blob).hexdigest()
                cache.execute(
                    "INSERT OR REPLACE INTO embedding_history(input_sha,embedding,checksum) VALUES(?,?,?)",
                    (input_sha, *embedding),
                )
            cache.execute(
                "INSERT OR REPLACE INTO docs VALUES(?,?,?,?)",
                (p, digest, *embedding),
            )
            updated += 1
        for p in saved.keys() - paths.keys():
            cache.execute("DELETE FROM docs WHERE path=?", (p,))
            cache.execute("DELETE FROM postings WHERE path=?", (p,))
        links = [(a, b, k, w) for a, b, k, w in graph.execute("""
            SELECT f.path,g.path,e.type,max(e.confidence*e.weight)
            FROM edges e JOIN nodes n ON n.id=e.src JOIN nodes m ON m.id=e.dst
            JOIN files f ON f.id=n.file_id JOIN files g ON g.id=m.file_id
            WHERE e.confidence>=0.5 AND f.id!=g.id GROUP BY f.path,g.path,e.type ORDER BY 1,2,3
        """) if a in paths and b in paths and w > 0]
        signature = sha256(json.dumps([sorted(paths), links]).encode()).hexdigest()
        if old.get("graph") != signature or old.get("identity") != identity:
            cache.execute("DELETE FROM links")
            cache.executemany("INSERT INTO links VALUES(?,?,?,?)", links)
            cache.execute("DELETE FROM centrality")
            scores = pagerank(paths, [(a, b, w) for a, b, _, w in links])
            cache.executemany("INSERT INTO centrality VALUES(?,?)", scores.items())
        cache.executemany(
            "INSERT OR REPLACE INTO metadata VALUES(?,?)",
            [
                ("identity", identity),
                ("graph", signature),
                ("snapshot", meta["snapshot"]),
            ],
        )
        if updated:
            trim_embeddings(cache, "embedding_history", HISTORY_BYTES)
            trim_embeddings(cache, "embedding_batches", BATCH_HISTORY_BYTES)
        cache.commit()
        return updated
