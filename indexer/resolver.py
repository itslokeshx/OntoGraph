from __future__ import annotations

from collections import defaultdict
import json
import logging
from pathlib import Path, PurePosixPath
import posixpath
import re
import tomllib
from typing import Sequence

from indexer.graph_store import GraphStore
from indexer.models import (
    FileRow,
    RawImportRow,
    ResolutionStats,
    ResolvedEdge,
    TRUSTED_EDGE_CONFIDENCE,
)
from indexer.web import WEB_JS, WebIndex, clean_jsonc

logger = logging.getLogger(__name__)

JS_EXTENSIONS: tuple[str, ...] = (
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".vue",
    ".svelte",
)

GO_MAX_EDGES_PER_IMPORT = 20

GLOBAL_CALL_BLOCKLIST: frozenset[str] = frozenset(
    {
        "get",
        "set",
        "add",
        "run",
        "init",
        "main",
        "push",
        "pop",
        "open",
        "close",
        "read",
        "write",
        "send",
        "start",
        "stop",
        "update",
        "delete",
        "create",
        "find",
        "test",
        "handle",
        "apply",
        "call",
        "next",
        "done",
    }
)


class RepoPathIndex:
    def __init__(
        self,
        all_paths: set[str],
        js_configs: dict[str, tuple[str | None, dict[str, list[str]]]] | None = None,
        go_module: str | None = None,
        rust_packages: set[str] | None = None,
    ) -> None:
        self.all_paths = all_paths
        self.sorted_paths = sorted(all_paths)
        self.js_configs = js_configs or {}
        self.go_module = go_module
        self.rust_packages = set(rust_packages) if rust_packages else set()
        self.has_src_dir = any(p.startswith("src/") for p in self.sorted_paths)
        self.top_segments: set[str] = set()
        self.by_basename: dict[str, list[str]] = defaultdict(list)
        self.go_dirs: dict[str, list[str]] = defaultdict(list)
        self.java_dirs: dict[str, list[str]] = defaultdict(list)
        self.java_paths: list[str] = []
        self.header_paths: list[str] = []

        for path in self.sorted_paths:
            self.top_segments.add(path.split("/", 1)[0])
            base = path.rsplit("/", 1)[-1]
            self.by_basename[base].append(path)
            lower = path.lower()
            if lower.endswith(".go") and not lower.endswith("_test.go"):
                parent = path.rsplit("/", 1)[0] if "/" in path else ""
                self.go_dirs[parent].append(path)
            elif lower.endswith(".java"):
                self.java_paths.append(path)
                parent = path.rsplit("/", 1)[0] if "/" in path else ""
                self.java_dirs[parent].append(path)
            elif lower.endswith((".h", ".hpp", ".hh", ".hxx", ".c", ".cpp", ".cc", ".cxx")):
                self.header_paths.append(path)


def _build_repo_index(all_paths: set[str], store: GraphStore) -> RepoPathIndex:
    # Read only immutable manifest members. Project-supplied paths can never trigger host reads.
    snapshot = store.get_meta("snapshot")
    def content(path: str) -> str:
        if path not in all_paths or not snapshot:
            return ""
        return store.archive.source(snapshot, path).decode("utf8", "replace")

    js_configs = {}
    config_paths = [p for p in all_paths if posixpath.basename(p) in {"tsconfig.json", "jsconfig.json"}]
    for path in sorted(config_paths, key=lambda p: (posixpath.dirname(p), not p.endswith("tsconfig.json"))):
        directory = posixpath.dirname(path)
        if directory in js_configs:
            continue
        try:
            cfg = json.loads(clean_jsonc(content(path)))
        except (ValueError, RecursionError):
            continue
        opts = cfg.get("compilerOptions") if isinstance(cfg, dict) else None
        if isinstance(opts, dict):
            base = opts.get("baseUrl")
            base = posixpath.normpath(posixpath.join(directory, base)) if isinstance(base, str) else None
            mapping = opts.get("paths")
            aliases = {key: [value for value in values if isinstance(value, str)]
                       for key, values in mapping.items() if isinstance(values, list)} if isinstance(mapping, dict) else {}
            js_configs[directory] = (base, aliases)
    match = re.search(r"(?m)^\s*module\s+([^\s/]+(?:/[^\s]+)*)", content("go.mod"))
    go_module = match.group(1).strip('"') if match else None
    rust_pkgs = set()
    def cargo(path):
        try:
            return tomllib.loads(content(path))
        except (ValueError, RecursionError):
            return {}
    manifest = cargo("Cargo.toml")
    workspace = manifest.get("workspace", {})
    members = workspace.get("members", []) if isinstance(workspace, dict) else []
    manifests = [manifest]
    if isinstance(members, list):
        manifests.extend(cargo(posixpath.normpath(member + "/Cargo.toml")) for member in members
                         if isinstance(member, str))
    for m in manifests:
        pkg = m.get("package")
        name = pkg.get("name") if isinstance(pkg, dict) else None
        if isinstance(name, str):
            rust_pkgs.update((name,name.replace("-", "_")))
    return RepoPathIndex(
        all_paths,
        js_configs=js_configs,
        go_module=go_module,
        rust_packages=rust_pkgs,
    )


def _norm_posix(path: str) -> str:
    norm = posixpath.normpath(path)
    if norm == ".":
        return ""
    return norm.lstrip("/")


def _probe_python_module(base_rel: str, all_paths: set[str]) -> str | None:
    clean = _norm_posix(base_rel)
    if not clean or clean.startswith(".."):
        return None
    for candidate in (f"{clean}.py", f"{clean}/__init__.py", f"{clean}.pyi"):
        if candidate in all_paths:
            return candidate
    return None


def _resolve_python_import(src_path: str, imp: RawImportRow, index: RepoPathIndex) -> list[str]:
    raw = imp.raw.strip()
    if not raw:
        return []
    src_dir = src_path.rsplit("/", 1)[0] if "/" in src_path else ""

    if raw.startswith(".") or imp.kind == "relative":
        dots = 0
        while dots < len(raw) and raw[dots] == ".":
            dots += 1
        rest = raw[dots:]
        parts = src_dir.split("/") if src_dir else []
        up = max(0, dots - 1)
        if up > len(parts):
            return []
        base_parts = parts[: len(parts) - up] if up else parts
        mod_parts = [p for p in rest.split(".") if p]
        target_rel = "/".join((*base_parts, *mod_parts))
        if not mod_parts:
            init_cand = f"{target_rel}/__init__.py" if target_rel else "__init__.py"
            return [init_cand] if init_cand in index.all_paths else []
        hit = _probe_python_module(target_rel, index.all_paths)
        if hit:
            return [hit]
        if len(mod_parts) > 1:
            parent_rel = "/".join((*base_parts, *mod_parts[:-1]))
            parent_hit = _probe_python_module(parent_rel, index.all_paths)
            if parent_hit:
                return [parent_hit]
        return []

    mod_rel = raw.replace(".", "/")
    roots: list[str] = [""]
    if index.has_src_dir:
        roots.append("src")
    top_pkg = src_path.split("/", 1)[0] if "/" in src_path else ""
    if top_pkg and top_pkg not in roots:
        roots.append(top_pkg)

    for root in roots:
        cand = f"{root}/{mod_rel}" if root else mod_rel
        hit = _probe_python_module(cand, index.all_paths)
        if hit:
            return [hit]
    if "/" in mod_rel:
        parent_mod = mod_rel.rsplit("/", 1)[0]
        for root in roots:
            cand = f"{root}/{parent_mod}" if root else parent_mod
            hit = _probe_python_module(cand, index.all_paths)
            if hit:
                return [hit]
    return []


def _probe_js_path(base_rel: str, all_paths: set[str]) -> str | None:
    clean = posixpath.normpath(base_rel)
    if clean.startswith(".."):
        return None
    clean = clean.lstrip("/")
    if clean in all_paths:
        return clean
    if clean.endswith((".js", ".mjs", ".cjs")):
        stem = clean.rsplit(".", 1)[0]
        for ext in (".ts", ".tsx", ".mts", ".cts"):
            if f"{stem}{ext}" in all_paths:
                return f"{stem}{ext}"
    for ext in JS_EXTENSIONS:
        cand = f"{clean}{ext}"
        if cand in all_paths:
            return cand
    for ext in JS_EXTENSIONS:
        cand = f"index{ext}" if clean == "." else f"{clean}/index{ext}"
        if cand in all_paths:
            return cand
    return None


def _resolve_js_import(src_path: str, imp: RawImportRow, index: RepoPathIndex) -> list[str]:
    raw = imp.raw.strip()
    if not raw:
        return []
    src_dir = src_path.rsplit("/", 1)[0] if "/" in src_path else ""
    if raw.startswith("."):
        joined = f"{src_dir}/{raw}" if src_dir else raw
        hit = _probe_js_path(joined, index.all_paths)
        return [hit] if hit else []

    config_dir = src_dir
    while config_dir and config_dir not in index.js_configs:
        config_dir = posixpath.dirname(config_dir)
    base, aliases = index.js_configs.get(config_dir, (None, {}))
    targets = aliases.get(raw)
    if targets is None:
        matches = []
        for pattern in aliases:
            if pattern.count("*") == 1:
                prefix, suffix = pattern.split("*")
                if raw.startswith(prefix) and raw.endswith(suffix) and len(raw) >= len(prefix) + len(suffix):
                    matches.append((len(prefix), pattern, raw[len(prefix):len(raw) - len(suffix)]))
        if matches:
            _, pattern, capture = max(matches)
            targets = [target.replace("*", capture) for target in aliases[pattern]]
    for target in targets or ():
        hit = _probe_js_path(posixpath.join(base or config_dir, target), index.all_paths)
        if hit:
            return [hit]
    if base is not None:
        hit = _probe_js_path(posixpath.join(base, raw), index.all_paths)
        if hit:
            return [hit]
    return []


def _resolve_java_import(src_path: str, imp: RawImportRow, index: RepoPathIndex) -> list[str]:
    raw = imp.raw.strip()
    if not raw:
        return []
    if imp.kind == "wildcard" or raw.endswith(".*"):
        pkg = raw[:-2] if raw.endswith(".*") else raw
        pkg_suffix = pkg.replace(".", "/")
        matched_dirs = [
            d for d in index.java_dirs if d == pkg_suffix or d.endswith(f"/{pkg_suffix}")
        ]
        if not matched_dirs:
            return []
        best_dir = min(matched_dirs, key=lambda d: (d.count("/"), d))
        return list(index.java_dirs[best_dir])

    rel = raw.replace(".", "/")
    suffixes = [f"{rel}.java"]
    if "/" in rel:
        suffixes.append(f"{rel.rsplit('/', 1)[0]}.java")
    for sfx in suffixes:
        matches = [p for p in index.java_paths if p == sfx or p.endswith(f"/{sfx}")]
        if matches:
            best = min(matches, key=lambda p: (p.count("/"), p))
            return [best]
    return []


def _resolve_go_import(src_path: str, imp: RawImportRow, index: RepoPathIndex) -> list[str]:
    raw = imp.raw.strip().strip("/")
    if not raw:
        return []
    if index.go_module:
        if raw == index.go_module:
            return index.go_dirs.get("", [])[:GO_MAX_EDGES_PER_IMPORT]
        if raw.startswith(f"{index.go_module}/"):
            rel = raw[len(index.go_module) + 1 :]
            if rel in index.go_dirs:
                return index.go_dirs[rel][:GO_MAX_EDGES_PER_IMPORT]
            matches = [d for d in index.go_dirs if d.endswith(f"/{rel}")]
            if matches:
                best = min(matches, key=lambda d: (d.count("/"), d))
                return index.go_dirs[best][:GO_MAX_EDGES_PER_IMPORT]
        return []

    parts = raw.split("/")
    if "." not in parts[0]:
        if raw in index.go_dirs:
            return index.go_dirs[raw][:GO_MAX_EDGES_PER_IMPORT]
        return []
    for start in range(len(parts)):
        suffix = "/".join(parts[start:])
        if suffix in index.go_dirs:
            return index.go_dirs[suffix][:GO_MAX_EDGES_PER_IMPORT]
        matches = [d for d in index.go_dirs if d.endswith(f"/{suffix}")]
        if matches:
            best = min(matches, key=lambda d: (d.count("/"), d))
            return index.go_dirs[best][:GO_MAX_EDGES_PER_IMPORT]
    return []


def _resolve_c_include(src_path: str, imp: RawImportRow, index: RepoPathIndex) -> list[str]:
    raw = imp.raw.strip().replace("\\", "/")
    if not raw:
        return []
    src_dir = src_path.rsplit("/", 1)[0] if "/" in src_path else ""
    if imp.kind == "include_quoted":
        joined = posixpath.normpath(f"{src_dir}/{raw}" if src_dir else raw)
        if not joined.startswith("..") and joined.lstrip("/") in index.all_paths:
            return [joined.lstrip("/")]
    matches = [p for p in index.header_paths if p == raw or p.endswith(f"/{raw}")]
    if matches:
        best = min(matches, key=lambda p: (p.count("/"), p))
        return [best]
    return []


def _probe_rust_module(base_rel: str, all_paths: set[str]) -> str | None:
    clean = _norm_posix(base_rel)
    if not clean or clean.startswith(".."):
        return None
    for cand in (f"{clean}.rs", f"{clean}/mod.rs"):
        if cand in all_paths:
            return cand
    return None


def _resolve_rust_import(src_path: str, imp: RawImportRow, index: RepoPathIndex) -> list[str]:
    raw = imp.raw.strip()
    if not raw:
        return []
    src_dir = src_path.rsplit("/", 1)[0] if "/" in src_path else ""

    if "::" not in raw:
        base = f"{src_dir}/{raw}" if src_dir else raw
        hit = _probe_rust_module(base, index.all_paths)
        return [hit] if hit else []

    parts = [p for p in raw.split("::") if p and p != "*"]
    if not parts:
        return []

    head = parts[0]
    rest = parts[1:]
    crate_root = "src" if index.has_src_dir else ""
    if head == "crate" or head in index.rust_packages:
        base_parts = [crate_root] if crate_root else []
    elif head == "self":
        base_parts = src_dir.split("/") if src_dir else []
    elif head == "super":
        cur_parts = src_dir.split("/") if src_dir else []
        stem = PurePosixPath(src_path).stem
        if stem not in ("mod", "lib", "main"):
            base_parts = cur_parts
        elif cur_parts:
            base_parts = cur_parts[:-1]
        else:
            return []
        while rest and rest[0] == "super":
            rest = rest[1:]
            if not base_parts:
                return []
            base_parts = base_parts[:-1]
    else:
        return []

    for end in range(len(rest), 0, -1):
        cand = "/".join((*base_parts, *rest[:end]))
        hit = _probe_rust_module(cand, index.all_paths)
        if hit:
            return [hit]
    if head in index.rust_packages:
        for entry in ("lib.rs", "main.rs"):
            cand = f"{crate_root}/{entry}" if crate_root else entry
            if cand in index.all_paths:
                return [cand]
    return []


def _resolve_fallback_import(src_path: str, imp: RawImportRow, index: RepoPathIndex) -> list[str]:
    raw = imp.raw.strip().replace("\\", "/").replace("::", "/")
    if not raw:
        return []
    tail = raw.rsplit("/", 1)[-1].rsplit(".", 1)[-1]
    if not tail:
        return []
    exact = index.by_basename.get(tail, [])
    if len(exact) == 1:
        return exact
    stem_matches = [
        p for p in index.sorted_paths if PurePosixPath(p).stem == tail and p != src_path
    ]
    if len(stem_matches) == 1:
        return stem_matches
    return []


def resolve_single_import(
    src_path: str,
    language: str,
    imp: RawImportRow,
    index: RepoPathIndex,
) -> list[str]:
    if language == "python":
        targets = _resolve_python_import(src_path, imp, index)
    elif language in ("javascript", "typescript", "tsx"):
        targets = _resolve_js_import(src_path, imp, index)
    elif language == "java":
        targets = _resolve_java_import(src_path, imp, index)
    elif language == "go":
        targets = _resolve_go_import(src_path, imp, index)
    elif language in ("cpp", "c"):
        targets = _resolve_c_include(src_path, imp, index)
    elif language == "rust":
        targets = _resolve_rust_import(src_path, imp, index)
    else:
        targets = _resolve_fallback_import(src_path, imp, index)
    return sorted({t for t in targets if t != src_path})


def _is_external_import(
    src_path: str,
    language: str,
    raw_imp: str,
    resolved_targets: list[str],
    index: RepoPathIndex,
    imp_kind: str = "import",
) -> bool:
    if resolved_targets:
        return False
    raw = raw_imp.strip()
    if not raw:
        return False
    if language == "go":
        return not raw.startswith(".")
    if language in ("javascript", "typescript", "tsx"):
        return not raw.startswith((".", "/"))
    if language == "python":
        if raw.startswith("."):
            return False
        head = raw.split(".", 1)[0]
        return (
            head not in index.top_segments
            and f"{head}.py" not in index.top_segments
            and f"src/{head}.py" not in index.all_paths
            and not any(p.startswith(f"src/{head}/") for p in index.sorted_paths)
        )
    if language == "rust":
        if raw.startswith(("std::", "core::", "alloc::", "proc_macro::", "test::")):
            return True
        if raw in ("std", "core", "alloc", "proc_macro", "test"):
            return True
        if "::" in raw:
            head = raw.split("::", 1)[0]
            if head in ("crate", "self", "super") or head in index.rust_packages:
                return False
            src_dir = src_path.rsplit("/", 1)[0] if "/" in src_path else ""
            local_mod = f"{src_dir}/{head}" if src_dir else head
            return _probe_rust_module(local_mod, index.all_paths) is None
        return False
    if language in ("java", "kotlin", "csharp"):
        return "." in raw
    if language in ("cpp", "c"):
        return imp_kind == "include_angle"
    return False


def resolve_imports(
    store: GraphStore,
    target_paths: Sequence[str],
    repo_root: Path | None = None,
) -> tuple[list[ResolvedEdge], int, int]:
    files_map = store.files_by_path()
    file_node_map = store.file_node_ids_by_path()
    index = _build_repo_index(set(files_map.keys()), store)

    id_to_file: dict[int, FileRow] = {f.id: f for f in files_map.values()}
    target_ids = sorted({files_map[p].id for p in target_paths if p in files_map})
    raw_imports = store.raw_imports_for_files(target_ids)

    seen_pairs: set[tuple[int, int]] = set()
    edges: list[ResolvedEdge] = []
    resolved_raw_count = 0
    import_evidence = []

    for imp in raw_imports:
        src_file = id_to_file.get(imp.file_id)
        if src_file is None:
            continue
        src_nid = file_node_map.get(src_file.path)
        if src_nid is None:
            continue
        targets = resolve_single_import(src_file.path, src_file.language, imp, index)
        external = _is_external_import(src_file.path,src_file.language,imp.raw,targets,index,imp.kind)
        outcome = "internal" if targets else ("external_by_policy" if external else "unresolved")
        import_evidence.append((outcome,json.dumps(targets),imp.id))
        if targets:
            resolved_raw_count += 1
        for tgt_path in targets:
            dst_nid = file_node_map.get(tgt_path)
            if dst_nid is None or dst_nid == src_nid:
                continue
            pair = (src_nid, dst_nid)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            edges.append(
                ResolvedEdge(
                    src=src_nid,
                    dst=dst_nid,
                    type="IMPORTS",
                    weight=1.0,
                    confidence=1.0,
                    tier=None,
                )
            )

    store._conn.executemany("UPDATE raw_imports SET outcome=?,targets=? WHERE id=?", import_evidence)
    edges.sort(key=lambda e: (e.src, e.dst))
    return edges, len(raw_imports), resolved_raw_count


SAME_PACKAGE_LANGUAGES: frozenset[str] = frozenset({"go", "java", "kotlin", "csharp"})

TIER_PRIORITY: dict[str, int] = {
    "same_file": 6,
    "typed_member": 5,
    "same_package": 4,
    "imported": 3,
    "unique_global": 2,
    "member_guess": 1,
}


def _enclosing_class_prefix(qualified_name: str) -> tuple[str | None, str | None]:
    base = qualified_name.split("#", 1)[0]
    if "::" in base:
        cls = base.rsplit("::", 1)[0]
        return cls.rsplit("::", 1)[-1], f"{cls}::"
    if "." in base:
        cls = base.rsplit(".", 1)[0]
        return cls.rsplit(".", 1)[-1], f"{cls}."
    return None, None


def _cpp_scope_prefixes(qualified_name: str) -> tuple[str, ...]:
    base = qualified_name.split("#", 1)[0]
    if "::" not in base:
        return ()
    parts = base.split("::")[:-1]
    out: list[str] = []
    for i in range(1, len(parts) + 1):
        out.append("::".join(parts[:i]) + "::")
    return tuple(out)


def _file_package_key(f: FileRow) -> tuple[str, str] | None:
    if f.language not in SAME_PACKAGE_LANGUAGES:
        return None
    parent = f.path.rsplit("/", 1)[0] if "/" in f.path else ""
    if f.language == "go":
        return ("go", f"{parent}:{f.package_name or ''}")
    if f.package_name:
        return (f.language, f.package_name)
    return (f.language, f"dir:{parent}")


def _file_module_qualifiers(f: FileRow) -> list[str]:
    names: list[str] = []
    if f.language == "go":
        if f.package_name:
            names.append(f.package_name)
        if "/" in f.path:
            parent_base = f.path.rsplit("/", 1)[0].rsplit("/", 1)[-1]
            if parent_base and parent_base not in names:
                names.append(parent_base)
        return names
    p = PurePosixPath(f.path)
    stem = p.stem
    if stem in ("__init__", "index", "mod") and p.parent.name:
        names.append(p.parent.name)
    elif stem:
        names.append(stem)
    return names


def _raw_import_qualifier(imp: RawImportRow, language: str) -> str | None:
    raw = imp.raw.strip().strip("/")
    if not raw or raw.endswith("*"):
        return None
    if language == "go":
        return raw.rsplit("/", 1)[-1] or None
    if language == "python":
        cleaned = raw.lstrip(".")
        return cleaned.rsplit(".", 1)[-1] if cleaned else None
    if language in ("javascript", "typescript", "tsx"):
        tail = raw.rsplit("/", 1)[-1]
        if "." in tail:
            tail = tail.rsplit(".", 1)[0]
        return tail or None
    if language == "rust":
        return raw.rsplit("::", 1)[-1] or None
    if language in ("java", "kotlin", "csharp"):
        return raw.rsplit(".", 1)[-1] or None
    return None


def _allow_plain_candidate(
    language: str,
    caller_qname: str,
    cand_qname: str,
    cand_kind: str,
    callee_name: str,
    call_kind: str,
    same_file: bool,
) -> bool:
    if cand_kind == "operator":
        return False
    if call_kind == "new":
        if cand_kind == "constructor":
            return True
        if language in ("javascript", "typescript", "tsx", "python"):
            return cand_kind in ("function", "arrow") or (
                same_file and cand_kind == "nested" and caller_qname and cand_qname.startswith(f"{caller_qname}.")
            )
        return False

    if language == "go":
        if cand_kind == "function":
            return True
        return same_file and cand_kind == "nested" and bool(caller_qname) and cand_qname.startswith(f"{caller_qname}.")

    if language == "rust":
        if cand_kind == "function":
            return True
        return same_file and cand_kind == "nested" and bool(caller_qname) and cand_qname.startswith(f"{caller_qname}.")

    if language in ("python", "javascript", "typescript", "tsx"):
        if cand_kind in ("function", "arrow"):
            return True
        return same_file and cand_kind == "nested" and bool(caller_qname) and cand_qname.startswith(f"{caller_qname}.")

    if language in ("cpp", "c"):
        if "::" not in cand_qname:
            if cand_kind == "function":
                return True
            return same_file and cand_kind == "nested" and bool(caller_qname) and cand_qname.startswith(f"{caller_qname}.")
        prefixes = _cpp_scope_prefixes(caller_qname)
        if cand_kind not in ("nested", "operator"):
            for pref in prefixes:
                if cand_qname == f"{pref}{callee_name}":
                    return True
        return same_file and cand_kind == "nested" and bool(caller_qname) and cand_qname.startswith(f"{caller_qname}.")

    if language in ("java", "kotlin", "csharp"):
        if cand_kind == "nested":
            return same_file and bool(caller_qname) and cand_qname.startswith(f"{caller_qname}.")
        if cand_kind in ("function", "arrow"):
            return True
        if same_file and cand_kind == "method":
            _cn, cpref = _enclosing_class_prefix(caller_qname)
            return bool(cpref and cand_qname.startswith(cpref))
        return False

    return cand_kind in ("function", "arrow")


def _resolve_typed_class_method(
    class_name: str,
    callee_name: str,
    caller_node_id: int,
    file_id: int,
    pkg_fids: list[int],
    imp_fids: list[int],
    by_file_class_name: dict[tuple[int, str, str], list[int]],
    alternatives: set[int],
    same_file_tier: tuple[str, float],
    same_pkg_tier: tuple[str, float],
    imported_tier: tuple[str, float],
) -> tuple[tuple[int, str, float] | None, bool]:
    local = [
        nid
        for nid in by_file_class_name.get((file_id, class_name, callee_name), [])
        if nid != caller_node_id
    ]
    if len(local) == 1:
        return (local[0], same_file_tier[0], same_file_tier[1]), False
    if len(local) > 1:
        alternatives.update(local)
        return None, True

    if pkg_fids:
        pkg_cands = [
            nid
            for fid in pkg_fids
            if fid != file_id
            for nid in by_file_class_name.get((fid, class_name, callee_name), [])
            if nid != caller_node_id
        ]
        if len(pkg_cands) == 1:
            return (pkg_cands[0], same_pkg_tier[0], same_pkg_tier[1]), False
        if len(pkg_cands) > 1:
            alternatives.update(pkg_cands)
            return None, True

    if imp_fids:
        imp_cands = [
            nid
            for fid in imp_fids
            for nid in by_file_class_name.get((fid, class_name, callee_name), [])
            if nid != caller_node_id
        ]
        if len(imp_cands) == 1:
            return (imp_cands[0], imported_tier[0], imported_tier[1]), False
        if len(imp_cands) > 1:
            alternatives.update(imp_cands)
            return None, True

    return None, False


def _select_imported_target(
    cands: list[int],
    target_fid_set: set[int],
    nid_to_fid: dict[int, int],
    caller_fid: int,
    pkg_fid_set: set[int],
) -> tuple[int, str, float]:
    nid = cands[0]
    dfid = nid_to_fid.get(nid)
    if dfid == caller_fid:
        return (nid, "same_file", 1.0)
    if dfid in pkg_fid_set:
        return (nid, "same_package", 0.9)
    return (nid, "imported", 0.8)


def _resolve_calls_with_per_file(
    store: GraphStore,
    target_paths: Sequence[str],
    repo_root: Path | None = None,
    web: WebIndex | None = None,
    index: RepoPathIndex | None = None,
) -> tuple[
    list[ResolvedEdge],
    int,
    dict[str, int],
    int,
    int,
    dict[int, tuple[int, int, int, int, int, int]],
]:
    files_map = store.files_by_path()
    target_ids = sorted({files_map[p].id for p in target_paths if p in files_map})
    if not target_ids:
        return [], 0, {}, 0, 0, {}

    if index is None:
        index = _build_repo_index(set(files_map), store)
    if web is None:
        web = _web_index(store, files_map, index)
    id_to_file: dict[int, FileRow] = {f.id: f for f in files_map.values()}
    same_pkg_files: dict[tuple[str, str], list[int]] = defaultdict(list)
    file_pkg_key: dict[int, tuple[str, str] | None] = {}
    for f in files_map.values():
        pkey = _file_package_key(f)
        file_pkg_key[f.id] = pkey
        if pkey is not None:
            same_pkg_files[pkey].append(f.id)

    imported_map = store.imported_file_ids_map(target_ids)
    imp_by_qual: dict[int, dict[str, list[int]]] = {}
    for fid in target_ids:
        qmap: dict[str, list[int]] = defaultdict(list)
        for dst_fid in imported_map.get(fid, []):
            df = id_to_file.get(dst_fid)
            if df is None:
                continue
            for qname in _file_module_qualifiers(df):
                if dst_fid not in qmap[qname]:
                    qmap[qname].append(dst_fid)
        imp_by_qual[fid] = qmap

    unresolved_imp_quals: dict[int, set[str]] = defaultdict(set)
    import_ends: dict[tuple[int, str], int] = {}
    wildcard_imp_map: dict[int, list[int]] = defaultdict(list)
    wildcard_imp_seen: dict[int, set[int]] = defaultdict(set)
    for imp in store.raw_imports_for_files(target_ids):
        sf = id_to_file.get(imp.file_id)
        if sf is None:
            continue
        if imp.end_byte is not None:
            key = (imp.file_id, imp.raw)
            import_ends[key] = min(import_ends.get(key, imp.end_byte), imp.end_byte)
        q = _raw_import_qualifier(imp, sf.language)
        if q and q not in imp_by_qual.get(imp.file_id, {}):
            unresolved_imp_quals[imp.file_id].add(q)
        if imp.kind in ("wildcard", "include_quoted", "include_angle"):
            for tgt_path in resolve_single_import(sf.path, sf.language, imp, index):
                tgt_file = files_map.get(tgt_path)
                if tgt_file is not None and tgt_file.id != sf.id:
                    if tgt_file.id not in wildcard_imp_seen[sf.id]:
                        wildcard_imp_seen[sf.id].add(tgt_file.id)
                        wildcard_imp_map[sf.id].append(tgt_file.id)

    all_fns = store.all_functions_index()
    fn_qname: dict[int, str] = {}
    fn_kind: dict[int, str] = {}
    fn_fid: dict[int, int] = {}
    fn_end: dict[int, int | None] = {}
    by_file_name: dict[tuple[int, str], list[tuple[int, str, str]]] = defaultdict(list)
    by_file_qname: dict[tuple[int, str], list[tuple[int, str]]] = defaultdict(list)
    by_file_qname_line: dict[tuple[int, str, int], int] = {}
    by_file_class_name: dict[tuple[int, str, str], list[int]] = defaultdict(list)
    by_global_name: dict[str, list[tuple[int, int, str, str]]] = defaultdict(list)

    for nid, fid, name, qname, kind, start_line, end_byte in all_fns:
        fn_qname[nid] = qname
        fn_kind[nid] = kind
        fn_fid[nid] = fid
        fn_end[nid] = end_byte
        by_file_name[(fid, name)].append((nid, qname, kind))
        by_file_qname[(fid, qname)].append((nid, kind))
        by_file_qname_line[(fid, qname, start_line)] = nid
        by_global_name[name].append((nid, fid, qname, kind))
        if kind not in ("nested", "operator"):
            cls_name, _cls_prefix = _enclosing_class_prefix(qname)
            if cls_name:
                by_file_class_name[(fid, cls_name, name)].append(nid)

    imp_target_cache: dict[tuple[int, str], tuple[list[int], bool]] = {}

    def _resolve_lex_import(sf: FileRow, raw_target: str, line: int) -> tuple[list[int], bool]:
        key = (sf.id, raw_target)
        cached = imp_target_cache.get(key)
        if cached is not None:
            return cached
        imp_kind = "wildcard" if raw_target.endswith(".*") else "import"
        targets = resolve_single_import(
            sf.path,
            sf.language,
            RawImportRow(id=0, file_id=sf.id, raw=raw_target, kind=imp_kind, line=line),
            index,
        )
        tfids = [files_map[t].id for t in targets if t in files_map]
        is_ext = _is_external_import(sf.path, sf.language, raw_target, targets, index, imp_kind=imp_kind)
        res = (tfids, is_ext)
        imp_target_cache[key] = res
        return res

    raw_calls = store.raw_calls_for_files(target_ids)
    fixed_arities = store.fixed_arities() if any(f.language == "java" for f in files_map.values()) else {}
    best_edges: dict[tuple[int, int], ResolvedEdge] = {}
    per_file_counts: dict[int, list[int]] = {fid: [0, 0, 0, 0, 0, 0] for fid in target_ids}
    caller_calls = 0
    evidence = []
    candidate_rows = []

    for call in raw_calls:
        has_caller = call.caller_node_id is not None
        caller_calls += has_caller
        src_file = id_to_file[call.file_id]
        lang = src_file.language
        cname = call.callee_name
        caller_q = fn_qname.get(call.caller_node_id, "")
        resolved: tuple[int, str, float] | None = None
        alternatives: set[int] = set()
        was_ambiguous = False
        is_external = False
        handled_lexically = False

        pkey = file_pkg_key.get(call.file_id)
        pkg_fids = same_pkg_files.get(pkey, []) if pkey is not None else []
        pkg_fid_set = set(pkg_fids)
        imp_fids = imported_map.get(call.file_id, [])
        import_available = True
        if not has_caller and call.lexical_kind == "import" and lang in WEB_JS | {"python"}:
            imported_at = import_ends.get((call.file_id, call.lexical_target))
            import_available = imported_at is not None and call.start_byte is not None and imported_at <= call.start_byte
            if call.call_kind == "call" and call.lexical_symbol in (None, "*"):
                import_available = False

        if call.lexical_kind == "external":
            is_external = True
            handled_lexically = True
        elif call.lexical_kind == "local_shadow":
            handled_lexically = True
        elif call.lexical_kind == "internal_fn" and call.lexical_target:
            handled_lexically = True
            if "@" in call.lexical_target:
                qn_str, line_str = call.lexical_target.rsplit("@", 1)
                try:
                    target_nid = by_file_qname_line.get((call.file_id, qn_str, int(line_str)))
                except ValueError:
                    target_nid = None
                same_q = [nid for nid, _k in by_file_qname.get((call.file_id, qn_str), [])]
                if lang in {"cpp", "java", "csharp", "kotlin", "swift"} and len(same_q) > 1:
                    alternatives.update(same_q)
                    was_ambiguous = True
                elif target_nid is None and len(same_q) == 1:
                    target_nid = same_q[0]
                end = fn_end.get(target_nid)
                if not has_caller and lang in {"python", "javascript", "typescript", "tsx"} and (
                    end is None or call.start_byte is None or end > call.start_byte
                ):
                    target_nid = None
                if target_nid is not None and not was_ambiguous:
                    resolved = (target_nid, "same_file", 1.0)
        elif call.lexical_kind == "import" and call.lexical_target and import_available:
            tfids, is_ext = _resolve_lex_import(src_file, call.lexical_target, call.line)
            if is_ext:
                is_external = True
                handled_lexically = True
            elif tfids:
                tfid_set = set(tfids)
                export_name = None
                if lang in WEB_JS:
                    if call.call_kind == "call" and call.lexical_symbol not in (None, "*"):
                        export_name = call.lexical_symbol
                    elif (call.call_kind == "member" and call.lexical_symbol == "*"
                          and call.qualifier and call.qualifier.isidentifier() and not call.receiver_type):
                        export_name = cname
                export_paths = [id_to_file[fid].path for fid in tfids]
                use_exports = export_name is not None and any(web.exposes(p, export_name) for p in export_paths)
                if use_exports:
                    handled_lexically = True
                    candidates = web.functions_for(set().union(*(web.exported(p, export_name) for p in export_paths)))
                    if len(candidates) == 1:
                        resolved = _select_imported_target(list(candidates), tfid_set, fn_fid, call.file_id, pkg_fid_set)
                    elif candidates:
                        was_ambiguous = True
                        alternatives.update(candidates)
                elif call.call_kind in ("call", "new"):
                    handled_lexically = True
                    sym = call.lexical_symbol
                    lookup_names = [sym] if sym and sym not in ("*", "default") and sym != cname else []
                    if has_caller or not lookup_names:
                        lookup_names.append(cname)
                    for ln in lookup_names:
                        cands: list[int] = []
                        for tfid in tfids:
                            for nid, qn, k in by_file_name.get((tfid, ln), []):
                                if nid == call.caller_node_id or k == "nested":
                                    continue
                                if call.call_kind == "new":
                                    if k in ("constructor", "function", "arrow"):
                                        cands.append(nid)
                                elif k in ("function", "arrow", "associated", "trait_associated") or (
                                    lang == "java" and k in ("method", "constructor")
                                ):
                                    cands.append(nid)
                        if len(cands) == 1:
                            resolved = _select_imported_target(cands, tfid_set, fn_fid, call.file_id, pkg_fid_set)
                            break
                        if len(cands) > 1:
                            alternatives.update(cands)
                            was_ambiguous = True
                            break
                        if sym and sym not in ("*", "default") and call.call_kind == "new":
                            cls_cands = [
                                nid
                                for tfid in tfids
                                for nid in by_file_class_name.get((tfid, ln, "constructor"), [])
                            ]
                            if len(cls_cands) == 1:
                                resolved = _select_imported_target(cls_cands, tfid_set, fn_fid, call.file_id, pkg_fid_set)
                                break
                else:
                    handled_lexically = True
                    qual = (call.qualifier or "").strip()
                    q_tail = qual.rsplit("::", 1)[-1].rsplit(".", 1)[-1].strip()
                    if call.receiver_type is not None:
                        resolved, was_ambiguous = _resolve_typed_class_method(
                            class_name=call.receiver_type,
                            callee_name=cname,
                            caller_node_id=call.caller_node_id,
                            file_id=call.file_id,
                            pkg_fids=pkg_fids,
                            imp_fids=tfids,
                            by_file_class_name=by_file_class_name,
                            alternatives=alternatives,
                            same_file_tier=("typed_member", 0.9),
                            same_pkg_tier=("typed_member", 0.9),
                            imported_tier=("typed_member", 0.9),
                        )
                    else:
                        if q_tail and q_tail[0].isupper() and q_tail.isidentifier():
                            resolved, was_ambiguous = _resolve_typed_class_method(
                                class_name=q_tail,
                                callee_name=cname,
                                caller_node_id=call.caller_node_id,
                                file_id=call.file_id,
                                pkg_fids=pkg_fids,
                                imp_fids=tfids,
                                by_file_class_name=by_file_class_name,
                                alternatives=alternatives,
                                same_file_tier=("same_file", 1.0),
                                same_pkg_tier=("same_package", 0.9),
                                imported_tier=("imported", 0.8),
                            )
                        if resolved is None and not was_ambiguous:
                            mod_cands = [
                                nid
                                for tfid in tfids
                                for nid, _qn, k in by_file_name.get((tfid, cname), [])
                                if nid != call.caller_node_id and k not in ("nested", "operator")
                            ]
                            if len(mod_cands) == 1:
                                resolved = _select_imported_target(
                                    mod_cands, tfid_set, fn_fid, call.file_id, pkg_fid_set
                                )
                            elif len(mod_cands) > 1:
                                alternatives.update(mod_cands)
                                was_ambiguous = True

        if call.call_kind == "qualified" and not handled_lexically:
            qual = call.qualifier or ""
            absolute = qual.startswith("::")
            scope_name = qual.removeprefix("::")
            qualified = f"{scope_name}::{cname}" if scope_name else cname
            parent_scopes = () if absolute else tuple(reversed(_cpp_scope_prefixes(caller_q)))
            visible = {call.file_id, *imp_fids}
            for prefix in (*parent_scopes, ""):
                candidates = [
                    (nid, fid) for nid, fid, qname, kind in by_global_name.get(cname, [])
                    if fid in visible and qname.split("#", 1)[0] == prefix + qualified
                    and kind not in {"nested", "operator"}
                ]
                if len(candidates) == 1:
                    target, fid = candidates[0]
                    resolved = (target, "same_file", 1.0) if fid == call.file_id else (target, "imported", 0.8)
                elif candidates:
                    was_ambiguous = True
                    alternatives.update(nid for nid, _ in candidates)
                if candidates:
                    break
        elif not handled_lexically and has_caller:
            if call.is_member:
                qual = (call.qualifier or "").strip()
                if call.receiver_is_self:
                    is_super = qual == "super" or (qual.startswith("super(") and qual.endswith(")"))
                    cls_name, cls_prefix = _enclosing_class_prefix(caller_q)
                    local = by_file_name.get((call.file_id, cname), [])
                    if is_super and lang == "java":
                        # The spelling "super" alone does not identify a class in this file.
                        # The opt-in javac provider records the actual inherited declaration.
                        local_ids = []
                    elif is_super:
                        local_ids = [
                            nid
                            for nid, qn, _k in local
                            if nid != call.caller_node_id and (not cls_prefix or not qn.startswith(cls_prefix))
                        ]
                    elif cls_prefix:
                        local_ids = [nid for nid, qn, _k in local if qn.startswith(cls_prefix)]
                    else:
                        local_ids = [nid for nid, _qn, _k in local]
                    if len(local_ids) == 1:
                        resolved = (local_ids[0], "same_file", 1.0)
                    elif len(local_ids) > 1:
                        alternatives.update(local_ids)
                        was_ambiguous = True
                    elif not is_super and cls_name and pkg_fids:
                        pkg_ids = [
                            nid
                            for fid in pkg_fids
                            if fid != call.file_id
                            for nid in by_file_class_name.get((fid, cls_name, cname), [])
                        ]
                        if len(pkg_ids) == 1:
                            resolved = (pkg_ids[0], "same_package", 0.9)
                        elif len(pkg_ids) > 1:
                            alternatives.update(pkg_ids)
                            was_ambiguous = True

                elif call.receiver_type is not None:
                    resolved, was_ambiguous = _resolve_typed_class_method(
                        class_name=call.receiver_type,
                        callee_name=cname,
                        caller_node_id=call.caller_node_id,
                        file_id=call.file_id,
                        pkg_fids=pkg_fids,
                        imp_fids=imp_fids,
                        by_file_class_name=by_file_class_name,
                        alternatives=alternatives,
                        same_file_tier=("typed_member", 0.9),
                        same_pkg_tier=("typed_member", 0.9),
                        imported_tier=("typed_member", 0.9),
                    )

                else:
                    q_tail = qual.rsplit("::", 1)[-1].rsplit(".", 1)[-1].strip()
                    matched_imp_fids = imp_by_qual.get(call.file_id, {}).get(qual, [])
                    if q_tail and q_tail[0].isupper() and q_tail.isidentifier():
                        resolved, was_ambiguous = _resolve_typed_class_method(
                            class_name=q_tail,
                            callee_name=cname,
                            caller_node_id=call.caller_node_id,
                            file_id=call.file_id,
                            pkg_fids=pkg_fids,
                            imp_fids=imp_fids,
                            by_file_class_name=by_file_class_name,
                            alternatives=alternatives,
                            same_file_tier=("same_file", 1.0),
                            same_pkg_tier=("same_package", 0.9),
                            imported_tier=("imported", 0.8),
                        )
                        if resolved is None and not was_ambiguous and matched_imp_fids:
                            mod_cands = [
                                nid
                                for fid in matched_imp_fids
                                for nid, _qn, k in by_file_name.get((fid, cname), [])
                                if nid != call.caller_node_id and k not in ("nested", "operator")
                            ]
                            if len(mod_cands) == 1:
                                resolved = (mod_cands[0], "imported", 0.8)
                            elif len(mod_cands) > 1:
                                alternatives.update(mod_cands)
                                was_ambiguous = True
                    elif matched_imp_fids:
                        mod_cands = [
                            nid
                            for fid in matched_imp_fids
                            for nid, _qn, k in by_file_name.get((fid, cname), [])
                            if nid != call.caller_node_id and k not in ("nested", "operator")
                        ]
                        if len(mod_cands) == 1:
                            resolved = (mod_cands[0], "imported", 0.8)
                        elif len(mod_cands) > 1:
                            alternatives.update(mod_cands)
                            was_ambiguous = True
                    elif qual in unresolved_imp_quals.get(call.file_id, ()):
                        is_external = True
                    elif "::" in qual and lang in ("cpp", "c", "rust"):
                        ns_suffix = f"::{qual}::{cname}" if not qual.startswith("::") else f"{qual}::{cname}"
                        ns_exact = f"{qual}::{cname}"
                        ns_cands = [
                            nid
                            for nid, _fid, qn, k in by_global_name.get(cname, [])
                            if nid != call.caller_node_id
                            and k not in ("nested", "operator")
                            and (qn == ns_exact or qn.endswith(ns_suffix))
                        ]
                        if len(ns_cands) == 1:
                            dfid = fn_fid.get(ns_cands[0])
                            if dfid == call.file_id:
                                resolved = (ns_cands[0], "same_file", 1.0)
                            elif dfid in pkg_fid_set:
                                resolved = (ns_cands[0], "same_package", 0.9)
                            elif dfid in set(imp_fids):
                                resolved = (ns_cands[0], "imported", 0.8)
                            else:
                                resolved = (ns_cands[0], "typed_member", 0.9)
                        elif len(ns_cands) > 1:
                            alternatives.update(ns_cands)
                            was_ambiguous = True
                    else:
                        guess_cands = [
                            nid
                            for nid, _fid, _qn, k in by_global_name.get(cname, [])
                            if k not in ("nested", "operator")
                        ]
                        if len(guess_cands) > 1:
                            alternatives.update(guess_cands)
                            was_ambiguous = True
                        elif len(guess_cands) == 1 and guess_cands[0] != call.caller_node_id:
                            resolved = (guess_cands[0], "member_guess", 0.2)

            else:
                local_allowed = [
                    (nid, qn, k)
                    for nid, qn, k in by_file_name.get((call.file_id, cname), [])
                    if _allow_plain_candidate(lang, caller_q, qn, k, cname, call.call_kind, same_file=True)
                ]
                if len(local_allowed) > 1 and lang in ("java", "kotlin", "csharp", "cpp", "c"):
                    _cn, cls_prefix = _enclosing_class_prefix(caller_q)
                    if cls_prefix:
                        same_cls = [item for item in local_allowed if item[1].startswith(cls_prefix)]
                        if same_cls:
                            local_allowed = same_cls
                if len(local_allowed) == 1:
                    resolved = (local_allowed[0][0], "same_file", 1.0)
                elif len(local_allowed) > 1:
                    alternatives.update(nid for nid, _, _ in local_allowed)
                    was_ambiguous = True

                if resolved is None and not was_ambiguous and pkg_fids:
                    if lang in ("java", "csharp") and call.call_kind != "new":
                        raw_pkg_cands = [
                            nid
                            for fid in pkg_fids
                            if fid != call.file_id
                            for nid, _qn, k in by_file_name.get((fid, cname), [])
                            if k != "nested"
                        ]
                        if len(raw_pkg_cands) > 1:
                            alternatives.update(raw_pkg_cands)
                            was_ambiguous = True
                    else:
                        pkg_cands = [
                            nid
                            for fid in pkg_fids
                            if fid != call.file_id
                            for nid, qn, k in by_file_name.get((fid, cname), [])
                            if _allow_plain_candidate(lang, caller_q, qn, k, cname, call.call_kind, same_file=False)
                        ]
                        if len(pkg_cands) == 1:
                            resolved = (pkg_cands[0], "same_package", 0.9)
                        elif len(pkg_cands) > 1:
                            alternatives.update(pkg_cands)
                            was_ambiguous = True

                if resolved is None and not was_ambiguous:
                    w_imp_fids = wildcard_imp_map.get(call.file_id, [])
                    imp_cands = [
                        nid
                        for imp_fid in w_imp_fids
                        for nid, qn, k in by_file_name.get((imp_fid, cname), [])
                        if _allow_plain_candidate(lang, caller_q, qn, k, cname, call.call_kind, same_file=False)
                    ]
                    if len(imp_cands) == 1:
                        resolved = (imp_cands[0], "imported", 0.8)
                    elif len(imp_cands) > 1:
                        alternatives.update(imp_cands)
                        was_ambiguous = True

                if resolved is None and not was_ambiguous and call.call_kind == "call":
                    if len(cname) >= 4 and cname not in GLOBAL_CALL_BLOCKLIST:
                        glob_cands = [
                            nid
                            for nid, _fid, qn, k in by_global_name.get(cname, [])
                            if _allow_plain_candidate(lang, caller_q, qn, k, cname, call.call_kind, same_file=False)
                        ]
                        if len(glob_cands) == 1 and glob_cands[0] != call.caller_node_id:
                            resolved = (glob_cands[0], "unique_global", 0.4)
                        elif len(glob_cands) > 1:
                            alternatives.update(glob_cands)
                            was_ambiguous = True

        incompatible_arity = False
        if lang == "java" and call.call_kind == "new" and call.argument_count is not None and was_ambiguous:
            # Constructors belong to the instantiated class. Arity can eliminate fixed
            # signatures, while variadic or unknown signatures remain candidates.
            viable = {nid for nid in alternatives if fixed_arities.get(nid, call.argument_count) == call.argument_count}
            if len(viable) == 1 and not any(fn_kind[nid] != "constructor" for nid in alternatives):
                target = next(iter(viable))
                owners = {(fn_fid[nid], fn_qname[nid].rsplit(".", 1)[0]) for nid in alternatives}
                if target in fixed_arities and len(owners) == 1:
                    resolved = _select_imported_target([target], set(), fn_fid, call.file_id, pkg_fid_set)
            alternatives = viable
            incompatible_arity = not viable
            was_ambiguous = bool(viable) and resolved is None

        if resolved is not None and call.argument_count is not None:
            expected = fixed_arities.get(resolved[0])
            if expected is not None and expected != call.argument_count:
                resolved = None
                incompatible_arity = True

        if resolved:
            target, rule, confidence = resolved
            outcome = "internal" if confidence >= TRUSTED_EDGE_CONFIDENCE else "candidate"
        else:
            target = None
            outcome = ("external" if is_external else "ambiguous" if was_ambiguous else
                       "dynamic" if call.lexical_kind == "local_shadow" else "unresolved")
            rule = "incompatible_arity" if incompatible_arity else (call.lexical_kind or outcome)
        if outcome == "candidate":
            alternatives.add(target)
        candidate_rows.extend((call.id,nid) for nid in sorted(alternatives))
        evidence.append((outcome, rule, target, call.id))
        if not has_caller:
            continue
        counts = per_file_counts[call.file_id]
        if resolved is not None:
            dst_nid, tier, conf = resolved
            counts[0] += 1
            if conf >= TRUSTED_EDGE_CONFIDENCE:
                counts[1] += 1
            else:
                counts[2] += 1
            pair = (call.caller_node_id, dst_nid)
            new_edge = ResolvedEdge(
                src=call.caller_node_id,
                dst=dst_nid,
                type="CALLS",
                weight=1.0,
                confidence=conf,
                tier=tier,
            )
            prev = best_edges.get(pair)
            if prev is None or (conf, TIER_PRIORITY.get(tier, 0)) > (
                prev.confidence,
                TIER_PRIORITY.get(prev.tier or "", 0),
            ):
                best_edges[pair] = new_edge
        elif is_external:
            counts[3] += 1
        elif was_ambiguous:
            counts[4] += 1
        else:
            counts[5] += 1

    store.record_call_outcomes(evidence,candidate_rows)
    edges = sorted(best_edges.values(), key=lambda e: (e.src, e.dst))
    by_tier: dict[str, int] = defaultdict(int)
    for e in edges:
        by_tier[e.tier or "unknown"] += 1
    ambiguous = sum(v[4] for v in per_file_counts.values())
    unresolved = sum(v[5] for v in per_file_counts.values())
    per_file_tuples = {
        fid: (v[0], v[1], v[2], v[3], v[4], v[5]) for fid, v in per_file_counts.items()
    }
    return edges, caller_calls, dict(sorted(by_tier.items())), ambiguous, unresolved, per_file_tuples


def resolve_calls(
    store: GraphStore,
    target_paths: Sequence[str],
    repo_root: Path | None = None,
) -> tuple[list[ResolvedEdge], int, dict[str, int], int, int]:
    edges, caller_calls, by_tier, ambiguous, unresolved, _per_file = _resolve_calls_with_per_file(
        store, target_paths, repo_root=repo_root
    )
    return edges, caller_calls, by_tier, ambiguous, unresolved


def affected_files(
    changed: set[str],
    removed: set[str],
    store: GraphStore,
    old_function_names: set[str],
    pre_importers: set[str] | None = None,
    added: set[str] | None = None,
    repo_root: Path | None = None,
) -> set[str]:
    files_map = store.files_by_path()
    current_paths = set(files_map.keys())
    affected: set[str] = {p for p in changed if p in current_paths}

    if pre_importers:
        affected.update(p for p in pre_importers if p in current_paths)
    else:
        affected.update(store.files_importing_paths(changed | removed))

    new_fn_names = store.function_names_in_paths(changed)
    all_fn_names = old_function_names | new_fn_names
    affected.update(store.files_calling_names(all_fn_names))

    structural = (added or set()) | removed
    if structural:
        index = _build_repo_index(current_paths, store)
        structural_stems = {PurePosixPath(p).stem for p in structural}
        structural_bases = {p.rsplit("/", 1)[-1] for p in structural}
        other_ids = [f.id for p, f in files_map.items() if p not in affected]
        id_to_file = {f.id: f for f in files_map.values()}
        for imp in store.raw_imports_for_files(other_ids):
            sf = id_to_file[imp.file_id]
            if sf.path in affected:
                continue
            targets = resolve_single_import(sf.path, sf.language, imp, index)
            if any(t in structural for t in targets):
                affected.add(sf.path)
                continue
            tail = imp.raw.strip().replace("\\", "/").replace("::", "/").rsplit("/", 1)[-1]
            tail_stem = PurePosixPath(tail).stem if "." in tail else tail
            if tail in structural_bases or tail_stem in structural_stems:
                affected.add(sf.path)

    return {p for p in affected if p in current_paths}


def _web_index(store, files, index):
    def find_module(path, source):
        language = files[path].language
        targets = resolve_single_import(path, language, RawImportRow(0, 0, source, "absolute", 0), index)
        return targets[0] if len(targets) == 1 else None

    return WebIndex(store.web_modules(), find_module, store.web_functions())


def resolve_scope(
    store: GraphStore,
    target_paths: Sequence[str],
    repo_root: Path | None = None,
    rebuild_web: bool = True,
) -> ResolutionStats:
    sorted_targets = sorted(set(target_paths))
    files_map = store.files_by_path()
    target_ids = [files_map[p].id for p in sorted_targets if p in files_map]
    if not target_ids:
        return ResolutionStats()

    import_edges, imports_raw, _imports_resolved_raw = resolve_imports(
        store, sorted_targets, repo_root=repo_root
    )
    store.replace_resolved_edges(target_ids, import_edges, edge_families=("IMPORTS",))

    index = _build_repo_index(set(files_map), store)
    web = _web_index(store, files_map, index)
    call_edges, calls_raw, by_tier, ambiguous, unresolved, per_file = _resolve_calls_with_per_file(
        store, sorted_targets, repo_root=repo_root, web=web, index=index
    )
    store.replace_resolved_edges(target_ids, call_edges, edge_families=("CALLS",))
    store.update_file_call_stats(per_file)
    if rebuild_web:
        store.replace_web_graph(web)

    resolved_sites = sum(v[0] for v in per_file.values())
    trusted_sites = sum(v[1] for v in per_file.values())
    speculative_sites = sum(v[2] for v in per_file.values())
    external_sites = sum(v[3] for v in per_file.values())
    trusted_edges = sum(1 for e in call_edges if e.confidence >= TRUSTED_EDGE_CONFIDENCE)
    speculative_edges = len(call_edges) - trusted_edges

    return ResolutionStats(
        imports_raw=imports_raw,
        imports_resolved=len(import_edges),
        calls_raw=calls_raw,
        resolved_call_sites=resolved_sites,
        trusted_call_sites=trusted_sites,
        speculative_call_sites=speculative_sites,
        external_call_sites=external_sites,
        calls_resolved_by_tier=by_tier,
        calls_edges_trusted=trusted_edges,
        calls_edges_speculative=speculative_edges,
        ambiguous_calls=ambiguous,
        unresolved_calls=unresolved,
        files_resolved=len(target_ids),
    )
