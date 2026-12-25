"""Evidence-driven import and multi-hop re-export resolution (JS/TS + Python)."""

from __future__ import annotations

import json
import posixpath
import sys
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


@dataclass(slots=True)
class _GenericFileIndex:
    by_basename: dict[str, list[str]]
    go_by_dir_tail: dict[str, list[str]]


def _build_generic_file_index(known_files: set[str]) -> _GenericFileIndex:
    by_basename: dict[str, list[str]] = {}
    go_by_dir_tail: dict[str, list[str]] = {}
    for p in sorted(known_files):
        base = posixpath.basename(p)
        by_basename.setdefault(base, []).append(p)
        if p.endswith(".go") and not p.endswith("_test.go"):
            d = posixpath.dirname(p)
            if d:
                parts = d.split("/")
                for i in range(len(parts)):
                    tail = "/".join(parts[i:])
                    go_by_dir_tail.setdefault(tail, []).append(p)
    return _GenericFileIndex(by_basename=by_basename, go_by_dir_tail=go_by_dir_tail)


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
    if ext_guess == ".rs":
        cleaned = normalized
        for pref in ("crate/", "self/"):
            if cleaned.startswith(pref):
                cleaned = cleaned[len(pref) :]
        if cleaned.startswith("super/"):
            parent_dir = posixpath.dirname(src_dir)
            rs_cand = posixpath.normpath(posixpath.join(parent_dir, cleaned[len("super/") :]))
        else:
            rs_cand = posixpath.normpath(posixpath.join(src_dir, cleaned))
        for p_opt in (
            f"{rs_cand}.rs",
            f"{rs_cand}/mod.rs",
            f"src/{cleaned}.rs",
            f"src/{cleaned}/mod.rs",
        ):
            if p_opt in known_files:
                return p_opt, False, "rust_mod"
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
    if ext_guess == ".go":
        dir_norm = normalized.rstrip("/")
        if generic_index is not None:
            go_hits = generic_index.go_by_dir_tail.get(dir_norm, [])
        else:
            dir_suffix = "/" + dir_norm + "/"
            dir_prefix = dir_norm + "/"
            go_hits = sorted(
                p
                for p in known_files
                if p.endswith(".go")
                and not p.endswith("_test.go")
                and (p.startswith(dir_prefix) or dir_suffix in p)
                and posixpath.dirname(p).endswith(dir_norm)
            )
        if go_hits:
            return go_hits[0], False, "go_package_dir"
    if ext_guess in (".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"):
        hdr_name = posixpath.basename(normalized)
        if generic_index is not None:
            pool_h = generic_index.by_basename.get(hdr_name, ())
            hdr_hits = [p for p in pool_h if p == normalized or p.endswith("/" + hdr_name)]
        else:
            hdr_hits = [p for p in known_files if p == normalized or p.endswith("/" + hdr_name)]
        if len(hdr_hits) == 1:
            return hdr_hits[0], False, "c_cpp_header"
    return None, True, "generic_external"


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
    generic_index: _GenericFileIndex | None = None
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
                if generic_index is None:
                    generic_index = _build_generic_file_index(all_known)
                target_file, is_ext, note = _resolve_generic_import(
                    rel_path,
                    imp.module_specifier,
                    all_known,
                    generic_index=generic_index,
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
