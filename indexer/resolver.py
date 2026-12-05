from __future__ import annotations

from collections import defaultdict
import json
import logging
from pathlib import Path, PurePosixPath
import posixpath
from typing import Mapping, Sequence

from indexer.graph_store import GraphStore
from indexer.models import FileRow, RawImportRow, ResolutionStats, ResolvedEdge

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
        ts_base_url: str | None = None,
        ts_paths: Mapping[str, list[str]] | None = None,
    ) -> None:
        self.all_paths = all_paths
        self.sorted_paths = sorted(all_paths)
        self.ts_base_url = ts_base_url
        self.ts_paths = dict(ts_paths) if ts_paths else {}
        self.by_basename: dict[str, list[str]] = defaultdict(list)
        self.go_dirs: dict[str, list[str]] = defaultdict(list)
        self.java_dirs: dict[str, list[str]] = defaultdict(list)
        self.java_paths: list[str] = []
        self.header_paths: list[str] = []

        for path in self.sorted_paths:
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


def load_ts_config(repo_root: Path | None) -> tuple[str | None, dict[str, list[str]]]:
    if repo_root is None:
        return None, {}
    for name in ("tsconfig.json", "jsconfig.json"):
        cfg_path = repo_root / name
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("could not parse %s: %s", cfg_path, exc)
            continue
        if not isinstance(data, dict):
            continue
        opts = data.get("compilerOptions")
        if not isinstance(opts, dict):
            continue
        base_url = opts.get("baseUrl")
        base_str = str(base_url).strip("./") if isinstance(base_url, str) else None
        raw_paths = opts.get("paths")
        parsed_paths: dict[str, list[str]] = {}
        if isinstance(raw_paths, dict):
            for key, val in raw_paths.items():
                if isinstance(key, str) and isinstance(val, list):
                    targets = [str(v) for v in val if isinstance(v, str)]
                    if targets:
                        parsed_paths[key] = targets
        return base_str, parsed_paths
    return None, {}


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
    if any(p.startswith("src/") for p in index.all_paths):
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
        cand = f"{clean}/index{ext}"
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

    base_prefix = index.ts_base_url or ""
    for pattern, targets in sorted(index.ts_paths.items()):
        if "*" in pattern:
            pre, post = pattern.split("*", 1)
            if raw.startswith(pre) and raw.endswith(post):
                mid = raw[len(pre) : len(raw) - len(post) if post else len(raw)]
                for tgt in targets:
                    mapped = tgt.replace("*", mid)
                    full = f"{base_prefix}/{mapped}" if base_prefix else mapped
                    hit = _probe_js_path(full, index.all_paths)
                    if hit:
                        return [hit]
        elif raw == pattern:
            for tgt in targets:
                full = f"{base_prefix}/{tgt}" if base_prefix else tgt
                hit = _probe_js_path(full, index.all_paths)
                if hit:
                    return [hit]

    if index.ts_base_url is not None:
        full = f"{base_prefix}/{raw}" if base_prefix else raw
        hit = _probe_js_path(full, index.all_paths)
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
    parts = raw.split("/")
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
    if head == "crate":
        crate_root = "src" if any(p.startswith("src/") for p in index.all_paths) else ""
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


def resolve_imports(
    store: GraphStore,
    target_paths: Sequence[str],
    repo_root: Path | None = None,
) -> tuple[list[ResolvedEdge], int, int]:
    files_map = store.files_by_path()
    file_node_map = store.file_node_ids_by_path()
    ts_base, ts_paths = load_ts_config(repo_root)
    index = RepoPathIndex(set(files_map.keys()), ts_base, ts_paths)

    id_to_file: dict[int, FileRow] = {f.id: f for f in files_map.values()}
    target_ids = sorted({files_map[p].id for p in target_paths if p in files_map})
    raw_imports = store.raw_imports_for_files(target_ids)

    seen_pairs: set[tuple[int, int]] = set()
    edges: list[ResolvedEdge] = []
    resolved_raw_count = 0

    for imp in raw_imports:
        src_file = id_to_file.get(imp.file_id)
        if src_file is None:
            continue
        src_nid = file_node_map.get(src_file.path)
        if src_nid is None:
            continue
        targets = resolve_single_import(src_file.path, src_file.language, imp, index)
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


def _resolve_typed_class_method(
    class_name: str,
    callee_name: str,
    caller_node_id: int,
    file_id: int,
    pkg_fids: list[int],
    imp_fids: list[int],
    by_file_class_name: dict[tuple[int, str, str], list[int]],
    by_class_and_name: dict[tuple[str, str], list[tuple[int, int]]],
    same_file_tier: tuple[str, float],
    same_pkg_tier: tuple[str, float],
    imported_tier: tuple[str, float],
    repo_tier: tuple[str, float],
) -> tuple[tuple[int, str, float] | None, bool]:
    local = [
        nid
        for nid in by_file_class_name.get((file_id, class_name, callee_name), [])
        if nid != caller_node_id
    ]
    if len(local) == 1:
        return (local[0], same_file_tier[0], same_file_tier[1]), False
    if len(local) > 1:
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
            return None, True

    repo_cands = [
        nid
        for nid, _fid in by_class_and_name.get((class_name, callee_name), [])
        if nid != caller_node_id
    ]
    if len(repo_cands) == 1:
        return (repo_cands[0], repo_tier[0], repo_tier[1]), False
    if len(repo_cands) > 1:
        return None, True

    return None, False


def _resolve_calls_with_per_file(
    store: GraphStore,
    target_paths: Sequence[str],
) -> tuple[list[ResolvedEdge], int, dict[str, int], int, int, dict[int, tuple[int, int]]]:
    files_map = store.files_by_path()
    target_ids = sorted({files_map[p].id for p in target_paths if p in files_map})
    if not target_ids:
        return [], 0, {}, 0, 0, {}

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
    for imp in store.raw_imports_for_files(target_ids):
        sf = id_to_file.get(imp.file_id)
        if sf is None:
            continue
        q = _raw_import_qualifier(imp, sf.language)
        if q and q not in imp_by_qual.get(imp.file_id, {}):
            unresolved_imp_quals[imp.file_id].add(q)

    all_fns = store.all_functions_index()
    fn_qname: dict[int, str] = {}
    by_file_name: dict[tuple[int, str], list[tuple[int, str]]] = defaultdict(list)
    by_file_class_name: dict[tuple[int, str, str], list[int]] = defaultdict(list)
    by_class_and_name: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    by_global_name: dict[str, list[int]] = defaultdict(list)

    for nid, fid, name, qname in all_fns:
        fn_qname[nid] = qname
        by_file_name[(fid, name)].append((nid, qname))
        by_global_name[name].append(nid)
        cls_name, _cls_prefix = _enclosing_class_prefix(qname)
        if cls_name:
            by_file_class_name[(fid, cls_name, name)].append(nid)
            by_class_and_name[(cls_name, name)].append((nid, fid))

    raw_calls = store.raw_calls_for_files(target_ids)
    best_edges: dict[tuple[int, int], ResolvedEdge] = {}
    per_file_counts: dict[int, list[int]] = {fid: [0, 0] for fid in target_ids}
    caller_calls = 0

    for call in raw_calls:
        if call.caller_node_id is None:
            continue
        caller_calls += 1
        cname = call.callee_name
        resolved: tuple[int, str, float] | None = None
        was_ambiguous = False

        pkey = file_pkg_key.get(call.file_id)
        pkg_fids = same_pkg_files.get(pkey, []) if pkey is not None else []
        imp_fids = imported_map.get(call.file_id, [])

        if call.is_member:
            qual = (call.qualifier or "").strip()
            if call.receiver_is_self:
                is_super = qual == "super" or (qual.startswith("super(") and qual.endswith(")"))
                caller_q = fn_qname.get(call.caller_node_id, "")
                cls_name, cls_prefix = _enclosing_class_prefix(caller_q)
                local = by_file_name.get((call.file_id, cname), [])
                if is_super:
                    other_cls = [
                        nid
                        for nid, qn in local
                        if nid != call.caller_node_id and (not cls_prefix or not qn.startswith(cls_prefix))
                    ]
                    local_ids = other_cls
                elif cls_prefix:
                    local_ids = [nid for nid, qn in local if qn.startswith(cls_prefix)]
                else:
                    local_ids = [nid for nid, _qn in local]
                if len(local_ids) == 1:
                    resolved = (local_ids[0], "same_file", 1.0)
                elif len(local_ids) > 1:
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
                    by_class_and_name=by_class_and_name,
                    same_file_tier=("typed_member", 0.9),
                    same_pkg_tier=("typed_member", 0.9),
                    imported_tier=("typed_member", 0.9),
                    repo_tier=("typed_member", 0.9),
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
                        by_class_and_name=by_class_and_name,
                        same_file_tier=("same_file", 1.0),
                        same_pkg_tier=("same_package", 0.9),
                        imported_tier=("imported", 0.8),
                        repo_tier=("typed_member", 0.9),
                    )
                    if resolved is None and not was_ambiguous and matched_imp_fids:
                        mod_cands = [
                            nid
                            for fid in matched_imp_fids
                            for nid, _qn in by_file_name.get((fid, cname), [])
                            if nid != call.caller_node_id
                        ]
                        if len(mod_cands) == 1:
                            resolved = (mod_cands[0], "imported", 0.8)
                        elif len(mod_cands) > 1:
                            was_ambiguous = True
                elif matched_imp_fids:
                    mod_cands = [
                        nid
                        for fid in matched_imp_fids
                        for nid, _qn in by_file_name.get((fid, cname), [])
                        if nid != call.caller_node_id
                    ]
                    if len(mod_cands) == 1:
                        resolved = (mod_cands[0], "imported", 0.8)
                    elif len(mod_cands) > 1:
                        was_ambiguous = True
                elif qual in unresolved_imp_quals.get(call.file_id, ()):
                    pass
                else:
                    all_cands = by_global_name.get(cname, [])
                    if len(all_cands) > 1:
                        was_ambiguous = True
                    elif len(all_cands) == 1:
                        if all_cands[0] != call.caller_node_id:
                            resolved = (all_cands[0], "member_guess", 0.2)

        else:
            local = by_file_name.get((call.file_id, cname), [])
            if local:
                if len(local) > 1:
                    caller_q = fn_qname.get(call.caller_node_id, "")
                    _cls_name, cls_prefix = _enclosing_class_prefix(caller_q)
                    if cls_prefix:
                        same_cls = [item for item in local if item[1].startswith(cls_prefix)]
                        if same_cls:
                            local = same_cls
                if len(local) == 1:
                    resolved = (local[0][0], "same_file", 1.0)
                else:
                    was_ambiguous = True

            if resolved is None and not was_ambiguous and pkg_fids:
                pkg_cands: list[int] = []
                for fid in pkg_fids:
                    if fid == call.file_id:
                        continue
                    for nid, _qn in by_file_name.get((fid, cname), []):
                        pkg_cands.append(nid)
                if len(pkg_cands) == 1:
                    resolved = (pkg_cands[0], "same_package", 0.9)
                elif len(pkg_cands) > 1:
                    was_ambiguous = True

            if resolved is None and not was_ambiguous:
                imp_cands: list[int] = []
                for imp_fid in imp_fids:
                    for nid, _qn in by_file_name.get((imp_fid, cname), []):
                        imp_cands.append(nid)
                if len(imp_cands) == 1:
                    resolved = (imp_cands[0], "imported", 0.8)
                elif len(imp_cands) > 1:
                    was_ambiguous = True

            if resolved is None and not was_ambiguous:
                if len(cname) >= 4 and cname not in GLOBAL_CALL_BLOCKLIST:
                    glob = by_global_name.get(cname, [])
                    if len(glob) == 1:
                        resolved = (glob[0], "unique_global", 0.4)
                    elif len(glob) > 1:
                        was_ambiguous = True

        if resolved is not None:
            dst_nid, tier, conf = resolved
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
        elif was_ambiguous:
            per_file_counts[call.file_id][0] += 1
        else:
            per_file_counts[call.file_id][1] += 1

    edges = sorted(best_edges.values(), key=lambda e: (e.src, e.dst))
    by_tier: dict[str, int] = defaultdict(int)
    for e in edges:
        by_tier[e.tier or "unknown"] += 1
    ambiguous = sum(v[0] for v in per_file_counts.values())
    unresolved = sum(v[1] for v in per_file_counts.values())
    per_file_tuples = {fid: (v[0], v[1]) for fid, v in per_file_counts.items()}
    return edges, caller_calls, dict(sorted(by_tier.items())), ambiguous, unresolved, per_file_tuples


def resolve_calls(
    store: GraphStore,
    target_paths: Sequence[str],
) -> tuple[list[ResolvedEdge], int, dict[str, int], int, int]:
    edges, caller_calls, by_tier, ambiguous, unresolved, _per_file = _resolve_calls_with_per_file(
        store, target_paths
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
        ts_base, ts_paths = load_ts_config(repo_root)
        index = RepoPathIndex(current_paths, ts_base, ts_paths)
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


def resolve_scope(
    store: GraphStore,
    target_paths: Sequence[str],
    repo_root: Path | None = None,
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

    call_edges, calls_raw, by_tier, ambiguous, unresolved, per_file = _resolve_calls_with_per_file(
        store, sorted_targets
    )
    store.replace_resolved_edges(target_ids, call_edges, edge_families=("CALLS",))
    store.update_file_call_stats(per_file)

    return ResolutionStats(
        imports_raw=imports_raw,
        imports_resolved=len(import_edges),
        calls_raw=calls_raw,
        calls_resolved_by_tier=by_tier,
        ambiguous_calls=ambiguous,
        unresolved_calls=unresolved,
        files_resolved=len(target_ids),
    )
