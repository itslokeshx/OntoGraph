"""Optional declaration evidence from an explicitly supplied host TypeScript installation."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import ClassVar, Protocol, Sequence

from indexer.models import StageError


class SemanticProvider(Protocol):
    name: str
    languages: frozenset[str]
    def identity(self) -> str: ...
    def analyze(self, sources: dict[str, str]) -> dict: ...


@dataclass
class TypeScriptProvider:
    name: ClassVar[str] = "typescript"
    languages: ClassVar[frozenset[str]] = frozenset({"javascript", "typescript", "tsx"})
    compiler: Path
    root: Path

    def __post_init__(self):
        self.compiler = self.compiler.resolve(strict=True)
        if self.compiler.is_relative_to(self.root) or not self.compiler.is_file():
            raise StageError("provider", "supply a trusted TypeScript compiler file outside the indexed checkout")

    def identity(self) -> str:
        return "typescript:" + sha256(self.compiler.read_bytes()).hexdigest()

    def analyze(self, sources: dict[str, str]) -> dict:
        node = shutil.which("node")
        if not node or Path(node).resolve().is_relative_to(self.root):
            raise StageError("provider", "trusted Node runtime unavailable")
        script = Path(__file__).with_name("typescript_provider.cjs").resolve()
        try:
            proc = subprocess.run([node, "--max-old-space-size=1024", str(script), str(self.compiler)],
                                  input=json.dumps(sources).encode(), capture_output=True, cwd=script.parent,
                                  timeout=90, env={"PATH":os.defpath, "LANG":"C"})
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise StageError("provider", type(exc).__name__) from exc
        if proc.returncode:
            raise StageError("provider", f"TypeScript compiler exited with code {proc.returncode}")
        return json.loads(proc.stdout)


def java_declarations(executable: Path, sources: dict[str, str]) -> tuple[str, list[tuple]]:
    """Analyze copies with an empty classpath and annotation processing disabled."""
    helper = Path(__file__).with_name("JavaCalls.java").resolve()
    with TemporaryDirectory(prefix="ontograph-javac-") as scratch:
        base = Path(scratch)
        root, empty = base / "source", base / "empty"
        empty.mkdir()
        paths = []
        for name, source in sorted(sources.items()):
            path = Path(name)
            if path.is_absolute() or ".." in path.parts:
                raise StageError("provider", "invalid archived Java path")
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(source.encode("utf-8"))
            paths.append(base64.b64encode(name.encode("utf-8")).decode("ascii"))
        try:
            proc = subprocess.run(
                [str(executable), "-Xmx1g", "-Dfile.encoding=UTF-8", str(helper), str(root), str(empty)],
                input="\n".join(paths).encode("ascii"), capture_output=True, cwd=base,
                timeout=90, env={"PATH": os.defpath, "LANG": "C"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise StageError("provider", f"javac: {type(exc).__name__}") from exc
        if proc.returncode:
            raise StageError("provider", f"javac helper exited with code {proc.returncode}")
    try:
        version, *lines = proc.stdout.decode("utf-8").splitlines()
        records = []
        for row in lines:
            path, start, end, target, line, name, first, last, site_end, kind, valid = row.split("\t")
            path, target, name = (base64.b64decode(value, validate=True).decode("utf-8") for value in (path, target, name))
            records.append((path, int(start), int(end), target, int(line), name,
                            int(first), int(last), int(site_end), kind, valid == "true"))
    except ValueError as exc:
        raise StageError("provider", "invalid javac declaration receipt") from exc
    return version, records


@dataclass
class JavaProvider:
    name: ClassVar[str] = "javac"
    languages: ClassVar[frozenset[str]] = frozenset({"java"})
    executable: Path
    root: Path

    def __post_init__(self):
        self.executable = self.executable.resolve()
        if self.executable.is_relative_to(self.root) or not os.access(self.executable, os.X_OK) or not self.executable.is_file():
            raise StageError("provider", "supply a trusted JDK java executable outside the indexed checkout")

    def identity(self) -> str:
        digest = sha256(self.executable.read_bytes())
        release = self.executable.parent.parent / "release"
        if release.is_file():
            digest.update(release.read_bytes())
        return "javac:" + digest.hexdigest()

    def analyze(self, sources: dict[str, str]) -> dict:
        version, declarations = java_declarations(self.executable, sources) if sources else (None, [])
        sites = [
            (path, start, site_end, [target, first, last, line, kind, None])
            for path, start, _, target, line, _, first, last, site_end, kind, valid in declarations if valid
        ]
        return {"version": version, "sites": sites}


def refresh_providers(store, snapshot, providers: Sequence[SemanticProvider], previous: str | None):
    # The providers consume only archived language sources. Reuse results when
    # those inputs and the analysis configuration are identical.
    if previous == snapshot:
        return
    entries = store.archive.manifest(snapshot)
    old_result = json.loads(store.get_meta("provider_result") or "{}").get("providers", {})
    store._conn.execute("DELETE FROM compiler_sites WHERE snapshot=?", (snapshot,))
    summaries = {}
    for provider in providers:
        inputs = [(entry.path, entry.digest, entry.language) for entry in entries
                  if entry.digest and entry.language in provider.languages]
        languages = sorted(provider.languages)
        marks = ",".join("?" for _ in languages)
        if previous and provider.name in old_result:
            prior_inputs = list(map(tuple, store._conn.execute(
                f"SELECT path,digest,language FROM inventory WHERE snapshot=? "
                f"AND language IN ({marks}) AND digest IS NOT NULL ORDER BY path",
                (previous, *languages),
            )))
            if prior_inputs == inputs:
                store._conn.execute(
                    f"INSERT INTO compiler_sites SELECT ?,c.path,c.start,c.end,c.declaration FROM compiler_sites c "
                    f"JOIN inventory i USING(snapshot,path) WHERE c.snapshot=? AND i.language IN ({marks})",
                    (snapshot, previous, *languages),
                )
                summaries[provider.name] = old_result[provider.name]
                continue
        docs = {}
        skipped = []
        for path, content_hash, _ in inputs:
            if provider.name == "javac" and not path.endswith(".java"):
                skipped.append(path)
                continue
            try:
                docs[path] = store.archive.content(content_hash).decode("utf8")
            except UnicodeDecodeError:
                skipped.append(path)
        report = provider.analyze(docs)
        store._conn.executemany(
            "INSERT INTO compiler_sites VALUES (?,?,?,?,?)",
            ((snapshot, path, start, end, json.dumps(target)) for path, start, end, target in report["sites"]),
        )
        summaries[provider.name] = {"version": report["version"], "files": len(docs),
                                    "skipped_encoding": skipped, "sites": len(report["sites"])}
    result = summaries.get("typescript", {}) | {"providers": summaries}
    store.set_meta("provider_result", json.dumps(result))
