"""Read-only, repository-aware related-test retrieval and test-runner discovery (Phase P.1).

Strictly local, read-only, zero heavy imports (no numpy/scipy/torch), and zero test execution.
Derives minimal verification hints from real repository evidence:
  - OGCSR / SQLite graph edges (TESTS, IMPORTS, CALLS)
  - Indexed test file stems and FTS5 symbol matches
  - Ancestor package manifests, test configs, and verified on-disk runner binaries
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ontograph.graph.ontology import RelationFamily
from ontograph.mcp.auth import is_secret_relative_path
from ontograph.retrieval.lexical import is_test_path, is_vendor_or_example_path

_NON_UNIT_SEGMENTS: frozenset[str] = frozenset(
    {
        "integration",
        "integration-tests",
        "integration_tests",
        "e2e",
        "end-to-end",
        "type-tests",
        "type_tests",
        "benchmarks",
        "bench",
        "fixtures",
        "testdata",
    }
)
_TEST_STEM_STRIP_RE = re.compile(
    r"(?:^test_|_test$|\.test$|\.spec$|Test$|Spec$|Tests$|Specs$)", re.IGNORECASE
)
_SAFE_FTS_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{3,63}$")
_MAX_MANIFEST_BYTES = 65_536
_MAX_VERIFICATION_MD_BYTES = 340


@dataclass(frozen=True)
class VerificationHint:
    """Compact read-only verification metadata for a bug-localization response."""

    unit_tests: tuple[str, ...] = ()
    other_tests: tuple[str, ...] = ()
    missing_unit_note: str = ""
    runner_cmd: str = ""
    workdir: str = ""
    alt_runner: str = ""

    def is_empty(self) -> bool:
        return not (
            self.unit_tests
            or self.other_tests
            or self.missing_unit_note
            or self.runner_cmd
        )

    def to_compact_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.unit_tests:
            out["ut"] = list(self.unit_tests[:3])
        if self.other_tests:
            out["ot"] = list(self.other_tests[:2])
        if self.missing_unit_note:
            out["note"] = self.missing_unit_note
        if self.runner_cmd:
            out["cmd"] = self.runner_cmd
        if self.workdir:
            out["wd"] = self.workdir
        if self.alt_runner:
            out["alt"] = self.alt_runner
        return out


def _is_non_unit_test_path(rel_path: str) -> bool:
    parts = [p.lower() for p in rel_path.replace("\\", "/").split("/") if p]
    return any(p in _NON_UNIT_SEGMENTS for p in parts)


def _path_stem_key(rel_path: str) -> str:
    base = posixpath.basename(rel_path)
    stem = base.rsplit(".", 1)[0] if "." in base else base
    stem = _TEST_STEM_STRIP_RE.sub("", stem)
    return re.sub(r"[^a-z0-9]", "", stem.lower())


def _find_package_root(workspace_root: Path, rel_path: str) -> str:
    """Return workspace-relative nearest package root dir (or '' for workspace root)."""
    norm = rel_path.replace("\\", "/").strip("/")
    if not norm:
        return ""
    manifest_names = (
        "package.json",
        "pyproject.toml",
        "pytest.ini",
        "Cargo.toml",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
    )
    parts = norm.split("/")[:-1]
    for depth in range(len(parts), 0, -1):
        cand_rel = "/".join(parts[:depth])
        cand_dir = workspace_root / cand_rel
        try:
            if not cand_dir.is_dir():
                continue
            for mf in manifest_names:
                if (cand_dir / mf).is_file():
                    return cand_rel
        except OSError:
            continue
    return ""


def _safe_read_small_text(path: Path) -> str | None:
    try:
        st = path.stat()
        if not path.is_file() or st.st_size <= 0 or st.st_size > _MAX_MANIFEST_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _rel_bin(workdir_abs: Path, workspace_root: Path, bin_name: str) -> str | None:
    """Locate an existing local node_modules/.bin/<bin_name> relative to workdir."""
    cand_local = workdir_abs / "node_modules" / ".bin" / bin_name
    if cand_local.is_file() or cand_local.is_symlink():
        return f"./node_modules/.bin/{bin_name}"
    if workdir_abs != workspace_root:
        cand_root = workspace_root / "node_modules" / ".bin" / bin_name
        if cand_root.is_file() or cand_root.is_symlink():
            try:
                rel = os.path.relpath(cand_root, workdir_abs).replace("\\", "/")
                return rel if rel.startswith(".") else f"./{rel}"
            except ValueError:
                pass
    return None


def _discover_js_runner(
    workspace_root: Path,
    pkg_rel: str,
    pkg_json_text: str,
    sample_test: str,
) -> tuple[str, str, str]:
    """Derive runnable JS/TS test command from package.json + verified local binaries."""
    workdir_abs = (workspace_root / pkg_rel) if pkg_rel else workspace_root
    try:
        data = json.loads(pkg_json_text)
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}

    raw_scripts = data.get("scripts")
    scripts: dict[str, Any] = raw_scripts if isinstance(raw_scripts, dict) else {}
    deps: set[str] = set()
    for sec in ("devDependencies", "dependencies", "peerDependencies"):
        sec_d = data.get(sec)
        if isinstance(sec_d, dict):
            deps.update(str(k).lower() for k in sec_d)
    test_script = str(scripts.get("test") or scripts.get("test:unit") or "").lower()

    # Determine primary framework from config files, scripts, or manifest dependencies.
    framework = ""
    for cfg_name, fw in (
        ("vitest.config.ts", "vitest"),
        ("vitest.config.mts", "vitest"),
        ("vitest.config.js", "vitest"),
        ("vitest.config.mjs", "vitest"),
        ("jest.config.ts", "jest"),
        ("jest.config.js", "jest"),
        ("jest.config.cjs", "jest"),
        ("jest.config.mjs", "jest"),
        (".mocharc.json", "mocha"),
        (".mocharc.js", "mocha"),
    ):
        if (workdir_abs / cfg_name).is_file():
            framework = fw
            break
    if not framework:
        for fw in ("vitest", "jest", "mocha", "ava"):
            if fw in test_script or fw in deps:
                framework = fw
                break

    rel_sample = sample_test
    if pkg_rel and rel_sample.startswith(pkg_rel + "/"):
        rel_sample = rel_sample[len(pkg_rel) + 1 :]
    arg_target = rel_sample or "<test>"

    cmd = ""
    if framework:
        local_bin = _rel_bin(workdir_abs, workspace_root, framework)
        if local_bin:
            sub = " run" if framework == "vitest" else ""
            cmd = f"{local_bin}{sub} {arg_target}"
        elif shutil.which(framework):
            sub = " run" if framework == "vitest" else ""
            cmd = f"{framework}{sub} {arg_target}"
        else:
            sub = " run" if framework == "vitest" else ""
            for pm in ("pnpm", "npm", "yarn", "bun", "npx"):
                if shutil.which(pm):
                    if pm == "pnpm":
                        cmd = f"pnpm exec {framework}{sub} {arg_target}"
                    elif pm == "npx":
                        cmd = f"npx {framework}{sub} {arg_target}"
                    elif pm == "npm":
                        cmd = "npm test"
                    elif pm == "yarn":
                        cmd = f"yarn {framework}{sub} {arg_target}"
                    else:
                        cmd = f"bun test {arg_target}"
                    break
    elif scripts.get("test"):
        for pm in ("pnpm", "yarn", "bun", "npm"):
            if shutil.which(pm):
                cmd = f"{pm} test"
                break

    alt = ""
    tsx_bin = _rel_bin(workdir_abs, workspace_root, "tsx")
    if tsx_bin:
        alt = f"{tsx_bin} -e '...'"
    elif _rel_bin(workdir_abs, workspace_root, "ts-node"):
        alt = f"{_rel_bin(workdir_abs, workspace_root, 'ts-node')} -e '...'"
    return cmd, pkg_rel, alt


def discover_test_runner(
    workspace_root: Path,
    primary_rel_path: str,
    *,
    sample_unit_test: str = "",
) -> tuple[str, str, str]:
    """Discover a verified, runnable test command from repository manifests (read-only).

    Returns `(runner_cmd, workdir_rel, alt_runner)`.
    """
    pkg_rel = _find_package_root(workspace_root, primary_rel_path)
    search_dirs = [pkg_rel] if pkg_rel else [""]
    if "" not in search_dirs:
        search_dirs.append("")

    for rel_dir in search_dirs:
        abs_dir = (workspace_root / rel_dir) if rel_dir else workspace_root
        if not abs_dir.is_dir():
            continue

        # 1. JS / TS package.json
        pkg_json = abs_dir / "package.json"
        if pkg_json.is_file():
            txt = _safe_read_small_text(pkg_json)
            if txt:
                cmd, wd, alt = _discover_js_runner(workspace_root, rel_dir, txt, sample_unit_test)
                if cmd or alt:
                    return cmd, wd, alt

        # 2. Python (pyproject.toml / pytest.ini / setup.cfg)
        if any(
            (abs_dir / f).is_file()
            for f in ("pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini")
        ):
            target = sample_unit_test or "<test>"
            if rel_dir and target.startswith(rel_dir + "/"):
                target = target[len(rel_dir) + 1 :]
            for venv_cand in (
                abs_dir / ".venv/bin/pytest",
                workspace_root / ".venv/bin/pytest",
                abs_dir / "venv/bin/pytest",
                workspace_root / "venv/bin/pytest",
            ):
                if venv_cand.is_file():
                    try:
                        rb = os.path.relpath(venv_cand, abs_dir).replace("\\", "/")
                        rb = rb if rb.startswith(".") else f"./{rb}"
                    except ValueError:
                        rb = str(venv_cand)
                    return f"{rb} -q {target}", rel_dir, ""
            if shutil.which("pytest"):
                return f"pytest -q {target}", rel_dir, ""
            if shutil.which("uv"):
                return f"uv run pytest -q {target}", rel_dir, ""
            if shutil.which("python3"):
                return f"python3 -m unittest {target}", rel_dir, ""

        # 3. Go (go.mod)
        if (abs_dir / "go.mod").is_file() and shutil.which("go"):
            pkg_sub = posixpath.dirname(primary_rel_path)
            if rel_dir and pkg_sub.startswith(rel_dir + "/"):
                pkg_sub = pkg_sub[len(rel_dir) + 1 :]
            go_pkg = f"./{pkg_sub}/..." if pkg_sub and pkg_sub != "." else "./..."
            return f"go test {go_pkg}", rel_dir, ""

        # 4. Rust (Cargo.toml)
        if (abs_dir / "Cargo.toml").is_file() and shutil.which("cargo"):
            return "cargo test", rel_dir, ""

        # 5. Java / Kotlin (Maven / Gradle)
        if (abs_dir / "pom.xml").is_file():
            if (abs_dir / "mvnw").is_file():
                return "./mvnw test", rel_dir, ""
            if shutil.which("mvn"):
                return "mvn test", rel_dir, ""
        if (abs_dir / "build.gradle").is_file() or (abs_dir / "build.gradle.kts").is_file():
            if (abs_dir / "gradlew").is_file():
                return "./gradlew test", rel_dir, ""
            if shutil.which("gradle"):
                return "gradle test", rel_dir, ""

        # 6. C / C++ (CMake)
        if (abs_dir / "CMakeLists.txt").is_file() and shutil.which("ctest"):
            return "ctest --output-on-failure", rel_dir, ""

    return "", "", ""


def build_verification_hints(
    snap: Any,
    workspace_root: Path,
    *,
    target_paths: Sequence[str],
    target_symbols: Sequence[str],
    graph_tests: Sequence[tuple[str, str]] = (),
    deadline: float | None = None,
) -> VerificationHint | None:
    """Compute minimal read-only related-test and runner hints from index + manifests."""
    clean_targets = [
        p
        for p in dict.fromkeys(target_paths)
        if p and not is_test_path(p) and not is_secret_relative_path(p)
    ][:3]
    if not clean_targets:
        return None
    primary_path = clean_targets[0]
    pkg_rel = _find_package_root(workspace_root, primary_path)
    pkg_prefix = f"{pkg_rel}/" if pkg_rel else ""

    short_syms: list[str] = []
    for s in target_symbols:
        sn = str(s or "").rsplit(".", 1)[-1].strip()
        if sn and "<anon" not in sn and len(sn) >= 4 and sn not in short_syms:
            short_syms.append(sn)
    short_syms = short_syms[:5]
    sym_keys = {re.sub(r"[^a-z0-9]", "", s.lower()) for s in short_syms if len(s) >= 4}
    generic_stems = {"", "index", "mod", "utils", "types", "common"}
    target_stem_keys = {_path_stem_key(p) for p in clean_targets} - generic_stems

    scores: dict[str, float] = {}

    def _add_score(tp: str, pts: float) -> None:
        if not tp or is_secret_relative_path(tp) or is_vendor_or_example_path(tp):
            return
        if not is_test_path(tp):
            return
        scores[tp] = scores.get(tp, 0.0) + pts

    # Signal 1a: graph tests already discovered by collect_graph_evidence.
    for tp, _ev in graph_tests:
        _add_score(tp, 10.0)

    # Signal 1b: direct reverse IMPORTS / CALLS / TESTS edges from target file & symbol nodes.
    if deadline is None or time.perf_counter() < deadline:
        try:
            ph = ",".join("?" for _ in clean_targets)
            rows = snap.conn.execute(
                f"SELECT DISTINCT n_src.file_path, e.family "
                f"FROM files f "
                f"JOIN nodes n_dst ON n_dst.file_id = f.file_id "
                f"JOIN edges e ON e.dst_id = n_dst.node_id "
                f"JOIN nodes n_src ON n_src.node_id = e.src_id "
                f"WHERE f.path IN ({ph}) AND e.family IN (?, ?, ?) "
                f"AND n_src.file_path IS NOT NULL AND n_src.file_path != f.path "
                f"LIMIT 96",
                [
                    *clean_targets,
                    int(RelationFamily.TESTS),
                    int(RelationFamily.CALLS),
                    int(RelationFamily.IMPORTS),
                ],
            ).fetchall()
            for r_path, r_fam in rows:
                tp = str(r_path or "")
                if is_test_path(tp):
                    if int(r_fam) == int(RelationFamily.TESTS):
                        _add_score(tp, 12.0)
                    elif int(r_fam) == int(RelationFamily.CALLS):
                        _add_score(tp, 9.0)
                    else:
                        _add_score(tp, 6.5)
        except Exception:
            pass

    # Signal 2: indexed test file stem & symbol-name matching (fast path scan).
    pkg_has_unit_tests = False
    pkg_unit_dir = ""
    if deadline is None or time.perf_counter() < deadline:
        try:
            test_rows = snap.conn.execute(
                "SELECT path FROM files "
                "WHERE path LIKE '%test%' OR path LIKE '%spec%' OR path LIKE '%Test%' "
                "LIMIT 1000"
            ).fetchall()
            for (raw_p,) in test_rows:
                tp = str(raw_p or "")
                if not tp or not is_test_path(tp) or is_secret_relative_path(tp):
                    continue
                if is_vendor_or_example_path(tp):
                    continue
                in_pkg = (not pkg_prefix) or tp.startswith(pkg_prefix)
                is_unit = in_pkg and not _is_non_unit_test_path(tp)
                if is_unit and not pkg_has_unit_tests:
                    pkg_has_unit_tests = True
                    # Identify nearest test root folder (e.g., drizzle-orm/tests or tests)
                    sub = tp[len(pkg_prefix) :] if pkg_prefix else tp
                    first_seg = sub.split("/", 1)[0] if "/" in sub else ""
                    if first_seg:
                        pkg_unit_dir = f"{pkg_prefix}{first_seg}" if pkg_prefix else first_seg
                stem_k = _path_stem_key(tp)
                if not stem_k:
                    continue
                if stem_k in sym_keys:
                    _add_score(tp, 11.0 if is_unit else 6.0)
                elif any(sk in stem_k or (len(stem_k) >= 5 and stem_k in sk) for sk in sym_keys):
                    _add_score(tp, 7.5 if is_unit else 3.5)
                elif stem_k in target_stem_keys:
                    _add_score(tp, 6.0 if is_unit else 2.5)
        except Exception:
            pass

    # Signal 3: bounded FTS5 content search for distinctive target symbols inside test files.
    fts_syms = [s for s in short_syms if _SAFE_FTS_IDENT_RE.match(s) and len(s) >= 6][:4]
    if fts_syms and (deadline is None or time.perf_counter() < deadline):
        try:
            fts_q = " OR ".join(f'"{s}"' for s in fts_syms)
            fts_rows = snap.conn.execute(
                "SELECT f.path, bm25(files_fts) AS b "
                "FROM files_fts JOIN files f ON f.file_id = files_fts.rowid "
                "WHERE files_fts MATCH ? "
                "AND (f.path LIKE '%test%' OR f.path LIKE '%spec%' OR f.path LIKE '%Test%') "
                "ORDER BY b ASC LIMIT 24",
                (fts_q,),
            ).fetchall()
            for rank_i, (r_path, _b) in enumerate(fts_rows):
                tp = str(r_path or "")
                if not is_test_path(tp) or is_secret_relative_path(tp):
                    continue
                in_pkg = (not pkg_prefix) or tp.startswith(pkg_prefix)
                is_unit = in_pkg and not _is_non_unit_test_path(tp)
                pts = max(2.0, 7.0 - 0.35 * rank_i)
                _add_score(tp, pts if is_unit else pts * 0.65)
        except Exception:
            pass

    # Partition scored tests cleanly into local unit tests vs integration/cross-package tests.
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    unit_tests: list[str] = []
    other_tests: list[str] = []
    for tp, sc in ranked:
        if sc < 2.5:
            continue
        in_pkg = (not pkg_prefix) or tp.startswith(pkg_prefix)
        if in_pkg and not _is_non_unit_test_path(tp):
            if len(unit_tests) < 3:
                unit_tests.append(tp)
        else:
            if len(other_tests) < 2:
                other_tests.append(tp)

    missing_note = ""
    if not unit_tests and pkg_has_unit_tests and short_syms:
        sym_lbl = "/".join(short_syms[:2])
        dir_lbl = pkg_unit_dir or (f"{pkg_rel}/tests" if pkg_rel else "tests")
        missing_note = f"no unit test matches {sym_lbl} in {dir_lbl}"

    sample_u = unit_tests[0] if unit_tests else ""
    runner_cmd, workdir, alt_runner = discover_test_runner(
        workspace_root,
        primary_path,
        sample_unit_test=sample_u,
    )
    hint = VerificationHint(
        unit_tests=tuple(unit_tests),
        other_tests=tuple(other_tests),
        missing_unit_note=missing_note,
        runner_cmd=runner_cmd,
        workdir=workdir,
        alt_runner=alt_runner if not unit_tests else "",
    )
    return None if hint.is_empty() else hint


def format_verification_markdown(hint_data: dict[str, Any] | None) -> list[str]:
    """Render compact <=3-line, <=340B ## Verification footer from packed dict."""
    if not isinstance(hint_data, dict) or not hint_data:
        return []
    ut = [str(x) for x in (hint_data.get("ut") or ()) if x][:3]
    ot = [str(x) for x in (hint_data.get("ot") or ()) if x][:2]
    note = str(hint_data.get("note") or "").strip()
    cmd = str(hint_data.get("cmd") or "").strip()
    wd = str(hint_data.get("wd") or "").strip()
    alt = str(hint_data.get("alt") or "").strip()

    lines: list[str] = ["\n## Verification"]
    if ut:
        t_str = f"Tests: {', '.join(ut)}"
        if ot and len(t_str) < 120:
            t_str += f" (other: {', '.join(ot[:1])})"
        lines.append(t_str)
    elif note or ot:
        parts: list[str] = []
        if note:
            parts.append(note)
        if ot:
            parts.append(f"other tests: {', '.join(ot)}")
        lines.append("Tests: " + "; ".join(parts))

    if cmd or alt:
        wd_lbl = f" ({wd})" if wd else ""
        if cmd and alt:
            lines.append(f"Run{wd_lbl}: `{cmd}` | script: `{alt}`")
        elif cmd:
            lines.append(f"Run{wd_lbl}: `{cmd}`")
        else:
            lines.append(f"Run{wd_lbl}: `{alt}`")

    if len(lines) <= 1:
        return []
    block = "\n".join(lines)
    if len(block.encode("utf-8", "replace")) > _MAX_VERIFICATION_MD_BYTES:
        # Trim gracefully at line boundary while preserving header + command.
        trimmed = [lines[0]]
        used = len(lines[0].encode("utf-8"))
        for ln in lines[1:]:
            if used + 1 + len(ln.encode("utf-8", "replace")) <= _MAX_VERIFICATION_MD_BYTES:
                trimmed.append(ln)
                used += 1 + len(ln.encode("utf-8", "replace"))
            else:
                avail = _MAX_VERIFICATION_MD_BYTES - used - 4
                if avail > 24:
                    trimmed.append(ln[:avail] + "...")
                break
        return trimmed
    return lines


__all__ = [
    "VerificationHint",
    "build_verification_hints",
    "discover_test_runner",
    "format_verification_markdown",
]
