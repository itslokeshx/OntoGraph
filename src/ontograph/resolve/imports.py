"""Evidence-driven import resolution (JS/TS, Python, Go, Rust, Java/Kotlin, C/C++)."""

from __future__ import annotations

import json
import posixpath
import re
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field

from ontograph.extractors.base import ExtractedImport
from ontograph.graph.models import GraphEdge, GraphNode, ReferenceSite
from ontograph.graph.ontology import (
    TIER_HEURISTIC_CONFIDENCE,
    NodeKind,
    RelationFamily,
    ResolutionTier,
)
from ontograph.resolve.symbols import (
    SymbolTable,
    file_node_key,
    load_tsconfig_map,
    unresolved_node_key,
)

_PY_STDLIB_MODULES: frozenset[str] = frozenset(getattr(sys, "stdlib_module_names", ()))
_PY_ROOT_MARKERS: frozenset[str] = frozenset({"pyproject.toml", "setup.py", "setup.cfg"})

_JS_TS_EXTS: tuple[str, ...] = (
    ".ts",
    ".tsx",
    ".d.ts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
)


@dataclass
class ImportResolutionResult:
    """Resolved IMPORTS edges, module-level symbol bindings, and unresolved import refs."""

    edges: list[GraphEdge] = field(default_factory=list)
    refs: list[ReferenceSite] = field(default_factory=list)
    unresolved_nodes: dict[str, GraphNode] = field(default_factory=dict)
    # file_path -> specifier -> target_file_path (None if external/unresolved)
    specifier_map: dict[str, dict[str, str | None]] = field(default_factory=dict)
    # file_path -> local_name -> (target_file, exported_name, is_external)
    local_import_bindings: dict[str, dict[str, tuple[str | None, str, bool]]] = field(
        default_factory=dict
    )


def _probe_js_ts_candidates(base_rel: str, known_files: set[str]) -> str | None:
    norm = posixpath.normpath(base_rel)
    if norm == ".." or norm.startswith("../"):
        return None
    if norm == ".":
        for ext in _JS_TS_EXTS:
            cand = f"index{ext}"
            if cand in known_files:
                return cand
        return None
    if norm in known_files:
        return norm
    for ext in _JS_TS_EXTS:
        cand = norm + ext
        if cand in known_files:
            return cand
    for ext in _JS_TS_EXTS:
        cand = f"{norm}/index{ext}"
        if cand in known_files:
            return cand
    return None


def _nearest_tsconfig(
    rel_path: str,
    configs: dict[str, tuple[str, dict[str, list[str]]]],
) -> tuple[str, dict[str, list[str]]] | None:
    cur = posixpath.dirname(rel_path)
    while True:
        if cur in configs:
            return configs[cur]
        if not cur:
            return None
        cur = posixpath.dirname(cur)


def _strip_dot_slash(raw: str) -> str:
    out = raw
    while out.startswith("./"):
        out = out[2:]
    return out


def _resolve_package_exports(
    pkg_dir: str,
    subpath: str,
    contents: Mapping[str, tuple[bytes, object]],
    known_files: set[str],
    pkg_json_cache: dict[str, dict[str, object] | None] | None = None,
) -> str | None:
    pkg_json_path = f"{pkg_dir}/package.json" if pkg_dir else "package.json"
    if pkg_json_cache is not None and pkg_json_path in pkg_json_cache:
        obj = pkg_json_cache[pkg_json_path]
        if obj is None:
            return None
    else:
        if pkg_json_path not in contents:
            if pkg_json_cache is not None:
                pkg_json_cache[pkg_json_path] = None
            return None
        try:
            loaded = json.loads(contents[pkg_json_path][0].decode("utf-8", "replace"))
        except json.JSONDecodeError:
            if pkg_json_cache is not None:
                pkg_json_cache[pkg_json_path] = None
            return None
        if not isinstance(loaded, dict):
            if pkg_json_cache is not None:
                pkg_json_cache[pkg_json_path] = None
            return None
        obj = loaded
        if pkg_json_cache is not None:
            pkg_json_cache[pkg_json_path] = obj

    exports = obj.get("exports")
    entry_key = "." if not subpath else f"./{subpath}"
    if isinstance(exports, dict):
        target = exports.get(entry_key)
        if isinstance(target, dict):
            # Support simple static condition ordering without dynamic guesswork
            for cond in ("import", "default", "require", "types"):
                if isinstance(target.get(cond), str):
                    target = target[cond]
                    break
        if isinstance(target, str):
            norm_t = _strip_dot_slash(target)
            joined = f"{pkg_dir}/{norm_t}" if pkg_dir else norm_t
            hit = _probe_js_ts_candidates(joined, known_files)
            if hit:
                return hit

    if not subpath and isinstance(obj.get("main"), str):
        main = _strip_dot_slash(str(obj["main"]))
        joined = f"{pkg_dir}/{main}" if pkg_dir else main
        return _probe_js_ts_candidates(joined, known_files)
    return None


def resolve_js_ts_specifier(
    from_file: str,
    spec: str,
    known_files: set[str],
    tsconfigs: dict[str, tuple[str, dict[str, list[str]]]],
    pkg_by_name: dict[str, str],
    contents: Mapping[str, tuple[bytes, object]],
    *,
    sorted_pkgs: list[tuple[str, str]] | None = None,
    pkg_json_cache: dict[str, dict[str, object] | None] | None = None,
) -> tuple[str | None, bool, str]:
    """Resolve JS/TS specifier -> (target_file, is_external, resolution_note)."""
    if spec.startswith("./") or spec.startswith("../") or spec in (".", ".."):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(from_file), spec))
        if base == ".." or base.startswith("../"):
            return None, False, "missing_local_module"
        hit = _probe_js_ts_candidates(base, known_files)
        if hit is None:
            pkg_dir = "" if base == "." else base
            hit = _resolve_package_exports(pkg_dir, "", contents, known_files, pkg_json_cache)
        return (hit, False, "relative") if hit else (None, False, "missing_local_module")

    # tsconfig / jsconfig baseUrl & paths
    cfg = _nearest_tsconfig(from_file, tsconfigs)
    if cfg is not None:
        base_dir, paths_map = cfg
        for pat, targets in paths_map.items():
            if "*" in pat:
                prefix, suffix = pat.split("*", 1)
                if spec.startswith(prefix) and spec.endswith(suffix):
                    wild = spec[len(prefix) : len(spec) - len(suffix) if suffix else None]
                    for tgt in targets:
                        sub = tgt.replace("*", wild)
                        cand = f"{base_dir}/{sub}" if base_dir else sub
                        hit = _probe_js_ts_candidates(cand, known_files)
                        if hit:
                            return hit, False, "tsconfig_paths"
            elif spec == pat:
                for tgt in targets:
                    cand = f"{base_dir}/{tgt}" if base_dir else tgt
                    hit = _probe_js_ts_candidates(cand, known_files)
                    if hit:
                        return hit, False, "tsconfig_exact"
        # baseUrl fallback (only for non-scoped bare paths matching a real baseUrl file)
        if base_dir and not spec.startswith("@"):
            cand = f"{base_dir}/{spec}"
            hit = _probe_js_ts_candidates(cand, known_files)
            if hit:
                return hit, False, "tsconfig_baseurl"

    # Workspace package root match (never match arbitrary external package by basename!)
    pkg_items = (
        sorted_pkgs
        if sorted_pkgs is not None
        else sorted(pkg_by_name.items(), key=lambda kv: -len(kv[0]))
    )
    for pkg_name, pkg_dir in pkg_items:
        if spec == pkg_name or spec.startswith(pkg_name + "/"):
            sub = spec[len(pkg_name) :].lstrip("/")
            hit = _resolve_package_exports(pkg_dir, sub, contents, known_files, pkg_json_cache)
            if hit:
                return hit, False, "workspace_package"
            if sub:
                cand = f"{pkg_dir}/{sub}" if pkg_dir else sub
                hit2 = _probe_js_ts_candidates(cand, known_files)
                if hit2:
                    return hit2, False, "workspace_package"

    return None, True, "external_package"


def python_import_roots(known_files: set[str]) -> list[str]:
    """Compute legitimate Python import roots (flat root, src/, and project-config roots)."""
    roots: list[str] = ["", "src"]
    seen: set[str] = {"", "src"}
    for path in sorted(known_files):
        base = posixpath.basename(path)
        if base in _PY_ROOT_MARKERS:
            pdir = posixpath.dirname(path)
            for cand in (pdir, f"{pdir}/src" if pdir else "src"):
                if cand not in seen:
                    seen.add(cand)
                    roots.append(cand)
    return roots


def resolve_python_import(
    from_file: str,
    imp: ExtractedImport,
    known_files: set[str],
    pkg_roots: list[str],
) -> tuple[str | None, bool, str]:
    """Resolve Python absolute or relative import without executing target code."""
    if imp.relative_level > 0:
        cur = posixpath.dirname(from_file)
        for _ in range(imp.relative_level - 1):
            if not cur:
                return None, False, "relative_import_beyond_root"
            cur = posixpath.dirname(cur)
        mod = imp.module_specifier.lstrip(".").replace(".", "/")
        base = f"{cur}/{mod}" if (cur and mod) else (cur or mod)
        for cand in (f"{base}.py", f"{base}/__init__.py", f"{base}.pyi"):
            if cand in known_files:
                return cand, False, "python_relative"
        # e.g., from . import helper -> try sibling helper.py
        if not mod and imp.imported_names:
            first = imp.imported_names[0][0]
            sib_base = f"{cur}/{first}" if cur else first
            for cand in (f"{sib_base}.py", f"{sib_base}/__init__.py"):
                if cand in known_files:
                    return cand, False, "python_relative_item"
        return None, False, "missing_relative_python"

    mod_path = imp.module_specifier.replace(".", "/")
    top_mod = imp.module_specifier.split(".", 1)[0]
    is_stdlib = top_mod in _PY_STDLIB_MODULES
    roots = list(dict.fromkeys(pkg_roots if pkg_roots else ["", "src"]))

    for root_prefix in roots:
        base = f"{root_prefix}/{mod_path}" if root_prefix else mod_path
        for cand in (f"{base}.py", f"{base}/__init__.py", f"{base}.pyi"):
            if cand in known_files:
                note = "python_absolute_shadows_stdlib" if is_stdlib else "python_absolute"
                return cand, False, note
        # Handle `from pkg.sub import item` where `item` is a submodule inside `pkg/sub/`
        for orig, _alias in imp.imported_names:
            if orig in ("*", "__side_effect__"):
                continue
            sub_base = f"{base}/{orig}"
            for cand in (f"{sub_base}.py", f"{sub_base}/__init__.py"):
                if cand in known_files:
                    note = "python_absolute_shadows_stdlib" if is_stdlib else "python_submodule"
                    return cand, False, note

    if is_stdlib:
        return None, True, "stdlib_python_module"
    return None, True, "external_python_package"


def resolve_exported_symbol(
    table: SymbolTable,
    spec_map: dict[str, dict[str, str | None]],
    target_file: str,
    exported_name: str,
    *,
    max_hops: int = 8,
    _visited: set[tuple[str, str]] | None = None,
) -> GraphNode | None:
    """Follow export tables and barrel re-export chains (cycle-safe) to the declaring symbol."""
    visited: set[tuple[str, str]] = _visited if _visited is not None else set()
    cur_file = target_file
    cur_name = exported_name

    for _ in range(max_hops):
        state = (cur_file, cur_name)
        if state in visited:
            return None
        visited.add(state)

        exp_map = table.exports_by_file.get(cur_file, {})
        if cur_name in exp_map:
            local_or_orig, reexport_spec, _is_star = exp_map[cur_name]
            if reexport_spec is not None:
                next_file = spec_map.get(cur_file, {}).get(reexport_spec)
                if next_file is None:
                    return None
                cur_file = next_file
                cur_name = local_or_orig
                continue
            # Local definition in cur_file
            node = table.by_file_qualname.get((cur_file, local_or_orig))
            if node is not None:
                return node
            cands = table.by_file_short.get((cur_file, local_or_orig), [])
            if len(cands) == 1:
                return cands[0]
            # Fallback to any non-method symbol with that short name in cur_file
            for c in cands:
                if "." not in c.qualname:
                    return c

        # Direct match by short name if file is an exports source
        cands = [
            n
            for n in table.by_file_short.get((cur_file, cur_name), [])
            if "." not in n.qualname
        ]
        if len(cands) == 1:
            return cands[0]

        # Try star re-exports (`export * from './sub'`)
        found: GraphNode | None = None
        for star_spec in table.star_reexports.get(cur_file, ()):
            next_file = spec_map.get(cur_file, {}).get(star_spec)
            if next_file and (next_file, cur_name) not in visited:
                hit = resolve_exported_symbol(
                    table,
                    spec_map,
                    next_file,
                    cur_name,
                    max_hops=max_hops - 1,
                    _visited=visited,
                )
                if hit is not None:
                    found = hit
                    break
        return found

    return None


_C_CPP_HDR_EXTS: frozenset[str] = frozenset({".h", ".hpp", ".hh", ".hxx"})
_C_CPP_INCLUDE_DIR_NAMES: frozenset[str] = frozenset({"include", "inc"})
_C_CPP_SRC_DIR_NAMES: frozenset[str] = frozenset({"include", "inc", "src", "source"})
_GO_MODULE_LINE_RE = re.compile(r'^\s*module\s+("([^"]+)"|(\S+))')
_RUST_STD_CRATES: frozenset[str] = frozenset({"std", "core", "alloc", "proc_macro", "test"})


@dataclass(slots=True)
class _GenericFileIndex:
    by_basename: dict[str, list[str]]
    go_by_dir: dict[str, list[str]]
    go_by_dir_tail: dict[str, list[str]]
    java_kt_by_dir_tail: dict[str, list[str]]


def _build_generic_file_index(known_files: set[str]) -> _GenericFileIndex:
    by_basename: dict[str, list[str]] = {}
    go_by_dir: dict[str, list[str]] = {}
    go_by_dir_tail: dict[str, list[str]] = {}
    java_kt_by_dir_tail: dict[str, list[str]] = {}
    for p in sorted(known_files):
        base = posixpath.basename(p)
        by_basename.setdefault(base, []).append(p)
        if p.endswith(".go") and not p.endswith("_test.go"):
            d = posixpath.dirname(p)
            go_by_dir.setdefault(d, []).append(p)
            if d:
                parts = d.split("/")
                for i in range(len(parts)):
                    tail = "/".join(parts[i:])
                    go_by_dir_tail.setdefault(tail, []).append(p)
        elif p.endswith((".java", ".kt", ".kts")):
            d = posixpath.dirname(p)
            if d:
                parts = d.split("/")
                for i in range(len(parts)):
                    tail = "/".join(parts[i:])
                    java_kt_by_dir_tail.setdefault(tail, []).append(p)
    return _GenericFileIndex(
        by_basename=by_basename,
        go_by_dir=go_by_dir,
        go_by_dir_tail=go_by_dir_tail,
        java_kt_by_dir_tail=java_kt_by_dir_tail,
    )


def _common_dir_depth(a: str, b: str) -> int:
    ap = posixpath.dirname(a).split("/") if posixpath.dirname(a) else []
    bp = posixpath.dirname(b).split("/") if posixpath.dirname(b) else []
    n = 0
    for x, y in zip(ap, bp, strict=False):
        if x != y:
            break
        n += 1
    return n


def load_go_mod_map(
    contents: Mapping[str, tuple[bytes, object]],
) -> list[tuple[str, str]]:
    """Parse go.mod files into [(module_prefix, mod_dir)] sorted longest-prefix first."""
    mods: list[tuple[str, str]] = []
    for rel_path in sorted(contents):
        if posixpath.basename(rel_path) != "go.mod":
            continue
        raw = contents[rel_path][0].decode("utf-8", "replace")
        for line in raw.splitlines():
            clean = line.split("//", 1)[0].strip()
            if not clean:
                continue
            m = _GO_MODULE_LINE_RE.match(clean)
            if m is not None:
                mod_path = (m.group(2) or m.group(3) or "").strip().rstrip("/")
                if mod_path:
                    mods.append((mod_path, posixpath.dirname(rel_path)))
                break
    mods.sort(key=lambda item: (-len(item[0]), item[1]))
    return mods


def resolve_go_import(
    rel_path: str,
    specifier: str,
    known_files: set[str],
    go_modules: list[tuple[str, str]],
    *,
    generic_index: _GenericFileIndex | None = None,
) -> tuple[str | None, bool, str]:
    """Resolve Go import path via go.mod module prefix -> workspace package directory."""
    spec = specifier.strip().rstrip("/")
    if not spec:
        return None, True, "go_empty_specifier"

    def _pick_go_file(candidates: list[str], pkg_name: str) -> str | None:
        if not candidates:
            return None
        preferred = f"{pkg_name}.go" if pkg_name else ""
        for c in candidates:
            if posixpath.basename(c) == preferred:
                return c
        for c in candidates:
            if c != rel_path:
                return c
        return candidates[0]

    if go_modules:
        for mod_prefix, mod_dir in go_modules:
            if spec == mod_prefix or spec.startswith(mod_prefix + "/"):
                sub = spec[len(mod_prefix) :].lstrip("/")
                target_dir = f"{mod_dir}/{sub}".strip("/") if mod_dir else sub
                pkg_name = (
                    posixpath.basename(target_dir) if target_dir else posixpath.basename(spec)
                )
                if generic_index is not None:
                    hits = generic_index.go_by_dir.get(target_dir, [])
                else:
                    hits = sorted(
                        p
                        for p in known_files
                        if p.endswith(".go")
                        and not p.endswith("_test.go")
                        and posixpath.dirname(p) == target_dir
                    )
                chosen = _pick_go_file(hits, pkg_name)
                if chosen is not None:
                    return chosen, False, "go_mod_prefix"
                return None, False, "go_mod_missing_package"
        return None, True, "go_external_or_stdlib"

    if "/" in spec:
        pkg_name = posixpath.basename(spec)
        if generic_index is not None:
            go_hits = generic_index.go_by_dir_tail.get(spec, [])
        else:
            go_hits = sorted(
                p
                for p in known_files
                if p.endswith(".go")
                and not p.endswith("_test.go")
                and (posixpath.dirname(p) == spec or posixpath.dirname(p).endswith("/" + spec))
            )
        chosen = _pick_go_file(go_hits, pkg_name)
        if chosen is not None:
            return chosen, False, "go_package_dir"
    return None, True, "go_external_or_stdlib"


def load_cargo_crate_map(
    contents: Mapping[str, tuple[bytes, object]],
    known_files: set[str],
) -> dict[str, str]:
    """Map normalized Rust crate names from workspace Cargo.toml files to their src root dirs."""
    crates: dict[str, str] = {}
    for rel_path in sorted(contents):
        if posixpath.basename(rel_path) != "Cargo.toml":
            continue
        raw = contents[rel_path][0].decode("utf-8", "replace")
        try:
            doc = tomllib.loads(raw)
        except Exception:
            continue
        pkg = doc.get("package")
        if not isinstance(pkg, dict) or not isinstance(pkg.get("name"), str):
            continue
        crate_ident = pkg["name"].strip().replace("-", "_")
        if not crate_ident:
            continue
        cdir = posixpath.dirname(rel_path)
        src_dir = f"{cdir}/src" if cdir else "src"
        if any(p.startswith(src_dir + "/") and p.endswith(".rs") for p in known_files):
            crates[crate_ident] = src_dir
        else:
            crates[crate_ident] = cdir
    return crates


def rust_crate_roots(known_files: set[str]) -> list[str]:
    """Discover Rust crate source roots sorted deepest-first for multi-crate workspaces."""
    roots: set[str] = set()
    for p in known_files:
        base = posixpath.basename(p)
        d = posixpath.dirname(p)
        if base == "Cargo.toml":
            src_cand = f"{d}/src" if d else "src"
            roots.add(src_cand)
            if d:
                roots.add(d)
        elif base == "lib.rs" or (
            base == "main.rs" and not d.endswith("/bin") and d != "bin"
        ):
            roots.add(d)
    if not roots:
        roots.update({"src", ""})
    else:
        roots.add("")
    return sorted(roots, key=lambda r: (-len(r), r))


def _nearest_rust_crate_root(rel_path: str, crate_roots: list[str]) -> str:
    for root in crate_roots:
        if not root:
            continue
        if rel_path.startswith(root + "/"):
            return root
    return "src" if "src" in crate_roots else ""


def _probe_rust_mod(base_dir: str, segs: list[str], known_files: set[str]) -> str | None:
    max_strip = min(2, len(segs))
    for strip in range(max_strip + 1):
        sub = segs[: len(segs) - strip]
        if sub:
            rel = "/".join(sub)
            cand_base = f"{base_dir}/{rel}" if base_dir else rel
            for cand in (f"{cand_base}.rs", f"{cand_base}/mod.rs"):
                if cand in known_files:
                    return cand
        else:
            cands: list[str] = []
            if base_dir:
                cands.extend(
                    (
                        f"{base_dir}/mod.rs",
                        f"{base_dir}.rs",
                        f"{base_dir}/lib.rs",
                        f"{base_dir}/main.rs",
                    )
                )
            else:
                cands.extend(("lib.rs", "main.rs", "mod.rs"))
            for cand in cands:
                if cand in known_files:
                    return cand
    return None


def resolve_rust_import(
    rel_path: str,
    imp: ExtractedImport,
    known_files: set[str],
    crate_roots: list[str],
    *,
    cargo_crates: Mapping[str, str] | None = None,
) -> tuple[str | None, bool, str]:
    """Resolve Rust `mod <name>;` and `use crate::/super::/self::/...` imports."""
    spec = imp.module_specifier.strip().lstrip(":")
    if not spec:
        return None, True, "rust_empty_specifier"
    base_name = posixpath.basename(rel_path)
    src_dir = posixpath.dirname(rel_path)
    if base_name in ("mod.rs", "lib.rs", "main.rs"):
        cur_mod_dir = src_dir
    else:
        stem = posixpath.splitext(base_name)[0]
        cur_mod_dir = f"{src_dir}/{stem}" if src_dir else stem

    if imp.relative_level > 0:
        mod_name = spec.replace("::", "/")
        for base in (cur_mod_dir, src_dir):
            cand_base = f"{base}/{mod_name}" if base else mod_name
            for cand in (f"{cand_base}.rs", f"{cand_base}/mod.rs"):
                if cand in known_files and cand != rel_path:
                    return cand, False, "rust_mod_decl"
        return None, False, "rust_missing_mod"

    parts = [seg for seg in spec.split("::") if seg and seg != "*"]
    if not parts:
        return None, True, "rust_empty_use"

    head = parts[0]
    if head == "crate":
        root = _nearest_rust_crate_root(rel_path, crate_roots)
        hit = _probe_rust_mod(root, parts[1:], known_files)
        return (hit, False, "rust_use_crate") if hit else (None, False, "rust_missing_crate_mod")

    if head == "self":
        hit = _probe_rust_mod(cur_mod_dir, parts[1:], known_files)
        return (hit, False, "rust_use_self") if hit else (None, False, "rust_missing_self_mod")

    if head == "super":
        up = 0
        while up < len(parts) and parts[up] == "super":
            up += 1
        target_base = cur_mod_dir
        for _ in range(up):
            if not target_base:
                return None, False, "rust_super_beyond_root"
            target_base = posixpath.dirname(target_base)
        hit = _probe_rust_mod(target_base, parts[up:], known_files)
        return (hit, False, "rust_use_super") if hit else (None, False, "rust_missing_super_mod")

    if cargo_crates and head in cargo_crates:
        hit = _probe_rust_mod(cargo_crates[head], parts[1:], known_files)
        if hit:
            return hit, False, "rust_workspace_crate"

    if head not in _RUST_STD_CRATES:
        root = _nearest_rust_crate_root(rel_path, crate_roots)
        root_mod = f"{root}/{head}" if root else head
        if f"{root_mod}.rs" in known_files or f"{root_mod}/mod.rs" in known_files:
            hit = _probe_rust_mod(root, parts, known_files)
            if hit:
                return hit, False, "rust_crate_root_mod"

    return None, True, "rust_external_crate"


def resolve_java_kotlin_import(
    rel_path: str,
    specifier: str,
    known_files: set[str],
    *,
    generic_index: _GenericFileIndex | None = None,
    table: SymbolTable | None = None,
) -> tuple[str | None, bool, str]:
    """Resolve Java/Kotlin package imports (including `import static` and Kotlin `as` aliases)."""
    spec = specifier.strip().rstrip(";")
    if not spec:
        return None, True, "java_kotlin_empty"
    is_wildcard = spec.endswith(".*")
    clean = spec[:-2] if is_wildcard else spec
    parts = [p for p in clean.split(".") if p]
    if not parts:
        return None, True, "java_kotlin_empty"

    src_ext = posixpath.splitext(rel_path)[1].lower()
    exts = (".java", ".kt", ".kts") if src_ext == ".java" else (".kt", ".kts", ".java")

    def _find_suffix(rel_suffix: str) -> str | None:
        base = posixpath.basename(rel_suffix)
        suffix = "/" + rel_suffix
        if generic_index is not None:
            pool = generic_index.by_basename.get(base, ())
            matches = [p for p in pool if p == rel_suffix or p.endswith(suffix)]
        else:
            matches = [p for p in known_files if p == rel_suffix or p.endswith(suffix)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            scored = sorted(
                ((_common_dir_depth(rel_path, m), m) for m in matches),
                key=lambda item: (-item[0], item[1]),
            )
            if scored[0][0] > scored[1][0]:
                return scored[0][1]
            same_ext = [m for m in matches if posixpath.splitext(m)[1].lower() == src_ext]
            if len(same_ext) == 1:
                return same_ext[0]
        return None

    if not is_wildcard:
        rel_path_base = "/".join(parts)
        for ext in exts:
            hit = _find_suffix(rel_path_base + ext)
            if hit is not None:
                return hit, False, "java_kotlin_class"
        if len(parts) >= 2:
            parent_base = "/".join(parts[:-1])
            for ext in exts:
                hit = _find_suffix(parent_base + ext)
                if hit is not None:
                    return hit, False, "java_kotlin_static_or_nested"
            if table is not None:
                leaf = parts[-1]
                pkg_dir = parent_base
                sym_files = sorted(
                    {
                        n.file_path
                        for n in table.by_short_name.get(leaf, ())
                        if n.file_path
                        and n.file_path.endswith((".kt", ".kts", ".java"))
                        and (
                            posixpath.dirname(n.file_path) == pkg_dir
                            or posixpath.dirname(n.file_path).endswith("/" + pkg_dir)
                        )
                    }
                )
                if len(sym_files) == 1:
                    return sym_files[0], False, "kotlin_pkg_symbol"
        return None, True, "java_kotlin_external"

    pkg_dir = "/".join(parts)
    if generic_index is not None:
        pkg_files = generic_index.java_kt_by_dir_tail.get(pkg_dir, [])
    else:
        pkg_files = sorted(
            p
            for p in known_files
            if p.endswith((".java", ".kt", ".kts"))
            and (posixpath.dirname(p) == pkg_dir or posixpath.dirname(p).endswith("/" + pkg_dir))
        )
    if len(pkg_files) == 1:
        return pkg_files[0], False, "java_kotlin_wildcard_unique"
    if len(pkg_files) > 1:
        return None, False, "java_kotlin_wildcard_pkg"
    return None, True, "java_kotlin_external"


def c_cpp_include_roots(known_files: set[str]) -> tuple[list[str], list[str]]:
    """Discover workspace C/C++ include roots -> (explicit_include_dirs, all_include_dirs)."""
    explicit: set[str] = set()
    all_roots: set[str] = {""}
    for p in known_files:
        if posixpath.splitext(p)[1].lower() not in _C_CPP_HDR_EXTS:
            continue
        cur = posixpath.dirname(p)
        while cur:
            base = posixpath.basename(cur).lower()
            if base in _C_CPP_INCLUDE_DIR_NAMES:
                explicit.add(cur)
                all_roots.add(cur)
            elif base in _C_CPP_SRC_DIR_NAMES:
                all_roots.add(cur)
            cur = posixpath.dirname(cur)
    return sorted(explicit), sorted(all_roots)


def resolve_c_cpp_import(
    rel_path: str,
    imp: ExtractedImport,
    known_files: set[str],
    include_roots: list[str],
    explicit_include_roots: list[str],
    *,
    generic_index: _GenericFileIndex | None = None,
) -> tuple[str | None, bool, str]:
    """Resolve C/C++ quoted `#include "..."` and workspace `#include <...>` headers."""
    spec = imp.module_specifier.replace("\\", "/").strip()
    if not spec:
        return None, True, "c_cpp_empty"
    src_dir = posixpath.dirname(rel_path)
    clean = spec
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.lstrip("/")

    def _ordered_roots(roots: list[str]) -> list[str]:
        return sorted(
            roots,
            key=lambda r: (-_common_dir_depth(rel_path, f"{r}/x" if r else "x"), len(r), r),
        )

    if imp.relative_level > 0:
        rel_cand = posixpath.normpath(posixpath.join(src_dir, spec))
        if rel_cand != ".." and not rel_cand.startswith("../") and rel_cand in known_files:
            return rel_cand, False, "c_cpp_relative"
        if clean in known_files:
            return clean, False, "c_cpp_root"
        for root in _ordered_roots(include_roots):
            cand = posixpath.normpath(f"{root}/{clean}") if root else clean
            if cand != ".." and not cand.startswith("../") and cand in known_files:
                return cand, False, "c_cpp_include_dir"
        base = posixpath.basename(clean)
        pool = (
            generic_index.by_basename.get(base, ())
            if generic_index is not None
            else [p for p in known_files if posixpath.basename(p) == base]
        )
        if "/" in clean:
            suffix = "/" + clean
            matches = [p for p in pool if p == clean or p.endswith(suffix)]
            if len(matches) == 1:
                return matches[0], False, "c_cpp_unique_suffix"
        else:
            hdr_matches = [
                p for p in pool if posixpath.splitext(p)[1].lower() in _C_CPP_HDR_EXTS
            ]
            if len(hdr_matches) == 1:
                return hdr_matches[0], False, "c_cpp_unique_header"
        return None, False, "c_cpp_missing_local_header"

    for root in _ordered_roots(explicit_include_roots):
        cand = posixpath.normpath(f"{root}/{clean}") if root else clean
        if cand != ".." and not cand.startswith("../") and cand in known_files:
            return cand, False, "c_cpp_workspace_include_root"
    if "/" in clean:
        base = posixpath.basename(clean)
        suffix = "/" + clean
        pool = (
            generic_index.by_basename.get(base, ())
            if generic_index is not None
            else [p for p in known_files if posixpath.basename(p) == base]
        )
        matches = [
            p
            for p in pool
            if (p == clean or p.endswith(suffix))
            and ("/include/" in f"/{p}" or "/inc/" in f"/{p}")
        ]
        if len(matches) == 1:
            return matches[0], False, "c_cpp_workspace_include_suffix"
    return None, True, "c_cpp_system_header"


def _resolve_generic_import(
    rel_path: str,
    specifier: str,
    known_files: set[str],
    *,
    generic_index: _GenericFileIndex | None = None,
) -> tuple[str | None, bool, str]:
    spec = specifier.strip().rstrip(";")
    if not spec:
        return None, True, "empty_specifier"
    src_dir = posixpath.dirname(rel_path)
    if spec.startswith((".", "./", "../")):
        cand = posixpath.normpath(posixpath.join(src_dir, spec))
        if cand in known_files:
            return cand, False, "generic_relative"
    rel_cand = posixpath.normpath(posixpath.join(src_dir, spec))
    if rel_cand in known_files:
        return rel_cand, False, "generic_same_dir"
    normalized = spec.replace("\\", "/").replace("::", "/").lstrip("/")
    ext_guess = posixpath.splitext(rel_path)[1].lower()
    if "." in normalized and "/" not in normalized:
        cand_path = normalized.replace(".", "/") + ext_guess
    elif "." in posixpath.basename(normalized):
        cand_path = normalized
    else:
        dotted = normalized.replace(".", "/")
        cand_path = dotted + ext_guess
    cand_norm = cand_path.lstrip("/")
    suffix = "/" + cand_norm
    cand_base = posixpath.basename(cand_norm)
    if generic_index is not None:
        pool = generic_index.by_basename.get(cand_base, ())
        matches = [p for p in pool if p == cand_norm or p.endswith(suffix)]
    else:
        matches = [p for p in known_files if p == cand_norm or p.endswith(suffix)]
    if len(matches) == 1:
        return matches[0], False, "generic_unique_suffix"
    if len(matches) > 1:
        same_ext = [p for p in matches if posixpath.splitext(p)[1].lower() == ext_guess]
        if len(same_ext) == 1:
            return same_ext[0], False, "generic_unique_ext_suffix"
        return None, False, "generic_ambiguous"
    return None, True, "generic_external"


@dataclass(slots=True)
class StructuralImportContext:
    """Reusable workspace-level indices for Go, Rust, Java/Kotlin, and C/C++ resolution."""

    go_modules: list[tuple[str, str]] | None = None
    rust_roots: list[str] | None = None
    cargo_crates: dict[str, str] | None = None
    c_explicit_roots: list[str] | None = None
    c_all_roots: list[str] | None = None
    generic_index: _GenericFileIndex | None = None


def resolve_structural_import(
    rel_path: str,
    language: str,
    imp: ExtractedImport,
    known_files: set[str],
    contents: Mapping[str, tuple[bytes, object]],
    ctx: StructuralImportContext,
    *,
    table: SymbolTable | None = None,
) -> tuple[str | None, bool, str]:
    """Dispatch import resolution for Go, Rust, Java/Kotlin, C/C++, and other languages."""
    if ctx.generic_index is None:
        ctx.generic_index = _build_generic_file_index(known_files)
    if language == "go":
        if ctx.go_modules is None:
            ctx.go_modules = load_go_mod_map(contents)
        return resolve_go_import(
            rel_path,
            imp.module_specifier,
            known_files,
            ctx.go_modules,
            generic_index=ctx.generic_index,
        )
    if language == "rust":
        if ctx.rust_roots is None:
            ctx.rust_roots = rust_crate_roots(known_files)
        if ctx.cargo_crates is None:
            ctx.cargo_crates = load_cargo_crate_map(contents, known_files)
        return resolve_rust_import(
            rel_path,
            imp,
            known_files,
            ctx.rust_roots,
            cargo_crates=ctx.cargo_crates,
        )
    if language in ("java", "kotlin"):
        return resolve_java_kotlin_import(
            rel_path,
            imp.module_specifier,
            known_files,
            generic_index=ctx.generic_index,
            table=table,
        )
    if language in ("c", "cpp"):
        if ctx.c_explicit_roots is None or ctx.c_all_roots is None:
            ctx.c_explicit_roots, ctx.c_all_roots = c_cpp_include_roots(known_files)
        return resolve_c_cpp_import(
            rel_path,
            imp,
            known_files,
            ctx.c_all_roots,
            ctx.c_explicit_roots,
            generic_index=ctx.generic_index,
        )
    return _resolve_generic_import(
        rel_path,
        imp.module_specifier,
        known_files,
        generic_index=ctx.generic_index,
    )


def resolve_all_imports(
    table: SymbolTable,
    contents: Mapping[str, tuple[bytes, object]],
    file_hashes: dict[str, str],
    generation: int,
    *,
    known_files: set[str] | None = None,
    target_files: set[str] | None = None,
) -> ImportResolutionResult:
    """Resolve all file imports and populate IMPORTS edges + local binding maps."""
    result = ImportResolutionResult()
    all_known = known_files if known_files is not None else set(file_hashes)
    tsconfigs = load_tsconfig_map(contents)
    pkg_roots = list(dict.fromkeys(python_import_roots(all_known) or ["", "src"]))
    sorted_pkgs = sorted(table.package_names.items(), key=lambda kv: -len(kv[0]))
    pkg_json_cache: dict[str, dict[str, object] | None] = {}
    struct_ctx = StructuralImportContext()
    seen_edges: set[str] = set()
    active_set = sorted(
        p for p in table.extractions if target_files is None or p in target_files
    )

    for rel_path in active_set:
        ext = table.extractions[rel_path]
        fhash = file_hashes.get(rel_path, "")
        src_fkey = file_node_key(rel_path)
        f_spec_map = result.specifier_map.setdefault(rel_path, {})
        f_bindings = result.local_import_bindings.setdefault(rel_path, {})

        for imp in ext.imports:
            if ext.language == "python":
                target_file, is_ext, note = resolve_python_import(
                    rel_path, imp, all_known, pkg_roots
                )
            elif ext.language in ("javascript", "jsx", "typescript", "tsx"):
                target_file, is_ext, note = resolve_js_ts_specifier(
                    rel_path,
                    imp.module_specifier,
                    all_known,
                    tsconfigs,
                    table.package_names,
                    contents,
                    sorted_pkgs=sorted_pkgs,
                    pkg_json_cache=pkg_json_cache,
                )
            else:
                target_file, is_ext, note = resolve_structural_import(
                    rel_path,
                    ext.language,
                    imp,
                    all_known,
                    contents,
                    struct_ctx,
                    table=table,
                )

            f_spec_map[imp.module_specifier] = target_file
            for orig, alias in imp.imported_names:
                if orig != "__side_effect__":
                    f_bindings[alias] = (target_file, orig, is_ext)

            if target_file is not None and target_file != rel_path:
                dst_fkey = file_node_key(target_file)
                ekey = f"imports:{src_fkey}->{dst_fkey}"
                if ekey not in seen_edges:
                    seen_edges.add(ekey)
                    result.edges.append(
                        GraphEdge(
                            edge_key=ekey,
                            src_key=src_fkey,
                            dst_key=dst_fkey,
                            family=RelationFamily.IMPORTS,
                            subtype="reexport" if imp.is_reexport else "module",
                            confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.IMPORT_BINDING],
                            provenance=note,
                            resolution_tier=ResolutionTier.IMPORT_BINDING,
                            trusted=True,
                            source_file=rel_path,
                            byte_start=imp.byte_start,
                            byte_end=imp.byte_end,
                            line_start=imp.line_start,
                            line_end=imp.line_end,
                            source_sha256=fhash,
                            generation=generation,
                            metadata={"specifier": imp.module_specifier},
                        )
                    )
                result.refs.append(
                    ReferenceSite(
                        ref_key=f"ref_imp:{rel_path}:{imp.byte_start}",
                        owner_key=src_fkey,
                        source_file=rel_path,
                        raw_name=imp.module_specifier,
                        kind="import",
                        byte_start=imp.byte_start,
                        byte_end=imp.byte_end,
                        line_start=imp.line_start,
                        line_end=imp.line_end,
                        resolution_status=ResolutionTier.IMPORT_BINDING,
                        provenance=note,
                        target_key=dst_fkey,
                        confidence=TIER_HEURISTIC_CONFIDENCE[ResolutionTier.IMPORT_BINDING],
                        evidence={"specifier": imp.module_specifier, "target_file": target_file},
                    )
                )
            elif target_file is None:
                tier = ResolutionTier.EXTERNAL if is_ext else ResolutionTier.UNRESOLVED
                ukey = unresolved_node_key(rel_path, "import", imp.module_specifier, imp.byte_start)
                if not is_ext:
                    result.unresolved_nodes[ukey] = GraphNode(
                        symbol_key=ukey,
                        kind=NodeKind.UNRESOLVED,
                        subtype="import",
                        qualname=imp.module_specifier,
                        short_name=imp.module_specifier,
                        file_path=rel_path,
                        byte_start=imp.byte_start,
                        byte_end=imp.byte_end,
                        line_start=imp.line_start,
                        line_end=imp.line_end,
                        metadata={"reason": note},
                    )
                result.refs.append(
                    ReferenceSite(
                        ref_key=f"ref_imp:{rel_path}:{imp.byte_start}",
                        owner_key=src_fkey,
                        source_file=rel_path,
                        raw_name=imp.module_specifier,
                        kind="import",
                        byte_start=imp.byte_start,
                        byte_end=imp.byte_end,
                        line_start=imp.line_start,
                        line_end=imp.line_end,
                        resolution_status=tier,
                        provenance=note,
                        target_key=None if is_ext else ukey,
                        confidence=TIER_HEURISTIC_CONFIDENCE[tier],
                        evidence={"specifier": imp.module_specifier},
                    )
                )

    return result
