from __future__ import annotations

import argparse
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
from typing import Sequence


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = "OntoGraph Synth"
    env["GIT_AUTHOR_EMAIL"] = "synth@ontograph.local"
    env["GIT_COMMITTER_NAME"] = "OntoGraph Synth"
    env["GIT_COMMITTER_EMAIL"] = "synth@ontograph.local"
    return env


def _module_source(
    pkg_idx: int,
    mod_idx: int,
    imports: list[tuple[str, str]],
    include_class: bool,
    version_tag: int = 0,
) -> str:
    lines: list[str] = ["from __future__ import annotations", ""]
    for mod_path, fn_name in imports:
        lines.append(f"from {mod_path} import {fn_name}")
    if imports:
        lines.append("")

    base_fn = f"compute_p{pkg_idx}_m{mod_idx}"
    helper_fn = f"helper_p{pkg_idx}_m{mod_idx}"
    lines.append(f"def {helper_fn}(value: int) -> int:")
    lines.append(f"    return value + {mod_idx + version_tag + 1}")
    lines.append("")
    lines.append(f"def {base_fn}(value: int) -> int:")
    lines.append(f"    acc = {helper_fn}(value)")
    for _mod_path, fn_name in imports:
        lines.append(f"    acc += {fn_name}(acc)")
    lines.append("    return acc")
    lines.append("")

    if include_class:
        cls_name = f"ProcessorP{pkg_idx}M{mod_idx}"
        lines.append(f"class {cls_name}:")
        lines.append("    def __init__(self, scale: int) -> None:")
        lines.append("        self.scale = scale")
        lines.append("")
        lines.append("    def transform(self, value: int) -> int:")
        lines.append(f"        inner = {base_fn}(value)")
        lines.append("        return self.finalize(inner)")
        lines.append("")
        lines.append("    def finalize(self, value: int) -> int:")
        lines.append("        return value * self.scale")
        lines.append("")

    return "\n".join(lines)


def generate_synthetic_repo(
    out_dir: Path,
    file_count: int = 500,
    seed: int = 1,
    commits: int = 36,
    with_git: bool = True,
) -> Path:
    rng = random.Random(seed)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    pkg_count = max(2, min(12, file_count // 40 or 2))
    module_budget = max(1, file_count - pkg_count - 1)
    core_path = out_dir / "pkg0" / "core_shared.py"

    for p in range(pkg_count):
        pdir = out_dir / f"pkg{p}"
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "__init__.py").write_text("from __future__ import annotations\n", encoding="utf-8")

    core_path.write_text(
        "from __future__ import annotations\n\n"
        "def shared_core_entry(value: int) -> int:\n"
        "    return value * 2 + 1\n",
        encoding="utf-8",
    )

    created_modules: list[tuple[int, int, str, str]] = []
    for idx in range(module_budget):
        pkg_idx = idx % pkg_count
        mod_idx = idx // pkg_count
        mod_name = f"pkg{pkg_idx}.mod_{mod_idx:03d}"
        fn_name = f"compute_p{pkg_idx}_m{mod_idx}"
        rel_imports: list[tuple[str, str]] = []

        if idx % 5 == 0:
            rel_imports.append(("pkg0.core_shared", "shared_core_entry"))
        if created_modules:
            k = min(len(created_modules), rng.randint(1, 3))
            same_pkg = [m for m in created_modules if m[0] == pkg_idx]
            pool = same_pkg if (same_pkg and rng.random() < 0.7) else created_modules
            picks = rng.sample(pool, min(len(pool), k))
            for _pi, _mi, mp, fn in picks:
                rel_imports.append((mp, fn))

        src = _module_source(
            pkg_idx=pkg_idx,
            mod_idx=mod_idx,
            imports=rel_imports,
            include_class=(idx % 3 == 0),
        )
        mpath = out_dir / f"pkg{pkg_idx}" / f"mod_{mod_idx:03d}.py"
        mpath.write_text(src, encoding="utf-8")
        created_modules.append((pkg_idx, mod_idx, mod_name, fn_name))

    if with_git:
        env = _git_env()
        subprocess.run(["git", "init", "-q"], cwd=out_dir, env=env, check=True)
        subprocess.run(["git", "add", "."], cwd=out_dir, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "initial synthetic repo"], cwd=out_dir, env=env, check=True)

        clusters = [
            created_modules[i : i + 4]
            for i in range(0, min(len(created_modules), 60), 4)
            if len(created_modules[i : i + 4]) >= 2
        ]
        for c_idx in range(commits):
            if not clusters:
                break
            cluster = clusters[c_idx % len(clusters)]
            touched = rng.sample(cluster, min(len(cluster), rng.randint(2, 3)))
            for pi, mi, _mp, _fn in touched:
                mpath = out_dir / f"pkg{pi}" / f"mod_{mi:03d}.py"
                existing = mpath.read_text(encoding="utf-8")
                updated = existing.replace(
                    f"return value + {mi + 1}",
                    f"return value + {mi + c_idx + 2}",
                    1,
                )
                if updated == existing:
                    updated = existing + f"\ndef rev_{c_idx}_{mi}() -> int:\n    return {c_idx}\n"
                mpath.write_text(updated, encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=out_dir, env=env, check=True)
            subprocess.run(
                ["git", "commit", "-q", "--allow-empty", "-m", f"cochange commit {c_idx}"],
                cwd=out_dir,
                env=env,
                check=True,
            )

    return out_dir


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="make_synthetic_repo.py")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--files", type=int, default=500)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--commits", type=int, default=36)
    parser.add_argument("--no-git", action="store_true")
    args = parser.parse_args(argv)
    out = generate_synthetic_repo(
        out_dir=args.out_dir,
        file_count=args.files,
        seed=args.seed,
        commits=args.commits,
        with_git=not args.no_git,
    )
    py_count = sum(1 for _ in out.rglob("*.py"))
    print(f"generated {py_count} Python files in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
