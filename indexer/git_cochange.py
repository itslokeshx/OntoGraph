from __future__ import annotations

from collections import defaultdict
import logging
import math
import os
from pathlib import Path
import subprocess

from indexer.inventory import path_key
from indexer.models import CoChangeEdge

logger = logging.getLogger(__name__)

GIT_TIMEOUT_SECONDS = 60


def resolve_commit(repo_root: Path, ref: str) -> str | None:
    if not (repo_root / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "--no-replace-objects", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except FileNotFoundError:
        logger.warning("git executable not found; skipping co-change mining")
        return None
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("git rev-parse failed for %s: %s", ref, exc)
        return None
    if proc.returncode != 0:
        logger.warning("git ref %r not valid in %s: %s", ref, repo_root, proc.stderr.strip())
        return None
    sha = proc.stdout.strip()
    return sha or None


def current_head(repo_root: Path) -> str | None:
    return resolve_commit(repo_root, "HEAD")


def _parse_git_log(output: bytes) -> list[tuple[str, list[str]]]:
    commits = []
    for entry in output.split(b"\x00\x00"):
        if not entry:
            continue
        sha, _, body = entry.lstrip(b"\x00").partition(b"\x00")
        paths = body.removeprefix(b"\n").rstrip(b"\x00").split(b"\x00")
        commits.append((sha.decode("ascii"), [path_key(os.fsdecode(p)) for p in paths if p]))
    return commits


def mine_cochange(
    repo_root: str | Path,
    base_commit: str | None,
    known_paths: set[str],
    max_commits: int = 2000,
    max_files_per_commit: int = 30,
    min_cooccurrence: int = 2,
    top_partners: int = 10,
    *,
    include_base: bool | None = None,
) -> list[CoChangeEdge]:
    root = Path(repo_root)
    if not known_paths or max_commits <= 0:
        return []

    ref = base_commit if base_commit is not None else "HEAD"
    resolved_base = resolve_commit(root, ref)
    if resolved_base is None:
        return []

    include_anchor = base_commit is None if include_base is None else include_base
    cmd = [
        "git",
        "--no-replace-objects",
        "log",
        resolved_base,
        "--no-merges",
        "--name-only",
        "--format=%x00%H", "-z", "--no-renames", "--no-ext-diff",
        f"--max-count={max_commits + 1}",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=root,
            capture_output=True,
            text=False,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        logger.warning("git executable not found; skipping co-change mining")
        return []
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("git log failed in %s: %s", root, exc)
        return []

    if proc.returncode != 0:
        logger.warning("git log returned %d in %s: %s", proc.returncode, root, proc.stderr.strip())
        return []

    parsed = _parse_git_log(proc.stdout)
    if not include_anchor and parsed and parsed[0][0] == resolved_base:
        parsed = parsed[1:]
    parsed = parsed[:max_commits]

    file_counts: dict[str, int] = defaultdict(int)
    pair_counts: dict[tuple[str, str], int] = defaultdict(int)

    for _sha, files in parsed:
        if len(files) > max_files_per_commit or len(files) < 2:
            continue
        eligible = sorted(f for f in files if f in known_paths)
        if len(eligible) < 2:
            continue
        for f in eligible:
            file_counts[f] += 1
        for i in range(len(eligible)):
            fa = eligible[i]
            for j in range(i + 1, len(eligible)):
                pair_counts[(fa, eligible[j])] += 1

    partners: dict[str, list[tuple[float, str, int]]] = defaultdict(list)
    for (fa, fb), co_cnt in pair_counts.items():
        if co_cnt < min_cooccurrence:
            continue
        denom = math.sqrt(file_counts[fa] * file_counts[fb])
        if denom <= 0:
            continue
        weight = co_cnt / denom
        partners[fa].append((weight, fb, co_cnt))
        partners[fb].append((weight, fa, co_cnt))

    kept_pairs: dict[tuple[str, str], tuple[float, int]] = {}
    for src, cands in partners.items():
        cands.sort(key=lambda item: (-item[0], item[1]))
        for weight, dst, co_cnt in cands[:top_partners]:
            kept_pairs[(src, dst)] = (weight, co_cnt)
            if (dst, src) not in kept_pairs:
                kept_pairs[(dst, src)] = (weight, co_cnt)

    edges = [
        CoChangeEdge(src_path=src, dst_path=dst, weight=weight, co_count=co_cnt)
        for (src, dst), (weight, co_cnt) in sorted(kept_pairs.items())
    ]
    return edges
