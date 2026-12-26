"""OntoGraph v2 daily-coding intelligence tools: AST skeletons, git diff impact, CLI distillation.

Every function is strictly read-only, repo-agnostic, zero-LLM, CPU-only, and bounded
strictly to `<= MAX_INLINE_MARKDOWN_BYTES` (9,800 B) UTF-8 Markdown with balanced fences.
"""

from __future__ import annotations

import re
import subprocess
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ontograph.context_packing.markdown_renderer import (
    MAX_INLINE_MARKDOWN_BYTES,
    clamp_inline_markdown,
)
from ontograph.graph.lifted import rank_lifted_repo_map
from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.inputs.security import redact_production_text
from ontograph.retrieval.diagnostics import _ANSI_RE, _normalize_template
from ontograph.retrieval.lexical import is_test_path

_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9_./~^@{}:\-]{1,96}$")
_HUNK_HDR_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_CLI_SIGNAL_RE = re.compile(
    r"(?i)(?:^\s*(?:FAILED|FAIL|ERROR|FATAL|CRITICAL|E\s+|panic:|Traceback|Caused by:|at\s+\S+)|"
    r"(?:^|[\s\[(|:])(?:ERROR|FATAL|CRITICAL|FAILED|FAIL)(?:[\s\]):|-]|$)|"
    r"\b(?:error\s+TS\d+|TS\d{4}:|AssertionError|TypeError|ValueError|RuntimeError|"
    r"SyntaxError|NullPointerException|Segmentation fault|Exception|Traceback|panic:|"
    r"timeout|timed out|refused|denied|rejected|failed|failure|panicked at|exit code [1-9])\b|"
    r'\.[cm]?[jt]sx?:\d+|File "[^"]+", line \d+|\.(?:py|go|rs|java|kt|cpp|c|h):\d+)'
)
_CLI_SUMMARY_RE = re.compile(
    r"(?i)\b(?:\d+\s+(?:passed|failed|skipped|errors?|warnings?)|"
    r"test result:|tests?:|suites?:|build (?:failed|succeeded)|compiled|finished in)\b"
)
_CLI_ALL_NUM_RE = re.compile(r"\b\d+\b")


def build_file_skeleton(
    snap: Any,
    targets: Sequence[str],
    *,
    max_bytes: int = MAX_INLINE_MARKDOWN_BYTES,
) -> tuple[str, int]:
    """Build compact AST file skeleton(s) (~85-92% smaller than raw reads).

    Returns `(markdown_text, raw_file_bytes_avoided)`.
    """
    clean_targets = [t.strip().replace("\\", "/").lstrip("./") for t in targets if t and t.strip()]
    if not clean_targets:
        return "# File Skeleton (EMPTY)\nProvide one or more workspace-relative file paths.", 0

    conn = snap.conn
    matched_files: list[tuple[int, str, str, int]] = []
    seen_fids: set[int] = set()
    for t in clean_targets[:8]:
        row = conn.execute(
            "SELECT file_id, path, language, size FROM files WHERE path = ? LIMIT 1",
            (t,),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT file_id, path, language, size FROM files "
                "WHERE path LIKE ? ORDER BY LENGTH(path) ASC LIMIT 1",
                (f"%/{t}",),
            ).fetchone()
        if row is not None and int(row[0]) not in seen_fids:
            seen_fids.add(int(row[0]))
            matched_files.append((int(row[0]), str(row[1]), str(row[2]), int(row[3])))

    if not matched_files:
        return (
            f"# File Skeleton (NOT_FOUND)\nNo indexed file matched: {', '.join(clean_targets[:4])}",
            0,
        )

    out: list[str] = [f"# File Skeleton ({len(matched_files)} file(s))"]
    raw_bytes_total = 0
    for fid, fp, lang, fsize in matched_files:
        raw_bytes_total += max(0, fsize)
        out.append(f"\n## {fp} ({lang}, {fsize:,} B)")
        sym_rows = conn.execute(
            "SELECT subtype, qualname, signature, line_start, line_end FROM nodes "
            "WHERE file_id = ? AND +kind = ? ORDER BY line_start ASC, line_end ASC LIMIT 120",
            (fid, int(NodeKind.SYMBOL)),
        ).fetchall()
        imp_rows = conn.execute(
            "SELECT DISTINCT n_dst.file_path FROM edges e "
            "JOIN nodes n_src ON n_src.node_id = e.src_id "
            "JOIN nodes n_dst ON n_dst.node_id = e.dst_id "
            "WHERE n_src.file_id = ? AND e.family = ? AND e.trusted = 1 "
            "AND n_dst.file_path IS NOT NULL AND n_dst.file_path != ? "
            "ORDER BY n_dst.file_path ASC LIMIT 16",
            (fid, int(RelationFamily.IMPORTS), fp),
        ).fetchall()
        if imp_rows:
            out.append("Imports: " + ", ".join(str(r[0]) for r in imp_rows))
        if sym_rows:
            for sub, qn, sig, ls, le in sym_rows:
                clean_sig = " ".join(str(sig or "").split())[:120]
                sig_part = f" — `{clean_sig}`" if clean_sig else ""
                out.append(f"- L{int(ls)}-{int(le)} [{sub}] {qn}{sig_part}")
        else:
            out.append("- (no extracted AST symbols)")

    md = clamp_inline_markdown("\n".join(out), max_bytes)
    avoided = max(0, raw_bytes_total - len(md.encode("utf-8", "replace")))
    return md, avoided


def _parse_git_diff_hunks(diff_text: str) -> dict[str, list[tuple[int, int]]]:
    """Parse `git diff -U0` into `{rel_path: [(line_start, line_end), ...]}`."""
    hunks: dict[str, list[tuple[int, int]]] = defaultdict(list)
    cur_path: str | None = None
    for raw in diff_text.splitlines():
        if raw.startswith("+++ b/"):
            cur_path = raw[6:].strip()
            continue
        if raw.startswith("+++ /dev/null"):
            cur_path = None
            continue
        if cur_path and raw.startswith("@@ "):
            m = _HUNK_HDR_RE.match(raw)
            if m:
                start = max(1, int(m.group(1)))
                count = int(m.group(2)) if m.group(2) is not None else 1
                end = start + max(0, count - 1)
                hunks[cur_path].append((start, end))
    return dict(hunks)


def analyze_git_diff_impact(
    workspace_root: Path,
    snap: Any,
    *,
    base: str = "HEAD",
    max_bytes: int = MAX_INLINE_MARKDOWN_BYTES,
) -> tuple[str, int]:
    """Map local `git diff` hunks -> changed symbols -> callers + blast radius + target tests."""
    ref = (base or "HEAD").strip()
    cmd = ["git", "-C", str(workspace_root), "diff", "-U0", "--no-color", "--no-ext-diff"]
    if ref.lower() == "staged":
        cmd.append("--cached")
    elif ref.lower() == "unstaged":
        pass
    else:
        if ref.startswith("-") or not _SAFE_GIT_REF_RE.match(ref):
            return f"# Diff Impact (INVALID_REF)\nRejected unsafe git ref: {ref!r}", 0
        cmd.append(ref)

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"# Diff Impact (UNAVAILABLE)\nCould not run read-only git diff: {exc}", 0

    if proc.returncode != 0:
        err_msg = (proc.stderr or "").strip().splitlines()[:1]
        hint = err_msg[0][:140] if err_msg else f"git exited {proc.returncode}"
        return f"# Diff Impact (UNAVAILABLE)\n{hint}", 0

    diff_raw = proc.stdout or ""
    raw_diff_bytes = len(diff_raw.encode("utf-8", "replace"))
    hunks = _parse_git_diff_hunks(diff_raw)
    if not hunks:
        return f"# Diff Impact (CLEAN, base={ref})\nNo modified tracked source lines detected.", 0

    conn = snap.conn
    changed_sym_ids: list[int] = []
    changed_sym_lines: list[str] = []
    changed_file_ids: list[int] = []
    changed_paths = sorted(hunks.keys())

    for fp in changed_paths[:24]:
        frow = conn.execute("SELECT file_id FROM files WHERE path = ? LIMIT 1", (fp,)).fetchone()
        if frow is None:
            changed_sym_lines.append(f"- {fp} (not yet indexed)")
            continue
        fid = int(frow[0])
        changed_file_ids.append(fid)
        file_syms = conn.execute(
            "SELECT node_id, qualname, subtype, line_start, line_end FROM nodes "
            "WHERE file_id = ? AND +kind = ? ORDER BY line_start ASC",
            (fid, int(NodeKind.SYMBOL)),
        ).fetchall()
        matched_syms: list[tuple[int, str, str, int, int]] = []
        for nid, qn, sub, ls, le in file_syms:
            ls_i, le_i = int(ls), int(le)
            if any(not (he < ls_i or hs > le_i) for hs, he in hunks[fp]):
                matched_syms.append((int(nid), str(qn), str(sub), ls_i, le_i))
        if matched_syms:
            for nid, qn, sub, ls_i, le_i in matched_syms[:8]:
                changed_sym_ids.append(nid)
                changed_sym_lines.append(f"- {fp}:{ls_i}-{le_i} [{sub}] {qn}")
        else:
            ranges = ", ".join(f"L{hs}-{he}" for hs, he in hunks[fp][:4])
            changed_sym_lines.append(f"- {fp} ({ranges}, module-level edit)")

    # Traverse reverse callers & importers from changed symbols and files.
    caller_lines: list[str] = []
    seen_callers: set[tuple[str, int, str]] = set()
    impacted_files: set[str] = set()
    candidate_tests: list[str] = []
    seen_tests: set[str] = set()

    seed_nodes = list(dict.fromkeys(changed_sym_ids))
    if changed_file_ids:
        ph_f = ",".join("?" for _ in changed_file_ids)
        for r in conn.execute(
            f"SELECT node_id FROM nodes WHERE file_id IN ({ph_f}) AND +kind = ?",
            (*changed_file_ids, int(NodeKind.FILE)),
        ).fetchall():
            seed_nodes.append(int(r[0]))
    seed_nodes = list(dict.fromkeys(seed_nodes))

    changed_set = set(changed_paths)
    if seed_nodes:
        ph_n = ",".join("?" for _ in seed_nodes[:200])
        in_rows = conn.execute(
            f"SELECT n_src.file_path, n_src.qualname, e.line_start, e.family, n_dst.qualname "
            f"FROM edges e "
            f"JOIN nodes n_src ON n_src.node_id = e.src_id "
            f"JOIN nodes n_dst ON n_dst.node_id = e.dst_id "
            f"WHERE e.dst_id IN ({ph_n}) AND e.trusted = 1 AND e.family IN (?, ?, ?, ?) "
            f"ORDER BY e.confidence DESC, n_src.file_path ASC LIMIT 64",
            (
                *seed_nodes[:200],
                int(RelationFamily.CALLS),
                int(RelationFamily.INHERITS),
                int(RelationFamily.IMPORTS),
                int(RelationFamily.TESTS),
            ),
        ).fetchall()
        fam_lbl = {
            int(RelationFamily.CALLS): "CALLS",
            int(RelationFamily.INHERITS): "INHERITS",
            int(RelationFamily.IMPORTS): "IMPORTS",
            int(RelationFamily.TESTS): "TESTS",
        }
        for s_path, s_qn, eln, efam, d_qn in in_rows:
            sp = str(s_path or "")
            if not sp:
                continue
            if int(efam) == int(RelationFamily.TESTS) or is_test_path(sp):
                if sp not in seen_tests:
                    seen_tests.add(sp)
                    candidate_tests.append(sp)
                continue
            if sp in changed_set:
                continue
            impacted_files.add(sp)
            key = (sp, int(eln or 0), str(s_qn or ""))
            if key not in seen_callers and len(caller_lines) < 20:
                seen_callers.add(key)
                loc = f"{sp}:{int(eln)}" if int(eln or 0) > 0 else sp
                caller_lines.append(
                    f"- {loc} ({s_qn}) -[{fam_lbl.get(int(efam), 'REF')}]-> {d_qn}"
                )

    # Supplement tests via filename stem match on changed + directly impacted files.
    if len(candidate_tests) < 6:
        stems = [
            Path(p).stem.lower()
            for p in (*changed_paths[:6], *sorted(impacted_files)[:4])
            if not is_test_path(p) and len(Path(p).stem) >= 3
        ]
        for st in dict.fromkeys(stems):
            for tr in conn.execute(
                "SELECT path FROM files WHERE LOWER(path) LIKE ? LIMIT 12",
                (f"%{st}%",),
            ).fetchall():
                tp = str(tr[0])
                if is_test_path(tp) and tp not in seen_tests:
                    seen_tests.add(tp)
                    candidate_tests.append(tp)
                    if len(candidate_tests) >= 8:
                        break
            if len(candidate_tests) >= 8:
                break

    out: list[str] = [
        f"# Diff Impact (base={ref}, files={len(changed_paths)}, "
        f"blast_radius={len(impacted_files)} file(s))"
    ]
    out.append("\n## Changed Symbols")
    out.extend(changed_sym_lines[:24])
    if caller_lines:
        out.append("\n## Direct Callers & Dependents")
        out.extend(caller_lines)
    if candidate_tests:
        out.append("\n## Targeted Tests to Run")
        out.append(", ".join(candidate_tests[:8]))
    else:
        out.append("\n## Targeted Tests to Run")
        out.append("(no linked test files found; run project test suite)")

    md = clamp_inline_markdown("\n".join(out), max_bytes)
    avoided = max(0, raw_diff_bytes - len(md.encode("utf-8", "replace")))
    return md, avoided


def compress_cli_output(
    raw_text: str,
    *,
    max_bytes: int = 4096,
) -> tuple[str, dict[str, int]]:
    """Distill noisy test/build/server stdout by ~90-98% while keeping failures & summaries."""
    raw_bytes = len(raw_text.encode("utf-8", "replace"))
    if not raw_text.strip():
        return "# Compressed Output (EMPTY)", {
            "raw_bytes": 0,
            "compressed_bytes": 0,
            "reduction_pct": 0,
            "lines_in": 0,
            "lines_out": 0,
        }

    redacted, red_cnt, _ = redact_production_text(raw_text)
    lines = [_ANSI_RE.sub("", ln).rstrip() for ln in redacted.splitlines()]
    lines_in = len(lines)

    tpl_counts: dict[str, int] = defaultdict(int)
    tpls: list[str] = []
    for ln in lines:
        s = ln.strip()
        tpl = _CLI_ALL_NUM_RE.sub("<N>", _normalize_template(s)) if s else ""
        tpls.append(tpl)
        if tpl:
            tpl_counts[tpl] += 1

    signal_lines: list[str] = []
    summary_lines: list[str] = []
    seen_sig_tpl: set[str] = set()
    tail_start = max(0, lines_in - 8)

    for idx, (ln, tpl) in enumerate(zip(lines, tpls, strict=True)):
        s = ln.strip()
        if not s:
            continue
        is_sig = bool(_CLI_SIGNAL_RE.search(s))
        is_sum = bool(_CLI_SUMMARY_RE.search(s)) or idx >= tail_start
        if is_sig:
            if tpl in seen_sig_tpl and tpl_counts[tpl] > 2:
                continue
            seen_sig_tpl.add(tpl)
            rep = f" (x{tpl_counts[tpl]})" if tpl_counts[tpl] > 1 else ""
            signal_lines.append(f"L{idx + 1}: {s[:220]}{rep}")
        elif is_sum and len(summary_lines) < 12:
            if tpl and tpl_counts[tpl] >= 3 and not _CLI_SUMMARY_RE.search(s):
                continue
            summary_lines.append(f"L{idx + 1}: {s[:220]}")

    repeated_noise = [
        (cnt, tpl)
        for tpl, cnt in sorted(tpl_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        if cnt >= 3 and not _CLI_SIGNAL_RE.search(tpl)
    ][:5]

    out: list[str] = [
        f"# Compressed Output (raw={raw_bytes:,} B, lines={lines_in}, redactions={red_cnt})"
    ]
    if signal_lines:
        out.append("\n## Errors, Failures & Diagnostics")
        out.extend(f"- {s}" for s in signal_lines[:40])
    if summary_lines:
        out.append("\n## Summary / Tail")
        out.extend(f"- {s}" for s in summary_lines[:10])
    if repeated_noise:
        out.append("\n## Collapsed Repeated Noise")
        for cnt, tpl in repeated_noise:
            out.append(f"- [x{cnt}] {tpl[:120]}")
    if not signal_lines and not summary_lines:
        # Preserve head + tail if completely generic output
        sample = [ln.strip()[:200] for ln in lines if ln.strip()]
        out.append("\n## Output Preview")
        for s in sample[:8]:
            out.append(f"- {s}")
        if len(sample) > 12:
            out.append(f"- ... ({len(sample) - 12} lines omitted)")
            for s in sample[-4:]:
                out.append(f"- {s}")

    md = clamp_inline_markdown("\n".join(out), max_bytes)
    comp_bytes = len(md.encode("utf-8", "replace"))
    red_pct = int(round((1.0 - (comp_bytes / max(1, raw_bytes))) * 100.0)) if raw_bytes > 0 else 0
    stats = {
        "raw_bytes": raw_bytes,
        "compressed_bytes": comp_bytes,
        "reduction_pct": max(0, red_pct),
        "lines_in": lines_in,
        "lines_out": len(md.splitlines()),
    }
    return md, stats


def render_repo_map_markdown(
    snap: Any,
    *,
    max_files: int = 40,
    max_symbols_per_file: int = 6,
    max_bytes: int = MAX_INLINE_MARKDOWN_BYTES,
) -> str:
    """Render deterministic, prompt-cache-stable Aider-style RepoMap over lifted OGCSR v2."""
    entries = rank_lifted_repo_map(
        snap, max_files=max_files, max_symbols_per_file=max_symbols_per_file
    )
    out: list[str] = [
        f"# Repository Map (gen={snap.generation}, files={len(entries)})",
        "> Graph-ranked core files & entrypoints (deterministic, cache-stable).",
    ]
    for e in entries:
        syms = ", ".join(e.symbols) if e.symbols else "(module)"
        out.append(f"- {e.path} ({e.language}, in={e.in_degree}, out={e.out_degree}): {syms}")
    return clamp_inline_markdown("\n".join(out), max_bytes)


__all__ = [
    "analyze_git_diff_impact",
    "build_file_skeleton",
    "compress_cli_output",
    "render_repo_map_markdown",
]
