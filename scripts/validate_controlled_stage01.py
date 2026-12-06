"""Compile or parse the generated controlled libraries without running fixture code."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from scripts.evaluate_stage01 import environment


def files(root: Path, suffix: str) -> list[str]:
    return [str(path) for path in sorted(root.rglob(f"*.{suffix}"))]


def run() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("controlled", type=Path)
    parser.add_argument("--go", type=Path, required=True)
    parser.add_argument("--typescript-cli", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    controlled = args.controlled.resolve()
    results = {}
    env = {**os.environ, "GOTOOLCHAIN": "local", "GOPROXY": "off", "GOSUMDB": "off"}
    with TemporaryDirectory(prefix="ontograph-fixture-check-") as directory:
        scratch = Path(directory)
        cpp = scratch / "all.cpp"
        cpp.write_text("".join(f'#include "{path}"\n' for path in files(controlled/"cpp", "hpp")))
        commands = {
            "python": [sys.executable, "-c", "import sys; from pathlib import Path; "
                       "[compile(Path(p).read_bytes(), p, 'exec') for p in sys.argv[1:]]",
                       *files(controlled/"python", "py")],
            "java": ["javac", "-proc:none", "-d", directory, *files(controlled/"java", "java")],
            "cpp": ["g++", "-std=c++17", "-fsyntax-only", str(cpp)],
            "go": [str(args.go.resolve()), "build", "./..."],
            "rust": ["rustc", "--edition=2021", "--crate-type=lib", "--emit=metadata",
                     "--out-dir", directory, str(controlled/"rust"/"lib.rs")],
        }
        for language, suffix in (("javascript","js"), ("typescript","ts"), ("tsx","tsx")):
            compiler = ["node", str(args.typescript_cli.resolve()), "--noEmit", "--module", "esnext",
                        "--moduleResolution", "bundler", "--target", "es2020", "--jsx", "preserve"]
            if language == "javascript":
                compiler.extend(("--allowJs", "--checkJs"))
            commands[language] = compiler + files(controlled/language, suffix)
        for language, cmd in commands.items():
            directory = controlled/language
            pinned_commit = subprocess.check_output(["git","rev-parse","HEAD"], cwd=directory, text=True).strip()
            result = subprocess.run(cmd, cwd=directory, env=env, capture_output=True, text=True, timeout=180)
            results[language] = dict(exit_code=result.returncode, commit=pinned_commit, command=cmd,
                                     stdout=result.stdout, stderr=result.stderr)
    args.output.write_text(json.dumps(dict(environment=environment(), checks=results), indent=2)+"\n")
    return int(any(result["exit_code"] for result in results.values()))


if __name__ == "__main__":
    sys.exit(run())
