"""Optional declaration evidence from an explicitly supplied host TypeScript installation."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Protocol

from indexer.models import StageError


class SemanticProvider(Protocol):
    def identity(self) -> str: ...
    def analyze(self, sources: dict[str, str]) -> dict: ...


@dataclass
class TypeScriptProvider:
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


def refresh_provider(store, snapshot, provider: SemanticProvider):
    entries = store.archive.manifest(snapshot)
    docs = {}
    skipped = []
    for entry in entries:
        if entry.digest and entry.language in {"javascript","typescript","tsx"}:
            try:
                docs[entry.path] = store.archive.content(entry.digest).decode("utf8")
            except UnicodeDecodeError:
                skipped.append(entry.path)
    report = provider.analyze(docs)
    store._conn.execute("DELETE FROM compiler_sites WHERE snapshot=?", (snapshot,))
    store._conn.executemany("INSERT INTO compiler_sites VALUES (?,?,?,?,?)",
                            ((snapshot, path, start, end, json.dumps(target))
                             for path,start,end,target in report["sites"]))
    store.set_meta("provider_result", json.dumps({"version":report["version"],"files":len(docs),
                                                  "skipped_encoding":skipped, "sites":len(report["sites"])}))
