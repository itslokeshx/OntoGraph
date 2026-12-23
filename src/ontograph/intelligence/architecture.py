"""Repository architecture intelligence derived strictly from indexed snapshot evidence."""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

from ontograph.graph.ontology import NodeKind, RelationFamily
from ontograph.inputs.security import redact_production_text
from ontograph.intelligence.contracts import CodebaseContext, EvidenceConfidence
from ontograph.snapshots import SnapshotHandle

_MANIFEST_NAMES: frozenset[str] = frozenset(
    {
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "setup.py",
        "setup.cfg",
        "tsconfig.json",
        "jsconfig.json",
        "go.mod",
        "cargo.toml",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "composer.json",
        "gemfile",
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
    }
)
_JS_FW_MAP: dict[str, tuple[str, str]] = {
    "react": ("react", "frontend"),
    "next": ("nextjs", "fullstack"),
    "vue": ("vue", "frontend"),
    "svelte": ("svelte", "frontend"),
    "@angular/core": ("angular", "frontend"),
    "express": ("express", "backend"),
    "fastify": ("fastify", "backend"),
    "koa": ("koa", "backend"),
    "@nestjs/core": ("nestjs", "backend"),
    "mongoose": ("mongoose", "database"),
    "prisma": ("prisma", "database"),
    "@prisma/client": ("prisma", "database"),
    "sequelize": ("sequelize", "database"),
    "typeorm": ("typeorm", "database"),
    "mongodb": ("mongodb", "database"),
    "pg": ("postgres", "database"),
    "jest": ("jest", "testing"),
    "vitest": ("vitest", "testing"),
    "playwright": ("playwright", "testing"),
    "mocha": ("mocha", "testing"),
}
_PY_FW_MAP: dict[str, tuple[str, str]] = {
    "fastapi": ("fastapi", "backend"),
    "flask": ("flask", "backend"),
    "django": ("django", "backend"),
    "starlette": ("starlette", "backend"),
    "sqlalchemy": ("sqlalchemy", "database"),
    "sqlmodel": ("sqlmodel", "database"),
    "pydantic": ("pydantic", "backend"),
    "celery": ("celery", "worker"),
    "pytest": ("pytest", "testing"),
    "lightgbm": ("lightgbm", "ml"),
    "torch": ("pytorch", "ml"),
    "numpy": ("numpy", "scientific"),
}
_ENTRY_BASENAMES: frozenset[str] = frozenset(
    {
        "main.py",
        "app.py",
        "server.py",
        "wsgi.py",
        "asgi.py",
        "__main__.py",
        "cli.py",
        "main.js",
        "index.js",
        "server.js",
        "app.js",
        "main.ts",
        "index.ts",
        "server.ts",
        "app.ts",
        "app.tsx",
        "main.tsx",
        "index.tsx",
        "main.go",
    }
)
_TEST_SEGMENTS: frozenset[str] = frozenset({"test", "tests", "__tests__", "spec", "specs", "e2e"})
_CONFIG_SEGMENTS: frozenset[str] = frozenset({"config", "configs", ".github", "deploy", "infra"})
_FRONTEND_SEGS: frozenset[str] = frozenset(
    {"web", "frontend", "client", "ui", "components", "pages", "views", "next", "src/components"}
)
_BACKEND_SEGS: frozenset[str] = frozenset(
    {
        "server",
        "backend",
        "api",
        "python_api",
        "services",
        "controllers",
        "routes",
        "models",
        "db",
        "cmd",
    }
)
_SHARED_SEGS: frozenset[str] = frozenset(
    {"shared", "common", "lib", "packages", "types", "schemas"}
)
_PY_DEP_RE = re.compile(
    r"(?i)\b(fastapi|flask|django|starlette|sqlalchemy|sqlmodel|"
    r"pydantic|celery|pytest|lightgbm|torch|numpy)\b"
)
_GO_MOD_RE = re.compile(
    r"(?i)\b(gin-gonic/gin|gofiber/fiber|labstack/echo|go-chi/chi|gorm\.io/gorm)\b"
)


def _module_of(path: str) -> str:
    idx1 = path.find("/")
    if idx1 < 0:
        return "."
    head = path[:idx1]
    if head in ("src", "packages", "apps", "lib"):
        idx2 = path.find("/", idx1 + 1)
        if idx2 > idx1:
            return path[:idx2]
    return head


def _classify_boundary(path: str, lang: str) -> str:
    low = path.lower()
    idx = low.rfind("/")
    if idx < 0:
        base = low
        parents: tuple[str, ...] = ()
    else:
        base = low[idx + 1 :]
        parents = tuple(low[:idx].split("/"))
    if (
        (parents and any(p in _TEST_SEGMENTS for p in parents))
        or base.startswith("test_")
        or ".test." in base
        or ".spec." in base
    ):
        return "tests"
    if base in _MANIFEST_NAMES or (parents and any(p in _CONFIG_SEGMENTS for p in parents)):
        return "config"
    if lang in ("tsx", "jsx", "css", "scss", "html", "vue", "svelte") or (
        parents and any(p in _FRONTEND_SEGS for p in parents)
    ):
        return "frontend"
    if parents and any(p in _BACKEND_SEGS for p in parents):
        return "backend"
    if parents and any(p in _SHARED_SEGS for p in parents):
        return "shared"
    if lang in ("markdown", "text") or low.startswith("docs/"):
        return "docs"
    return "unclassified"


def _detect_frameworks_from_manifests(
    snapshot: SnapshotHandle,
    manifest_paths: list[str],
) -> tuple[list[dict[str, Any]], bool]:
    found: dict[str, dict[str, Any]] = {}
    redacted_any = False

    def _add(name: str, category: str, evidence_file: str, kind: str) -> None:
        if name in found:
            srcs = found[name]["evidence_files"]
            if evidence_file not in srcs and len(srcs) < 5:
                srcs.append(evidence_file)
            return
        found[name] = {
            "name": name,
            "category": category,
            "evidence_kind": kind,
            "evidence_files": [evidence_file],
        }

    for mpath in manifest_paths[:24]:
        base = PurePosixPath(mpath).name.lower()
        if base not in (
            "package.json",
            "pyproject.toml",
            "requirements.txt",
            "go.mod",
            "pom.xml",
        ):
            continue
        try:
            frow = snapshot.conn.execute(
                "SELECT size FROM files WHERE path = ?", (mpath,)
            ).fetchone()
            if frow is None or int(frow[0]) > 131_072:
                continue
            sl = snapshot.read_source(mpath)
        except Exception:
            continue
        raw_txt = sl.text or ""
        safe_txt, r_cnt, _ = redact_production_text(raw_txt)
        if r_cnt > 0:
            redacted_any = True

        if base == "package.json":
            try:
                doc = json.loads(raw_txt)
            except json.JSONDecodeError:
                continue
            if not isinstance(doc, dict):
                continue
            deps: set[str] = set()
            for sect in ("dependencies", "devDependencies", "peerDependencies"):
                block = doc.get(sect)
                if isinstance(block, dict):
                    deps.update(str(k).lower() for k in block)
            for pkg, (fw_name, cat) in _JS_FW_MAP.items():
                if pkg in deps:
                    _add(fw_name, cat, mpath, EvidenceConfidence.VERIFIED_FACT.value)
        elif base in ("pyproject.toml", "requirements.txt"):
            for m in _PY_DEP_RE.findall(safe_txt):
                key = m.lower()
                if key in _PY_FW_MAP:
                    fw_name, cat = _PY_FW_MAP[key]
                    _add(fw_name, cat, mpath, EvidenceConfidence.VERIFIED_FACT.value)
        elif base == "go.mod":
            for m in _GO_MOD_RE.findall(safe_txt):
                short = m.split("/")[-1].lower()
                _add(short, "backend", mpath, EvidenceConfidence.VERIFIED_FACT.value)
        elif base == "pom.xml" and "spring-boot" in safe_txt.lower():
            _add("spring-boot", "backend", mpath, EvidenceConfidence.VERIFIED_FACT.value)

    return sorted(found.values(), key=lambda x: (x["category"], x["name"])), redacted_any


def build_codebase_context(
    snapshot: SnapshotHandle,
    *,
    workspace_id: str,
    freshness: str,
    dirty_count: int,
    degraded_reasons: tuple[str, ...] = (),
) -> CodebaseContext:
    """Build a bounded, evidence-backed architecture overview from an open snapshot."""
    t0 = time.perf_counter()
    conn = snapshot.conn
    truncated = False

    file_rows = conn.execute(
        "SELECT file_id, path, language, parse_status FROM files ORDER BY path ASC"
    ).fetchall()
    lang_counts: Counter[str] = Counter()
    parse_counts: Counter[str] = Counter()
    mod_files: dict[str, list[str]] = defaultdict(list)
    mod_langs: dict[str, Counter[str]] = defaultdict(Counter)
    boundaries: dict[str, list[str]] = defaultdict(list)
    manifests: list[dict[str, Any]] = []
    manifest_paths: list[str] = []
    entry_points: list[dict[str, Any]] = []
    controllers: list[dict[str, Any]] = []
    services: list[dict[str, Any]] = []
    tests: list[dict[str, Any]] = []

    for r in file_rows:
        fpath = str(r["path"])
        lang = str(r["language"])
        pstat = str(r["parse_status"])
        lang_counts[lang] += 1
        parse_counts[pstat] += 1
        mod = _module_of(fpath)
        mod_files[mod].append(fpath)
        mod_langs[mod][lang] += 1

        bname = _classify_boundary(fpath, lang)
        if len(boundaries[bname]) < 16:
            boundaries[bname].append(fpath)

        low_p = fpath.lower()
        slash_i = low_p.rfind("/")
        base = low_p[slash_i + 1 :] if slash_i >= 0 else low_p
        if base in _MANIFEST_NAMES or base.endswith(".toml") or base.startswith("tsconfig"):
            manifest_paths.append(fpath)
            if len(manifests) < 20:
                manifests.append(
                    {
                        "path": fpath,
                        "kind": base,
                        "evidence_kind": EvidenceConfidence.VERIFIED_FACT.value,
                    }
                )
        if base in _ENTRY_BASENAMES and len(entry_points) < 16:
            entry_points.append(
                {
                    "path": fpath,
                    "language": lang,
                    "evidence_kind": EvidenceConfidence.INFERRED_HEURISTIC.value,
                    "reason": "entry_point_filename_convention",
                }
            )
        if bname == "tests" and len(tests) < 20:
            tests.append(
                {
                    "path": fpath,
                    "language": lang,
                    "evidence_kind": EvidenceConfidence.INFERRED_HEURISTIC.value,
                }
            )
        if ("controller" in low_p or "handler" in low_p or "router" in low_p) and (
            len(controllers) < 16
        ):
            controllers.append(
                {
                    "path": fpath,
                    "language": lang,
                    "evidence_kind": EvidenceConfidence.INFERRED_HEURISTIC.value,
                }
            )
        if ("service" in low_p or "usecase" in low_p or "manager" in low_p) and (
            len(services) < 16
        ):
            services.append(
                {
                    "path": fpath,
                    "language": lang,
                    "evidence_kind": EvidenceConfidence.INFERRED_HEURISTIC.value,
                }
            )

    if len(file_rows) > 16:
        truncated = True

    frameworks, redacted_any = _detect_frameworks_from_manifests(snapshot, manifest_paths)

    # Top logical modules (bounded to 16; never dumps full file tree).
    modules: list[dict[str, Any]] = []
    for mod, mfiles in sorted(mod_files.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:16]:
        top_lang = mod_langs[mod].most_common(1)[0][0] if mod_langs[mod] else "unknown"
        modules.append(
            {
                "module": mod,
                "file_count": len(mfiles),
                "dominant_language": top_lang,
                "languages": dict(sorted(mod_langs[mod].items())),
                "sample_paths": mfiles[:4],
                "evidence_kind": EvidenceConfidence.VERIFIED_FACT.value,
            }
        )

    # Verified routes & data models from canonical nodes table.
    route_rows = conn.execute(
        "SELECT qualname, file_path, line_start, signature FROM nodes "
        "WHERE kind = ? ORDER BY file_path ASC, line_start ASC LIMIT 24",
        (int(NodeKind.ROUTE),),
    ).fetchall()
    routes = tuple(
        {
            "route": str(rr["qualname"]),
            "file_path": str(rr["file_path"]) if rr["file_path"] else None,
            "line": int(rr["line_start"]),
            "evidence_kind": EvidenceConfidence.VERIFIED_FACT.value,
        }
        for rr in route_rows
    )

    data_rows = conn.execute(
        "SELECT qualname, subtype, file_path, line_start FROM nodes "
        "WHERE kind = ? ORDER BY file_path ASC, line_start ASC LIMIT 24",
        (int(NodeKind.DATA_ENTITY),),
    ).fetchall()
    data_models: list[dict[str, Any]] = [
        {
            "name": str(dr["qualname"]),
            "subtype": str(dr["subtype"]),
            "file_path": str(dr["file_path"]) if dr["file_path"] else None,
            "line": int(dr["line_start"]),
            "evidence_kind": EvidenceConfidence.VERIFIED_FACT.value,
        }
        for dr in data_rows
    ]
    if len(data_models) < 24:
        # Also include heuristic model/schema class symbols explicitly tagged heuristic.
        seen_dm = {(d["name"], d["file_path"]) for d in data_models}
        h_rows = conn.execute(
            "SELECT qualname, subtype, file_path, line_start FROM nodes "
            "WHERE kind = ? AND LOWER(subtype) IN ('class', 'interface', 'type') "
            "AND (LOWER(file_path) LIKE '%model%' OR LOWER(file_path) LIKE '%schema%' "
            "OR LOWER(file_path) LIKE '%entit%') "
            "ORDER BY file_path ASC, line_start ASC LIMIT 16",
            (int(NodeKind.SYMBOL),),
        ).fetchall()
        for hr in h_rows:
            key = (str(hr["qualname"]), str(hr["file_path"]) if hr["file_path"] else None)
            if key in seen_dm or len(data_models) >= 24:
                continue
            seen_dm.add(key)
            data_models.append(
                {
                    "name": key[0],
                    "subtype": str(hr["subtype"]),
                    "file_path": key[1],
                    "line": int(hr["line_start"]),
                    "evidence_kind": EvidenceConfidence.INFERRED_HEURISTIC.value,
                }
            )

    # Aggregated cross-module relationships (no raw graph dump).
    rel_edge_rows = conn.execute(
        "SELECT e.family, s.file_path AS src_fp, d.file_path AS dst_fp "
        "FROM edges e "
        "JOIN nodes s ON s.node_id = e.src_id "
        "JOIN nodes d ON d.node_id = e.dst_id "
        "WHERE e.trusted = 1 AND e.family != ?",
        (int(RelationFamily.CONTAINS),),
    ).fetchall()
    mod_rel_counts: Counter[tuple[str, str, str]] = Counter()
    integration_counts: Counter[str] = Counter()
    integration_examples: dict[str, list[dict[str, str]]] = defaultdict(list)

    for er in rel_edge_rows:
        fam_name = RelationFamily(int(er["family"])).name
        sfp = str(er["src_fp"] or "")
        dfp = str(er["dst_fp"] or "")
        if not sfp or not dfp:
            continue
        sm = _module_of(sfp)
        dm = _module_of(dfp)
        if sm != dm:
            mod_rel_counts[(sm, fam_name, dm)] += 1
        if fam_name in ("UI_LINK", "HTTP_LINK", "ACCESSES_DATA", "TESTS"):
            integration_counts[fam_name] += 1
            if len(integration_examples[fam_name]) < 4:
                integration_examples[fam_name].append({"src": sfp, "dst": dfp})

    key_rels = tuple(
        {
            "src_module": sm,
            "relation": fam,
            "dst_module": dm,
            "edge_count": cnt,
            "evidence_kind": EvidenceConfidence.VERIFIED_FACT.value,
        }
        for (sm, fam, dm), cnt in mod_rel_counts.most_common(20)
    )
    integration_points = tuple(
        {
            "relation": fam,
            "edge_count": cnt,
            "examples": integration_examples[fam],
            "evidence_kind": EvidenceConfidence.VERIFIED_FACT.value,
        }
        for fam, cnt in integration_counts.most_common(12)
    )

    # Coverage limitations & explicit unknowns (SQLite GROUP BY avoids loading all refs rows).
    ref_counts = Counter(
        {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT resolution_status, COUNT(*) FROM refs GROUP BY resolution_status"
            ).fetchall()
        }
    )
    limitations: list[str] = list(degraded_reasons)
    unknowns: list[str] = []
    partial_n = parse_counts.get("PARTIAL", 0)
    failed_n = parse_counts.get("FAILED", 0)
    lex_only_n = parse_counts.get("LEXICAL_ONLY", 0)
    if partial_n or failed_n:
        limitations.append(f"parse_incomplete:partial={partial_n},failed={failed_n}")
    if lex_only_n:
        limitations.append(f"lexical_only_files:{lex_only_n}")
    if freshness != "verified":
        limitations.append(f"index_freshness:{freshness}(dirty={dirty_count})")
    if not snapshot.structural_ready or snapshot.graph is None:
        limitations.append("structural_graph_unavailable")
    unres_n = ref_counts.get("UNRESOLVED", 0) + ref_counts.get("AMBIGUOUS", 0)
    spec_n = ref_counts.get("SPECULATIVE", 0)
    if unres_n:
        unknowns.append(f"unresolved_or_ambiguous_refs:{unres_n}")
    if spec_n:
        unknowns.append(f"speculative_refs:{spec_n}")
    if not frameworks:
        unknowns.append("no_frameworks_verified_from_manifests")
    if not routes:
        unknowns.append("no_route_nodes_extracted")
    if not data_models:
        unknowns.append("no_data_models_detected")
    if not tests:
        unknowns.append("no_test_files_detected_by_path_convention")
    if boundaries.get("unclassified"):
        unknowns.append(
            f"unclassified_boundary_files:{len(boundaries['unclassified'])}"
        )

    bounded_boundaries = {
        k: tuple(v[:12])
        for k, v in sorted(boundaries.items())
        if v
    }

    return CodebaseContext(
        workspace_id=workspace_id,
        workspace_root=str(Path(snapshot.workspace_root)),
        snapshot_id=snapshot.snapshot_id,
        generation=snapshot.generation,
        freshness=freshness,
        dirty_count=dirty_count,
        lexical_ready=snapshot.lexical_ready,
        structural_ready=snapshot.structural_ready and snapshot.graph is not None,
        languages=dict(sorted(lang_counts.items())),
        detected_frameworks=tuple(frameworks),
        modules=tuple(modules),
        entry_points=tuple(entry_points),
        boundaries=bounded_boundaries,
        routes=routes,
        controllers=tuple(controllers),
        services=tuple(services),
        data_models=tuple(data_models),
        manifests=tuple(manifests),
        tests=tuple(tests),
        key_relationships=key_rels,
        integration_points=integration_points,
        coverage_limitations=tuple(dict.fromkeys(limitations)),
        unknowns=tuple(unknowns),
        redacted=redacted_any,
        truncated=truncated,
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )


__all__ = ["build_codebase_context"]
