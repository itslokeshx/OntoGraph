"""Deterministic package/file/symbol table construction and export indexing."""

from __future__ import annotations

import json
import posixpath
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ontograph.extractors.base import ExtractedSymbol, ExtractionResult
from ontograph.extractors.web import clean_jsonc
from ontograph.graph.models import GraphEdge, GraphNode
from ontograph.graph.ontology import NodeKind, RelationFamily, ResolutionTier
from ontograph.index.hashing import stable_id


def package_node_key(pkg_root: str) -> str:
    return f"pkg:{pkg_root or '.'}"


def file_node_key(rel_path: str) -> str:
    return f"file:{rel_path}"


def symbol_node_key(file_path: str, qualname: str, subtype: str) -> str:
    return f"sym:{file_path}:{qualname}:{subtype}"


def route_node_key(service_ns: str, method: str, normalized_path: str) -> str:
    return f"route:{service_ns}:{method.upper()}:{normalized_path}"


def data_node_key(domain: str, entity_key: str) -> str:
    return f"data:{domain}:{entity_key}"


def unresolved_node_key(file_path: str, ref_kind: str, raw_name: str, byte_start: int) -> str:
    return f"unres:{stable_id('unres', file_path, ref_kind, raw_name, str(byte_start))}"


@dataclass
class SymbolTable:
    """In-memory deterministic symbol index built from extracted files."""

    nodes: dict[str, GraphNode] = field(default_factory=dict)
    extractions: dict[str, ExtractionResult] = field(default_factory=dict)
    file_to_package: dict[str, str] = field(default_factory=dict)
    package_names: dict[str, str] = field(default_factory=dict)  # pkg_name -> pkg_root
    by_file_qualname: dict[tuple[str, str], GraphNode] = field(default_factory=dict)
    by_file_short: dict[tuple[str, str], list[GraphNode]] = field(default_factory=dict)
    by_short_name: dict[str, list[GraphNode]] = field(default_factory=dict)
    extracted_sym_map: dict[str, ExtractedSymbol] = field(default_factory=dict)
    class_methods: dict[str, dict[str, GraphNode]] = field(default_factory=dict)
    exports_by_file: dict[str, dict[str, tuple[str, str | None, bool]]] = field(
        default_factory=dict
    )  # file -> export_name -> (local_or_orig, reexport_source_spec, is_star)
    star_reexports: dict[str, list[str]] = field(default_factory=dict)
    contains_edges: list[GraphEdge] = field(default_factory=list)


def _discover_packages(
    contents: Mapping[str, tuple[bytes, object]],
) -> tuple[dict[str, tuple[str, str, str]], dict[str, str]]:
    """Discover package roots from package.json, pyproject.toml, and tsconfig.json."""
    pkg_roots: dict[str, tuple[str, str, str]] = {}  # dir -> (pkg_name, ecosystem, cfg_path)
    pkg_by_name: dict[str, str] = {}

    for rel_path in sorted(contents):
        fname = posixpath.basename(rel_path)
        pdir = posixpath.dirname(rel_path)
        raw_bytes = contents[rel_path][0]
        if fname == "package.json":
            try:
                obj = json.loads(raw_bytes.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                obj = None
            name = (
                str(obj.get("name"))
                if isinstance(obj, dict) and obj.get("name")
                else (pdir or "root")
            )
            pkg_roots[pdir] = (name, "npm", rel_path)
            if isinstance(obj, dict) and isinstance(obj.get("name"), str):
                pkg_by_name[obj["name"]] = pdir
        elif fname == "pyproject.toml" and pdir not in pkg_roots:
            pkg_roots[pdir] = (pdir or "root", "python", rel_path)
        elif fname in ("tsconfig.json", "jsconfig.json") and pdir not in pkg_roots:
            pkg_roots[pdir] = (pdir or "root", "typescript", rel_path)
        elif fname == "go.mod" and pdir not in pkg_roots:
            pkg_roots[pdir] = (pdir or "root", "go", rel_path)
        elif fname == "Cargo.toml" and pdir not in pkg_roots:
            pkg_roots[pdir] = (pdir or "root", "rust", rel_path)

    if "" not in pkg_roots:
        pkg_roots[""] = ("root", "workspace", "")
    return pkg_roots, pkg_by_name


def _deepest_package_for(rel_path: str, pkg_roots: dict[str, tuple[str, str, str]]) -> str:
    cur = posixpath.dirname(rel_path)
    while True:
        if cur in pkg_roots:
            return cur
        if not cur:
            return ""
        cur = posixpath.dirname(cur)


def build_symbol_table(
    extractions: dict[str, ExtractionResult],
    contents: Mapping[str, tuple[bytes, object]],
    file_hashes: dict[str, str],
    generation: int,
) -> SymbolTable:
    """Construct canonical PACKAGE, FILE, and SYMBOL nodes plus CONTAINS edges."""
    table = SymbolTable(extractions=extractions)
    pkg_roots, pkg_by_name = _discover_packages(contents)
    table.package_names = pkg_by_name

    for root_dir, (pkg_name, ecosystem, cfg_path) in sorted(pkg_roots.items()):
        pkey = package_node_key(root_dir)
        table.nodes[pkey] = GraphNode(
            symbol_key=pkey,
            kind=NodeKind.PACKAGE,
            subtype=ecosystem,
            qualname=pkg_name,
            short_name=pkg_name,
            file_path=cfg_path or None,
            metadata={"package_root": root_dir or ".", "config_path": cfg_path},
        )

    for rel_path in sorted(file_hashes):
        fhash = file_hashes[rel_path]
        ext_res = extractions.get(rel_path)
        lang = ext_res.language if ext_res else (Path(rel_path).suffix.lstrip(".") or "text")
        fkey = file_node_key(rel_path)
        pkg_dir = _deepest_package_for(rel_path, pkg_roots)
        table.file_to_package[rel_path] = pkg_dir
        pkey = package_node_key(pkg_dir)

        table.nodes[fkey] = GraphNode(
            symbol_key=fkey,
            kind=NodeKind.FILE,
            subtype=lang,
            qualname=rel_path,
            short_name=posixpath.basename(rel_path),
            file_path=rel_path,
            metadata={"sha256": fhash, "package_root": pkg_dir or "."},
        )
        table.contains_edges.append(
            GraphEdge(
                edge_key=f"contains:{pkey}->{fkey}",
                src_key=pkey,
                dst_key=fkey,
                family=RelationFamily.CONTAINS,
                subtype="package_file",
                confidence=1.0,
                provenance="inventory_package_membership",
                resolution_tier=ResolutionTier.EXACT_BINDING,
                trusted=True,
                source_file=rel_path,
                source_sha256=fhash,
                generation=generation,
            )
        )

        if ext_res is None:
            continue

        for sym in ext_res.symbols:
            skey = symbol_node_key(rel_path, sym.qualname, sym.subtype)
            gnode = GraphNode(
                symbol_key=skey,
                kind=NodeKind.SYMBOL,
                subtype=sym.subtype,
                qualname=sym.qualname,
                short_name=sym.short_name,
                file_path=rel_path,
                signature=sym.signature,
                byte_start=sym.byte_start,
                byte_end=sym.byte_end,
                line_start=sym.line_start,
                line_end=sym.line_end,
                metadata={
                    "is_exported": sym.is_exported,
                    "is_static": sym.is_static,
                    "is_async": sym.is_async,
                    "is_test": sym.is_test,
                    "superclasses": list(sym.superclasses),
                    "reliability": sym.reliability,
                },
            )
            table.nodes[skey] = gnode
            table.extracted_sym_map[skey] = sym
            table.by_file_qualname[(rel_path, sym.qualname)] = gnode
            table.by_file_short.setdefault((rel_path, sym.short_name), []).append(gnode)
            table.by_short_name.setdefault(sym.short_name, []).append(gnode)

        # Link CONTAINS: FILE -> SYMBOL or parent SYMBOL -> child SYMBOL
        for sym in ext_res.symbols:
            skey = symbol_node_key(rel_path, sym.qualname, sym.subtype)
            parent_key = fkey
            if sym.parent_qualname and sym.parent_qualname != "<module>":
                parent_node = table.by_file_qualname.get((rel_path, sym.parent_qualname))
                if parent_node is not None:
                    parent_key = parent_node.symbol_key
                    if parent_node.kind == NodeKind.SYMBOL and parent_node.subtype in (
                        "class",
                        "interface",
                        "struct",
                    ):
                        table.class_methods.setdefault(parent_node.symbol_key, {})[
                            sym.short_name
                        ] = table.nodes[skey]
            table.contains_edges.append(
                GraphEdge(
                    edge_key=f"contains:{parent_key}->{skey}",
                    src_key=parent_key,
                    dst_key=skey,
                    family=RelationFamily.CONTAINS,
                    subtype="declares",
                    confidence=1.0,
                    provenance="tree_sitter_declaration",
                    resolution_tier=ResolutionTier.EXACT_BINDING,
                    trusted=True,
                    source_file=rel_path,
                    byte_start=sym.byte_start,
                    byte_end=sym.byte_end,
                    line_start=sym.line_start,
                    line_end=sym.line_end,
                    source_sha256=fhash,
                    generation=generation,
                )
            )

        # Register exports
        exp_map = table.exports_by_file.setdefault(rel_path, {})
        for exp in ext_res.exports:
            if exp.is_star and exp.source_specifier:
                table.star_reexports.setdefault(rel_path, []).append(exp.source_specifier)
            else:
                exp_map[exp.exported_name] = (exp.local_name, exp.source_specifier, False)

        # Python module exports public top-level defs and imported re-exports
        if ext_res.language == "python":
            for sym in ext_res.symbols:
                if (
                    sym.parent_qualname in (None, "<module>")
                    and not sym.short_name.startswith("_")
                ):
                    exp_map.setdefault(sym.short_name, (sym.qualname, None, False))
            for imp in ext_res.imports:
                for orig, alias in imp.imported_names:
                    if orig != "__side_effect__" and not alias.startswith("_"):
                        exp_map.setdefault(alias, (orig, imp.module_specifier, orig == "*"))

    return table


def load_tsconfig_map(
    contents: Mapping[str, tuple[bytes, object]],
) -> dict[str, tuple[str, dict[str, list[str]]]]:
    """Parse tsconfig.json / jsconfig.json files into (baseUrl_rel, paths_map) per dir."""
    configs: dict[str, tuple[str, dict[str, list[str]]]] = {}
    for rel_path in sorted(contents):
        fname = posixpath.basename(rel_path)
        if fname not in ("tsconfig.json", "jsconfig.json"):
            continue
        raw = contents[rel_path][0].decode("utf-8", "replace")
        try:
            obj = json.loads(clean_jsonc(raw))
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        co = obj.get("compilerOptions")
        if not isinstance(co, dict):
            continue
        cfg_dir = posixpath.dirname(rel_path)
        base_url_raw = str(co.get("baseUrl", ".")).strip()
        joined_base = posixpath.join(cfg_dir, base_url_raw) if cfg_dir else base_url_raw
        base_dir = posixpath.normpath(joined_base)
        if base_dir == ".":
            base_dir = ""
        raw_paths = co.get("paths")
        paths_map: dict[str, list[str]] = {}
        if isinstance(raw_paths, dict):
            for pat, targets in raw_paths.items():
                if isinstance(targets, list):
                    paths_map[str(pat)] = [str(t) for t in targets]
        configs[cfg_dir] = (base_dir, paths_map)
    return configs
