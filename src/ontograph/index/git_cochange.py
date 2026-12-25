"""Optional history-aware Git CO_CHANGE extraction with strict base_commit isolation."""

from __future__ import annotations

import math
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from ontograph.errors import WorkspaceSecurityError
from ontograph.graph.models import GraphEdge
from ontograph.graph.ontology import RelationFamily, ResolutionTier
from ontograph.resolve.symbols import file_node_key
from ontograph.workspace import normalize_relative_path


@dataclass(frozen=True)
class CoChangeAnalysis:
    """Result of optional Git co-change mining with explicit history boundary metadata."""

    edges: list[GraphEdge]
    is_git_repo: bool
    shallow_clone: bool
    history_boundary: str | None
    commits_scanned: int
    mechanical_commits_skipped: int


def _run_git(repo: Path, args: list[str], *, timeout_s: float = 30.0) -> bytes | None:
    try:
        return subprocess.check_output(
            ["git", *args],
            cwd=repo,
            stderr=subprocess.DEVNULL,
            timeout=timeout_s,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None


def mine_git_cochange(
    workspace_root: Path,
    known_files: set[str],
    *,
    base_commit: str | None = None,
    max_files_per_commit: int = 25,
    min_cooccurrence: int = 2,
    top_partners: int = 15,
    generation: int = 0,
) -> CoChangeAnalysis:
    """Mine canonical unordered FILE<->FILE co-change pairs strictly before base_commit."""
    if not (workspace_root / ".git").exists():
        return CoChangeAnalysis([], False, False, None, 0, 0)

    shallow_out = _run_git(workspace_root, ["rev-parse", "--is-shallow-repository"])
    shallow = shallow_out is not None and shallow_out.decode("utf-8", "replace").strip() == "true"

    rev_spec: str
    boundary_label: str
    if base_commit is not None:
        resolved = _run_git(workspace_root, ["rev-parse", "--verify", f"{base_commit}^{{commit}}"])
        if resolved is None:
            return CoChangeAnalysis([], True, shallow, f"invalid_base:{base_commit}", 0, 0)
        base_sha = resolved.decode("utf-8", "replace").strip()
        # Use strict ancestors (`base_sha^`) so base_commit & future commits are excluded.
        parents_raw = _run_git(workspace_root, ["rev-list", "--parents", "-n", "1", base_sha])
        parent_tokens = (
            parents_raw.decode("utf-8", "replace").strip().split() if parents_raw else []
        )
        if len(parent_tokens) <= 1:
            # Root commit has zero strict ancestors
            return CoChangeAnalysis([], True, shallow, f"before:{base_sha}(root)", 0, 0)
        rev_spec = f"{base_sha}^"
        boundary_label = f"strict_ancestors_of:{base_sha}"
    else:
        head = _run_git(workspace_root, ["rev-parse", "--verify", "HEAD^{commit}"])
        if head is None:
            return CoChangeAnalysis([], True, shallow, "no_commits", 0, 0)
        head_sha = head.decode("utf-8", "replace").strip()
        rev_spec = head_sha
        boundary_label = f"head:{head_sha}"

    raw_log = _run_git(
        workspace_root,
        [
            "log",
            rev_spec,
            "-n",
            "2000",
            "--name-only",
            "--no-renames",
            "-z",
            "--format=__ONTO_COMMIT__%H",
        ],
        timeout_s=30.0,
    )
    if raw_log is None:
        return CoChangeAnalysis([], True, shallow, boundary_label, 0, 0)

    # Parse commit blocks cleanly from -z NUL-delimited output
    commits: list[list[str]] = []
    current_files: list[str] | None = None
    for token_bytes in raw_log.split(b"\x00"):
        if not token_bytes:
            continue
        token = token_bytes.decode("utf-8", "surrogateescape")
        if token.startswith("__ONTO_COMMIT__") or "\n__ONTO_COMMIT__" in token:
            # git writes commit header then newline then NUL or files
            parts = token.split("__ONTO_COMMIT__")
            for p in parts:
                p_clean = p.strip()
                if not p_clean:
                    continue
                if len(p_clean) == 40 and all(c in "0123456789abcdef" for c in p_clean):
                    if current_files is not None:
                        commits.append(current_files)
                    current_files = []
                elif current_files is not None:
                    try:
                        norm = normalize_relative_path(p_clean)
                        current_files.append(norm)
                    except WorkspaceSecurityError:
                        pass
            continue
        cleaned = token.strip("\n")
        if not cleaned or current_files is None:
            continue
        try:
            norm = normalize_relative_path(cleaned)
            current_files.append(norm)
        except WorkspaceSecurityError:
            continue
    if current_files is not None:
        commits.append(current_files)

    file_commit_counts: dict[str, int] = defaultdict(int)
    pair_counts: dict[tuple[str, str], int] = defaultdict(int)
    scanned = 0
    skipped_mech = 0

    for files in commits:
        unique_known = sorted({f for f in files if f in known_files})
        if not unique_known:
            continue
        scanned += 1
        if len(unique_known) > max_files_per_commit:
            skipped_mech += 1
            continue
        for f in unique_known:
            file_commit_counts[f] += 1
        for i, a in enumerate(unique_known):
            for b in unique_known[i + 1 :]:
                pair_counts[(a, b)] += 1  # unordered canonical pair: a < b

    # Compute cosine/Jaccard-normalized co-change weights and apply per-file top_partners cap
    per_file_partners: dict[str, list[tuple[float, str]]] = defaultdict(list)
    pair_weights: dict[tuple[str, str], float] = {}
    for (a, b), cnt in pair_counts.items():
        if cnt < min_cooccurrence:
            continue
        ca = file_commit_counts[a]
        cb = file_commit_counts[b]
        if ca == 0 or cb == 0:
            continue
        w = cnt / math.sqrt(ca * cb)
        pair_weights[(a, b)] = w
        per_file_partners[a].append((w, b))
        per_file_partners[b].append((w, a))

    kept_pairs: set[tuple[str, str]] = set()
    for f, partners in per_file_partners.items():
        partners.sort(key=lambda item: (-item[0], item[1]))
        for _w, other in partners[:top_partners]:
            pair = (f, other) if f < other else (other, f)
            kept_pairs.add(pair)

    edges: list[GraphEdge] = []
    for a, b in sorted(kept_pairs):
        w = min(1.0, max(0.0, pair_weights[(a, b)]))
        src_k = file_node_key(a)
        dst_k = file_node_key(b)
        edges.append(
            GraphEdge(
                edge_key=f"cochange:{src_k}<->{dst_k}",
                src_key=src_k,
                dst_key=dst_k,
                family=RelationFamily.CO_CHANGE,
                subtype="git_cochange",
                confidence=w,
                provenance=boundary_label,
                resolution_tier=ResolutionTier.EXACT_BINDING,
                trusted=True,
                source_file=a,
                generation=generation,
                metadata={"cooccurrences": pair_counts[(a, b)], "partner": b},
            )
        )

    return CoChangeAnalysis(
        edges=edges,
        is_git_repo=True,
        shallow_clone=shallow,
        history_boundary=boundary_label,
        commits_scanned=scanned,
        mechanical_commits_skipped=skipped_mech,
    )
