"""OntoGraph Phase 1 CLI (`ontograph <command>`)."""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ontograph.config import SCHEMA_VERSION, IndexPolicy, default_cache_root
from ontograph.errors import OntoGraphError
from ontograph.graph.ontology import ONTOLOGY_SCHEMA_HASH, RelationFamily


def _api() -> Any:
    from ontograph import api

    return api


def _emit(data: Any, *, as_json: bool, human_text: str) -> None:
    if as_json:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(human_text)


def _cmd_doctor(args: argparse.Namespace) -> int:
    import numpy
    import scipy

    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE VIRTUAL TABLE _fts_probe USING fts5(x)")
        fts5_ok = True
    except sqlite3.DatabaseError:
        fts5_ok = False
    finally:
        con.close()

    from ontograph.index.languages import DEFAULT_REGISTRY

    caps = DEFAULT_REGISTRY.doctor_capabilities()
    p0_ok = all(c.get("smoke_ok") for c in caps if c["support_level"] == "A")
    payload = {
        "ok": fts5_ok and p0_ok,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "sqlite_version": sqlite3.sqlite_version,
        "fts5": fts5_ok,
        "numpy": numpy.__version__,
        "scipy": scipy.__version__,
        "schema_version": SCHEMA_VERSION,
        "ontology_hash": ONTOLOGY_SCHEMA_HASH,
        "default_cache_root": str(default_cache_root()),
        "languages": caps,
    }
    level_a = [
        f"{c['language_id']}(abi={c.get('abi_version')}, ok={c.get('smoke_ok')})"
        for c in caps
        if c["support_level"] == "A"
    ]
    tags_on = [
        f"{c['language_id']}(abi={c.get('abi_version')})"
        for c in caps
        if c.get("effective_support_level") == "T"
    ]
    human_lines = [
        f"OntoGraph Doctor: {'OK' if payload['ok'] else 'FAILED'}",
        f"Python {payload['python']} | SQLite {payload['sqlite_version']} (FTS5={fts5_ok})",
        f"NumPy {payload['numpy']} | SciPy {payload['scipy']} | Schema v{SCHEMA_VERSION}",
        f"Cache root: {payload['default_cache_root']}",
        "Level A grammars: " + ", ".join(level_a),
    ]
    if tags_on:
        human_lines.append("Universal tags grammars (T): " + ", ".join(tags_on))
    else:
        human_lines.append(
            "Universal tags grammars (T): not installed (optional: pip install '.[grammars]')"
        )
    human = "\n".join(human_lines)
    if getattr(args, "mcp", False):
        import importlib.metadata as _md
        import importlib.util as _iu

        from ontograph.mcp.client_configs import ALL_CLIENTS

        mcp_ver: str | None = None
        proto_ver: str | None = None
        try:
            mcp_ver = _md.version("mcp")
            import mcp.types as _mt

            proto_ver = getattr(_mt, "LATEST_PROTOCOL_VERSION", None)
        except Exception:
            mcp_ver = None
        ws_info: dict[str, Any] | None = None
        if getattr(args, "workspace", None):
            cdir = Path(args.cache_dir) if args.cache_dir else None
            ws_info = _api().get_index_status(args.workspace, cache_dir=cdir, check_live=False)

        # Safely verify production model bundle integrity without importing torch/lightgbm.
        from ontograph.inference.artifacts import (
            verify_compact_gnn_bundle,
            verify_lightgbm_bundle,
        )
        from ontograph.inference.config import (
            DEFAULT_COMPACT_GNN_BUNDLE_REL,
            DEFAULT_LIGHTGBM_BUNDLE_REL,
            InferenceConfig,
            resolve_compact_gnn_bundle_dir,
            resolve_lightgbm_bundle_dir,
        )
        from ontograph.inference.gnn_ranker import resolve_gnn_backend

        mroot_arg = getattr(args, "model_dir", None)
        inf_cfg = InferenceConfig(model_root=Path(mroot_arg) if mroot_arg else None)
        lgb_resolved = resolve_lightgbm_bundle_dir(inf_cfg)
        gnn_resolved = resolve_compact_gnn_bundle_dir(inf_cfg)
        mroot = (
            Path(mroot_arg)
            if mroot_arg
            else (
                lgb_resolved.parent
                if lgb_resolved is not None
                else (gnn_resolved.parent if gnn_resolved is not None else Path("artifacts/models"))
            )
        )
        gnn_backend = resolve_gnn_backend()
        lgb_pkg = _iu.find_spec("lightgbm") is not None
        torch_pkg = _iu.find_spec("torch") is not None
        watchfiles_pkg = _iu.find_spec("watchfiles") is not None
        onnx_pkg = _iu.find_spec("onnxruntime") is not None
        from ontograph.retrieval.semantic_onnx import OnnxLocalEncoderAdapter

        sem_backend = "onnx" if OnnxLocalEncoderAdapter().available() else "subword_v2"
        numpy_scipy_ok = (
            _iu.find_spec("numpy") is not None and _iu.find_spec("scipy") is not None
        )
        gnn_rt_ok = numpy_scipy_ok if gnn_backend == "numpy" else torch_pkg
        bundle_health: dict[str, Any] = {}
        for key, bdir_opt, rel, fn, rt_ok in (
            (
                "lightgbm_tuned",
                lgb_resolved,
                DEFAULT_LIGHTGBM_BUNDLE_REL,
                verify_lightgbm_bundle,
                lgb_pkg,
            ),
            (
                "compact_gnn",
                gnn_resolved,
                DEFAULT_COMPACT_GNN_BUNDLE_REL,
                verify_compact_gnn_bundle,
                gnn_rt_ok,
            ),
        ):
            bdir = bdir_opt if bdir_opt is not None else (mroot / rel)
            if not bdir.is_dir():
                bundle_health[key] = {
                    "runtime_available": rt_ok,
                    "bundle_available": False,
                    "bundle_verified": False,
                    "present": False,
                    "verified": False,
                    "loaded": False,
                    "active": False,
                    "status": "missing",
                }
                continue
            try:
                ver_obj: Any = fn(bdir, inf_cfg)
                bundle_health[key] = {
                    "runtime_available": rt_ok,
                    "bundle_available": True,
                    "bundle_verified": True,
                    "present": True,
                    "verified": True,
                    "loaded": False,
                    "active": False,
                    "status": "ok",
                    "model_version": ver_obj.model_version,
                }
            except Exception as exc:
                bundle_health[key] = {
                    "runtime_available": rt_ok,
                    "bundle_available": True,
                    "bundle_verified": False,
                    "present": True,
                    "verified": False,
                    "loaded": False,
                    "active": False,
                    "status": "invalid",
                    "error": str(exc)[:160],
                }

        troubleshooting: list[str] = []
        if mcp_ver is None:
            troubleshooting.append(
                "Install MCP extra: `uv sync --extra mcp` or `pip install '.[mcp]'`."
            )
        if ws_info is not None and not ws_info.get("ready"):
            troubleshooting.append(
                f"Index workspace first: `ontograph index {args.workspace}`."
            )
        if not bundle_health["compact_gnn"]["bundle_verified"] and (
            bundle_health["compact_gnn"]["bundle_available"]
        ):
            troubleshooting.append(
                "Compact GNN bundle failed verification; `auto` skips it unless valid."
            )
        if not bundle_health["lightgbm_tuned"]["bundle_verified"] and (
            bundle_health["lightgbm_tuned"]["bundle_available"]
        ):
            troubleshooting.append(
                "Tuned LightGBM bundle failed verification; `auto` skips it unless valid."
            )
        if gnn_backend == "torch" and not torch_pkg:
            troubleshooting.append(
                "`ONTOGRAPH_GNN_BACKEND=torch` is set, but optional `torch` is not installed; "
                "unset it to use the default Pure-NumPy Compact GNN backend."
            )
        elif not bundle_health["compact_gnn"]["bundle_verified"] and not bundle_health[
            "compact_gnn"
        ]["bundle_available"]:
            troubleshooting.append(
                "Compact GNN weights absent (no PyTorch needed for `.npz`); "
                "reinstall `ontograph-mcp>=2.1.0` or provision locally with "
                "`ontograph setup-gnn --from <local_dir>`."
            )
        elif not gnn_rt_ok:
            troubleshooting.append(
                "Compact GNN requires `numpy` and `scipy` for Pure-NumPy inference."
            )
        if not lgb_pkg:
            if bundle_health["compact_gnn"]["bundle_verified"] and gnn_rt_ok:
                troubleshooting.append(
                    "Optional `lightgbm` not installed; `auto` uses Pure-NumPy `compact_gnn` "
                    "(falls back to deterministic `light_c1` if skipped)."
                )
            else:
                troubleshooting.append(
                    "Optional `lightgbm` not installed; `auto` selects deterministic `light_c1` "
                    "(no ML required)."
                )

        ranker_status: dict[str, Any] = {
            "light": {
                "runtime_installed": True,
                "runtime_available": True,
                "bundle_available": False,
                "bundle_verified": True,
                "loaded": True,
                "active": False,
            },
            "fast": {
                "runtime_installed": lgb_pkg,
                "runtime_available": lgb_pkg,
                "bundle_available": bundle_health["lightgbm_tuned"]["bundle_available"],
                "bundle_verified": bundle_health["lightgbm_tuned"]["bundle_verified"],
                "loaded": False,
                "active": False,
            },
            "graph": {
                "runtime_installed": gnn_rt_ok,
                "runtime_available": gnn_rt_ok,
                "backend": gnn_backend,
                "bundle_available": bundle_health["compact_gnn"]["bundle_available"],
                "bundle_verified": bundle_health["compact_gnn"]["bundle_verified"],
                "loaded": False,
                "active": False,
            },
        }
        auto_ranker = (
            "compact_gnn"
            if (bundle_health["compact_gnn"]["bundle_verified"] and gnn_rt_ok)
            else (
                "lgb_tuned"
                if (bundle_health["lightgbm_tuned"]["bundle_verified"] and lgb_pkg)
                else "light_c1"
            )
        )
        req_bug_mode = str(getattr(args, "bug_mode", "auto") or "auto")
        override_unavail = False
        override_reason: str | None = None
        selected_ranker = auto_ranker
        if gnn_backend == "torch" and not torch_pkg:
            override_unavail = True
            override_reason = "ONTOGRAPH_GNN_BACKEND=torch requested but torch is not installed"
        if req_bug_mode == "graph":
            if bundle_health["compact_gnn"]["bundle_verified"] and gnn_rt_ok:
                selected_ranker = "compact_gnn"
            else:
                override_unavail = True
                selected_ranker = "light_c1"
                override_reason = (
                    "requested --bug-mode graph unavailable "
                    f"(weights_verified={bundle_health['compact_gnn']['bundle_verified']}, "
                    f"runtime_ok={gnn_rt_ok})"
                )
        elif req_bug_mode == "fast":
            if bundle_health["lightgbm_tuned"]["bundle_verified"] and lgb_pkg:
                selected_ranker = "lgb_tuned"
            else:
                override_unavail = True
                selected_ranker = "light_c1"
                override_reason = (
                    "requested --bug-mode fast unavailable "
                    f"(weights_verified={bundle_health['lightgbm_tuned']['bundle_verified']}, "
                    f"lightgbm={lgb_pkg})"
                )
        elif req_bug_mode == "light":
            selected_ranker = "light_c1"

        gnn_avail = bool(bundle_health["compact_gnn"]["bundle_available"])
        gnn_ver = bool(bundle_health["compact_gnn"]["bundle_verified"])
        ranker_diagnostics: dict[str, Any] = {
            "requested_mode": req_bug_mode,
            "weights_absent": not gnn_avail,
            "weights_available": gnn_avail,
            "weights_verified": gnn_ver,
            "ranker_selected": selected_ranker,
            "ranker_lazily_loaded": False,
            "requested_override_unavailable": override_unavail,
            "requested_override_reason": override_reason,
            "normal_c1_fallback": (
                req_bug_mode == "auto" and selected_ranker == "light_c1" and not override_unavail
            ),
            "torch_loaded": "torch" in sys.modules,
        }
        mcp_info: dict[str, Any] = {
            "installed": mcp_ver is not None,
            "sdk_version": mcp_ver,
            "latest_protocol_version": proto_ver,
            "transports": ["stdio", "streamable-http"],
            "default_wire_format": "markdown",
            "default_tool_profile": "compact",
            "tools": [
                "get_codebase_context",
                "get_task_context",
                "locate_bug",
                "find_symbol",
                "trace_dependencies",
                "expand_context",
                "get_index_status",
            ],
            "supported_config_clients": list(ALL_CLIENTS),
            "default_bug_mode": "auto",
            "active_ranker": None,
            "auto_selected_ranker": auto_ranker,
            "ranker_diagnostics": ranker_diagnostics,
            "compact_gnn_numpy_torch_free": True,
            "optional_ml": {
                "lightgbm": lgb_pkg,
                "torch": torch_pkg,
                "onnxruntime": onnx_pkg,
                "watchfiles": watchfiles_pkg,
            },
            "semantic_backend": sem_backend,
            "rankers": ranker_status,
            "model_bundles": bundle_health,
            "workspace_status": {
                "ready": bool(ws_info.get("ready")) if ws_info else None,
                "freshness": ws_info.get("freshness") if ws_info else None,
            }
            if ws_info is not None
            else None,
            "troubleshooting": troubleshooting,
        }
        payload["mcp"] = mcp_info
        payload["ok"] = bool(payload["ok"]) and (mcp_ver is not None)
        human += "\n" + "\n".join(
            [
                f"MCP SDK: {mcp_ver or 'NOT INSTALLED (run install script or uv sync --extra mcp)'}"
                f" | latest_protocol={proto_ver or 'n/a'}",
                "MCP transports: stdio (default), streamable-http (loopback default) | "
                "defaults: compact + markdown",
                f"MCP tools: {len(mcp_info['tools'])} full / 3 compact | "
                f"selected={selected_ranker} (lazily_loaded=False) | "
                f"weights={'verified' if gnn_ver else ('unverified' if gnn_avail else 'absent')} | "
                f"normal_c1_fallback={ranker_diagnostics['normal_c1_fallback']} | "
                f"override_unavailable={override_unavail}",
                f"Backends: gnn={gnn_backend} "
                f"(torch-free={'yes' if gnn_backend == 'numpy' else 'no'}) | "
                f"semantic={sem_backend} | "
                f"optional: lgb={lgb_pkg}, torch={torch_pkg}, "
                f"onnx={onnx_pkg}, watchfiles={watchfiles_pkg}",
                f"Model bundles ({mroot}): lgb_tuned={bundle_health['lightgbm_tuned']['status']}, "
                f"compact_gnn={bundle_health['compact_gnn']['status']}",
                *[f"Hint: {t}" for t in troubleshooting],
            ]
        )
    if getattr(args, "gnn", False):
        from ontograph.inference.config import InferenceConfig as _GnnInfCfg
        from ontograph.inference.selftest import run_gnn_self_test

        mroot_gnn = getattr(args, "model_dir", None)
        gnn_cfg = _GnnInfCfg(model_root=Path(mroot_gnn) if mroot_gnn else None)
        gnn_report = run_gnn_self_test(config=gnn_cfg)
        payload["gnn"] = gnn_report
        payload["ok"] = bool(payload["ok"]) and bool(gnn_report["ok"])
        human += "\n" + "\n".join(
            [
                f"GNN self-test: {gnn_report['state']} (ok={gnn_report['ok']})",
                f"GNN model: {gnn_report['model_id'] or 'missing'} | "
                f"arch={gnn_report['architecture']} | params={gnn_report['parameter_count']} | "
                f"source={gnn_report['model_source']}",
                f"GNN backend: {gnn_report['backend']} | "
                f"torch_loaded={gnn_report['torch_loaded']} | "
                f"load_ms={gnn_report['weights_load_ms']} | "
                f"inference_ms={gnn_report['inference_ms']} | "
                f"delta_vs_c1={gnn_report['delta_from_c1_max_abs']}",
                *(
                    [f"GNN error: {gnn_report['error']}"]
                    if gnn_report.get("error")
                    else []
                ),
            ]
        )
    _emit(payload, as_json=args.json, human_text=human)
    return 0 if payload["ok"] else 1


def _cmd_index(args: argparse.Namespace) -> int:
    from ontograph.index.pipeline import SyncOptions

    pol = IndexPolicy(
        cochange_enabled=not args.no_cochange,
        enable_scip_provider=bool(args.scip_index),
        scip_index_path=args.scip_index,
        pack_cas_blobs=not bool(getattr(args, "no_pack_cas", False)),
    )
    opts = SyncOptions(
        policy=pol,
        force=args.force,
        verify_hashes=args.verify_hashes,
        base_commit=args.base_commit,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        staged_publication=args.staged,
    )
    show_progress = bool(getattr(args, "progress", False)) or (
        not args.json and sys.stderr.isatty()
    )
    last_line_len = 0

    def _cli_progress(evt: dict[str, Any]) -> None:
        nonlocal last_line_len
        state = str(evt.get("state", "INDEXING"))
        stage = str(evt.get("stage", ""))
        disc = int(evt.get("files_discovered", 0) or 0)
        elig = int(evt.get("files_eligible", 0) or 0)
        proc = int(evt.get("files_processed", 0) or 0)
        p_tot = int(evt.get("parse_total", 0) or 0)
        p_done = int(evt.get("parse_processed", 0) or 0)
        elapsed_ms = float(evt.get("elapsed_ms", 0.0) or 0.0)
        stage_ms = float(evt.get("stage_elapsed_ms", 0.0) or 0.0)
        denom = elig if elig > 0 else disc
        eta_txt = ""
        if p_tot > 0 and p_done >= 16 and stage_ms >= 200.0 and p_tot > p_done:
            rate_p = p_done / (stage_ms / 1000.0)
            if rate_p > 0:
                eta_s = (p_tot - p_done) / rate_p
                eta_txt = f" | {rate_p:.0f} files/s | ETA {eta_s:.1f}s"
        elif denom > 0 and proc >= 16 and elapsed_ms >= 250.0 and denom > proc:
            rate_g = proc / (elapsed_ms / 1000.0)
            if rate_g > 0:
                eta_s = (denom - proc) / rate_g
                eta_txt = f" | {rate_g:.0f} files/s | ETA {eta_s:.1f}s"
        if state == "READY":
            line = f"[100.0%] READY ({denom or proc} files, {elapsed_ms / 1000.0:.2f}s)"
        elif denom > 0 and proc > 0:
            pct = min(99.9, (proc / denom) * 100.0)
            line = f"[{pct:5.1f}%] {state} {stage}: {proc}/{denom}{eta_txt}"
        else:
            line = f"[ --- ] {state} {stage} ({elapsed_ms / 1000.0:.1f}s)"
        pad = max(0, last_line_len - len(line))
        last_line_len = len(line)
        sep = "\n" if state == "READY" else ("\r" if sys.stderr.isatty() else "\n")
        sys.stderr.write(f"{line}{' ' * pad}{sep}")
        sys.stderr.flush()

    report = _api().sync(
        args.repo,
        opts,
        progress_callback=_cli_progress if show_progress else None,
    )
    payload = asdict(report)
    total_ms = report.stage_timings_ms.get("total", 0.0)
    human = "\n".join(
        [
            f"Indexed {report.workspace_root} -> {report.snapshot_id} (noop={report.noop})",
            f"Inventory: discovered={report.discovered_entries}, indexed={report.indexed_files}, "
            f"partial={report.partial_files}, failed={report.failed_files}, "
            f"excluded={report.excluded_entries}",
            f"Graph: packages={report.packages_count}, symbols={report.symbols_count}, "
            f"routes={report.routes_count}, data={report.data_entities_count}, "
            f"trusted_edges={report.distinct_canonical_edges} "
            f"(directional={report.directional_graph_edges})",
            f"Refs: raw={report.raw_refs_count}, tiers={report.ref_counts_by_tier}",
            f"Parsed={report.parsed_this_run}, Reused={report.reused_this_run}, "
            f"Time={total_ms:.1f} ms",
        ]
    )
    _emit(payload, as_json=args.json, human_text=human)
    return 0


def _emit_budgeted(raw_json: bytes, *, as_json: bool, fallback_human: str) -> None:
    if as_json:
        print(raw_json.decode("utf-8"))
    else:
        print(fallback_human + f"\n[packed: {len(raw_json)} B]")


def _resolve_cli_budget(args: argparse.Namespace) -> Any:
    from ontograph.context_packing.budget import resolve_budget_policy

    return resolve_budget_policy(args.budget, max_bytes=args.budget_bytes)


def _cmd_stats(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    repo_arg = args.workspace or args.repo or "."
    status = _api().get_index_status(repo_arg, cache_dir=cdir, check_live=args.check_live)
    if args.budget is not None or args.budget_bytes is not None:
        from ontograph.context_packing.packers import pack_status_or_error

        pol = _resolve_cli_budget(args)
        _doc, raw, _tok = pack_status_or_error(status, pol)
        _emit_budgeted(
            raw,
            as_json=args.json,
            fallback_human=(
                f"Stats {status['workspace_root']} ready={status.get('ready')} "
                f"gen={status.get('generation')}"
            ),
        )
        return 0 if status.get("ready") else 1
    if not status.get("ready"):
        _emit(status, as_json=args.json, human_text=f"Not ready: {status.get('reason')}")
        return 1
    human = "\n".join(
        [
            f"Stats {status['workspace_root']} ({status['snapshot_id']})",
            f"Files: indexed={status['indexed_files']}, partial={status['partial_files']}, "
            f"failed={status['failed_files']}, excluded={status['excluded_entries']} "
            f"(discovered={status['discovered_entries']})",
            f"Capabilities: lexical_ready={status['lexical_ready']}, "
            f"structural_ready={status['structural_ready']}, "
            f"freshness={status['freshness']}, dirty={status['dirty_count']}",
            f"Nodes: {status['nodes']}",
            f"Edges: trusted={status['distinct_canonical_edges']}, "
            f"directional={status['directional_graph_edges']}",
            f"Refs: {status['raw_refs']} ({status['refs_by_tier']})",
            f"Languages: {status['languages']}",
        ]
    )
    _emit(status, as_json=args.json, human_text=human)
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    from ontograph.index.watcher import WorkspaceWatcher

    pol = IndexPolicy(cochange_enabled=not args.no_cochange)
    watcher = WorkspaceWatcher(
        args.repo,
        policy=pol,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        base_commit=args.base_commit,
        debounce_ms=args.debounce_ms,
        max_wait_ms=args.max_wait_ms,
        poll_interval_ms=args.poll_interval_ms,
    )
    recs = watcher.run_cycles(max_cycles=args.max_cycles, verify_on_startup=True)
    payload = {
        "backend": watcher.backend,
        "flushes": [asdict(r) for r in recs],
    }
    _emit(
        payload,
        as_json=args.json,
        human_text=f"Watcher ({watcher.backend}) completed {len(recs)} flush(es).",
    )
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    api = _api()
    with api.pin_snapshot(args.repo, cache_dir=cdir) as snap:
        hits = api.search_lexical(snap, args.query, limit=args.limit)
        payload = {
            "snapshot_id": snap.snapshot_id,
            "query": args.query,
            "hits": [asdict(h) for h in hits],
        }
        lines = [f"Search ({snap.snapshot_id}) [{len(hits)} hits]:"]
        for h in hits:
            lines.append(f"  {h.score:.4f}  {h.path}  [{','.join(h.matched_fields)}]")
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_symbol(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    api = _api()
    with api.pin_snapshot(args.repo, cache_dir=cdir) as snap:
        hits = api.find_symbol(
            snap, args.name, kind=args.kind, path_hint=args.path, limit=args.limit
        )
        payload = {
            "snapshot_id": snap.snapshot_id,
            "name": args.name,
            "matches": [asdict(m) for m in hits],
        }
        lines = [f"Symbols matching {args.name!r} ({len(hits)}):"]
        for m in hits:
            lines.append(
                f"  [{m.node_id}] {m.subtype} {m.qualname} @ "
                f"{m.file_path}:{m.line_start}-{m.line_end}"
            )
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _parse_relations(rel_names: list[str] | None) -> set[RelationFamily] | None:
    if not rel_names:
        return None
    return {RelationFamily[r.upper()] for r in rel_names}


def _cmd_neighbors(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    node_arg: int | str = int(args.node) if args.node.isdigit() else args.node
    rels = _parse_relations(args.relation)
    api = _api()
    with api.pin_snapshot(args.repo, cache_dir=cdir) as snap:
        nbrs = api.neighbors(
            snap,
            node_arg,
            direction=args.direction,
            relations=rels,
            limit=args.limit,
        )
        payload = {"snapshot_id": snap.snapshot_id, "neighbors": [asdict(n) for n in nbrs]}
        lines = [f"Neighbors ({len(nbrs)}):"]
        for n in nbrs:
            lines.append(
                f"  --[{n.relation_name} conf={n.confidence:.2f}]--> "
                f"[{n.dst_node_id}] {n.dst_qualname} ({n.dst_file_path}:{n.dst_line_start})"
            )
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_trace(args: argparse.Namespace) -> int:
    if args.symbol:
        from ontograph.intelligence.service import CodebaseIntelligenceService

        rels = _parse_relations(args.relation)
        svc = CodebaseIntelligenceService()
        res = svc.trace_dependencies(
            args.repo,
            args.symbol,
            direction=args.direction,
            relations=rels,
            max_depth=args.depth,
            max_nodes=args.max_nodes,
            max_edges=args.max_edges,
            include_inferred=not args.no_inferred,
            cache_dir=Path(args.cache_dir) if args.cache_dir else None,
            check_live=args.check_live,
        )
        if args.budget is not None or args.budget_bytes is not None:
            from ontograph.context_packing.packers import pack_dependency_trace

            pol = _resolve_cli_budget(args)
            _doc, raw, _tok = pack_dependency_trace(res, pol)
            _emit_budgeted(
                raw,
                as_json=args.json,
                fallback_human=(
                    f"Trace symbol={res.seed_query!r} edges={len(res.edges)} "
                    f"cycles={len(res.cycles_detected)}"
                ),
            )
            return 0
        payload = asdict(res)
        lines = [
            f"Trace symbol={res.seed_query!r} dir={res.direction} depth={res.max_depth} "
            f"ambiguous={res.ambiguous_seeds} truncated={res.truncated} ({res.elapsed_ms:.2f}ms)",
            f"Snapshot: {res.snapshot_id} | nodes={len(res.nodes)} edges={len(res.edges)} "
            f"cycles={len(res.cycles_detected)} unresolved={len(res.unresolved_refs)}",
        ]
        for ed in res.edges[:20]:
            lines.append(
                f"  [{ed.evidence_kind}/{ed.relation} hop={ed.hop} conf={ed.confidence:.2f}] "
                f"{ed.src_symbol} -> {ed.dst_symbol} ({ed.dst_path or 'unresolved'})"
            )
        if res.cycles_detected:
            lines.append(f"Cycles: {[' -> '.join(c) for c in res.cycles_detected[:3]]}")
        lines.append(f"Note: {res.exhaustiveness_note}")
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
        return 0

    if not args.node:
        print("error: provide positional <node> or --symbol <name>", file=sys.stderr)
        return 2

    cdir = Path(args.cache_dir) if args.cache_dir else None
    node_arg: int | str = int(args.node) if args.node.isdigit() else args.node
    rels = _parse_relations(args.relation)
    api = _api()
    with api.pin_snapshot(args.repo, cache_dir=cdir) as snap:
        steps = api.traverse(
            snap,
            [node_arg],
            depth=args.depth,
            direction=args.direction,
            relations=rels,
            max_nodes=args.max_nodes,
        )
        payload = {"snapshot_id": snap.snapshot_id, "steps": [asdict(s) for s in steps]}
        lines = [f"Trace depth={args.depth} ({len(steps)} nodes):"]
        for s in steps:
            lines.append(
                f"  hop={s.hop} score={s.score:.3f} [{s.relation_name}] -> "
                f"[{s.node_id}] {s.qualname} ({s.file_path}:{s.line_start})"
            )
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    api = _api()
    with api.pin_snapshot(args.repo, cache_dir=cdir) as snap:
        report = api.audit_snapshot(snap, verify_sources=True, reparse=args.reparse)
        human = (
            f"Audit {snap.snapshot_id}: {'PASS' if report['valid'] else 'FAIL'} | "
            f"files={report['files_checked']}, byte_recovery={report['byte_recovery_pct']}%"
        )
        _emit(report, as_json=args.json, human_text=human)
        return 0 if report["valid"] else 1


def _cmd_verify_source(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    api = _api()
    with api.pin_snapshot(args.repo, cache_dir=cdir) as snap:
        if args.path:
            sl = api.read_source(
                snap,
                args.path,
                line_start=args.line_start,
                line_end=args.line_end,
                verify_live=True,
            )
            payload = {
                "snapshot_id": sl.snapshot_id,
                "path": sl.file_path,
                "sha256": sl.sha256,
                "lines": [sl.line_start, sl.line_end],
                "stale": sl.stale,
                "bytes": len(sl.content_bytes),
                "text": sl.text,
            }
            _emit(
                payload,
                as_json=args.json,
                human_text=f"{sl.file_path} ({sl.sha256[:12]} stale={sl.stale}):\n{sl.text}",
            )
            return 0
        report = api.audit_snapshot(snap, verify_sources=True, reparse=False)
        payload = {
            "snapshot_id": snap.snapshot_id,
            "files_checked": report["files_checked"],
            "recovered": report["source_bytes_recovered"],
            "byte_recovery_pct": report["byte_recovery_pct"],
            "valid": report["valid"],
        }
        _emit(
            payload,
            as_json=args.json,
            human_text=(
                f"Source recovery: {report['source_bytes_recovered']}/{report['files_checked']} "
                f"({report['byte_recovery_pct']}%)"
            ),
        )
        return 0 if report["valid"] else 1


def _cmd_sample_edges(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    api = _api()
    with api.pin_snapshot(args.repo, cache_dir=cdir) as snap:
        samples = api.sample_edges_for_review(snap, n=args.n, seed=args.seed)
        if args.out:
            out_p = Path(args.out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(
                "\n".join(json.dumps(item) for item in samples) + ("\n" if samples else ""),
                encoding="utf-8",
            )
        payload = {"snapshot_id": snap.snapshot_id, "count": len(samples), "samples": samples}
        lines = [f"Sampled {len(samples)} edges (seed={args.seed}, verdict=None):"]
        for s in samples:
            lines.append(
                f"  {s['review_id']} [{s['language']}/{s['relation_family']}] "
                f"{s['caller_symbol']} -> {s['callee_symbol']}"
            )
        _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_handcheck(args: argparse.Namespace) -> int:
    try:
        from eval.review_edges import run_interactive_handcheck, score_review_queue
    except ModuleNotFoundError:
        repo_root = Path(__file__).resolve().parents[2]
        if (repo_root / "eval" / "review_edges.py").is_file() and str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from eval.review_edges import run_interactive_handcheck, score_review_queue

    if args.file:
        qpath = Path(args.file)
        if args.interactive:
            summary = run_interactive_handcheck(
                qpath,
                reviewer=args.reviewer or "independent_reviewer",
                resume=args.resume,
            )
        else:
            items = [
                json.loads(line)
                for line in qpath.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            summary = score_review_queue(items, strict_rubric=args.strict)
        _emit(
            summary,
            as_json=args.json,
            human_text=f"Handcheck gate={summary['gate_status']} | "
            f"sampled={summary['sampled']}, reviewed={summary['reviewed']}, "
            f"precision={summary['precision']}",
        )
        return 0
    return _cmd_sample_edges(args)


def _cmd_storage(args: argparse.Namespace) -> int:
    from ontograph.config import default_workspace_cache_dir
    from ontograph.storage.database import open_database
    from ontograph.storage.quotas import enforce_cache_quotas, purge_workspace_cache
    from ontograph.workspace import WorkspaceJail

    jail = WorkspaceJail(args.repo)
    cdir = Path(args.cache_dir) if args.cache_dir else default_workspace_cache_dir(jail.root)
    if args.purge:
        res = purge_workspace_cache(cdir, dry_run=args.dry_run)
        _emit(
            res,
            as_json=args.json,
            human_text=f"Purge (dry_run={args.dry_run}): purged={res['purged']}, "
            f"blocked={res['blocked_by_active_leases']}",
        )
        return 0 if not res["blocked_by_active_leases"] else 1

    db_path = cdir / "index.db"
    conn = open_database(db_path, readonly=True) if db_path.is_file() and args.dry_run else (
        open_database(db_path) if db_path.is_file() else None
    )
    try:
        if conn is None:
            res = {"error": "not_indexed", "cache_dir": str(cdir)}
            _emit(res, as_json=args.json, human_text=f"No index at {cdir}")
            return 1
        pol = IndexPolicy(
            max_cache_bytes=args.max_bytes,
            max_retained_generations=args.max_generations,
        )
        res = enforce_cache_quotas(cdir, conn, pol, dry_run=args.dry_run)
        bd = res["breakdown"]
        _emit(
            res,
            as_json=args.json,
            human_text=(
                f"Storage {cdir}: apparent={bd['total_apparent_bytes']} B, "
                f"allocated={bd['total_allocated_bytes']} B, "
                f"files={bd['total_files']}, over_quota={res['over_quota']}"
            ),
        )
        return 0
    finally:
        if conn is not None:
            conn.close()


def _cmd_export(args: argparse.Namespace) -> int:
    cdir = Path(args.cache_dir) if args.cache_dir else None
    api = _api()
    with api.pin_snapshot(args.repo, cache_dir=cdir) as snap:
        data = api.export_graph_json(snap)
        serialized = json.dumps(data, indent=2)
        if args.out:
            Path(args.out).write_text(serialized + "\n", encoding="utf-8")
        else:
            print(serialized)
    return 0


def _format_retrieval_human(packed: dict[str, Any]) -> str:
    lines = [
        f"Retrieve [{packed['status']}] evidence={packed['evidence']} "
        f"gen={packed['gen']} regime={packed['regime']} ({packed.get('bytes', 0)} B)",
    ]
    if packed.get("degraded"):
        lines.append("Degraded: " + ", ".join(packed["degraded"]))
    for c in packed.get("results", []):
        rs = "; ".join(r.get("detail", "") for r in c.get("reasons", [])[:2])
        lines.append(
            f"  #{c['rank']:<2} {c['score']:.4f}  {c['path']}  "
            f"[{','.join(c['ch'])}] prot={c['prot']} {('— ' + rs) if rs else ''}"
        )
    pg = packed.get("page", {})
    if pg.get("more"):
        lines.append(
            f"More: showing {pg['vis']}/{pg['total']} (rem_prot={pg['rem_prot']}) "
            f"cursor={pg.get('cursor')}"
        )
    if pg.get("broaden") and pg.get("btok"):
        lines.append(f"Broaden token: {pg['btok']}")
    lines.append(f"Next: {packed['next']}")
    return "\n".join(lines)


def _cursor_cache_path(repo: str, cache_dir: str | None, token: str) -> Path:
    from ontograph.config import default_workspace_cache_dir
    from ontograph.workspace import WorkspaceJail

    root = WorkspaceJail(repo).root
    cdir = Path(cache_dir) if cache_dir else default_workspace_cache_dir(root)
    safe = "".join(ch for ch in token if ch.isalnum() or ch in ("_", "-"))[:64]
    return cdir / "retrieval_cursors" / f"{safe}.json"


def _persist_cli_cursor(
    repo: str, cache_dir: str | None, resp: Any, *, query_text: str = ""
) -> None:
    import os
    import time

    from ontograph.workspace import ensure_private_dir

    pg = resp.pagination
    if not pg.cursor and not pg.broaden_token:
        return
    cdir = _cursor_cache_path(repo, cache_dir, "x").parent
    ensure_private_dir(cdir)
    # Persist only bounded redacted metadata (no raw source/log bytes).
    common = {
        "workspace_id": resp.workspace_id,
        "workspace_root": str(Path(repo).resolve()),
        "cache_dir": cache_dir,
        "generation": resp.generation,
        "snapshot_id": resp.snapshot_id,
        "profile": resp.profile,
        "regime": resp.regime,
        "policy": resp.policy_version,
        "expires_at": time.time() + 600.0,
        "page_size": pg.page_size,
    }
    if pg.cursor:
        cp = _cursor_cache_path(repo, cache_dir, pg.cursor)
        payload = {
            **common,
            "kind": "page",
            "offset": len(resp.results),
            "pool": [c.to_compact(max_reasons=1) for c in resp.full_pool[:1000]],
        }
        cp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        os.chmod(cp, 0o600)
    if pg.broaden_token:
        from ontograph.retrieval.diagnostics import redact_text

        bp = _cursor_cache_path(repo, cache_dir, pg.broaden_token)
        payload = {
            **common,
            "kind": "broaden",
            "broaden_step": 0,
            "query": redact_text(query_text)[:512],
        }
        bp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        os.chmod(bp, 0o600)


def _cmd_retrieve(args: argparse.Namespace) -> int:
    from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
    from ontograph.retrieval.service import RetrievalService

    auth_roots = tuple(args.authorized_log_root) if args.authorized_log_root else ()
    if args.log_path and not auth_roots:
        from ontograph.workspace import WorkspaceJail

        auth_roots = (str(WorkspaceJail(args.repo).root),)
    req = RetrievalRequest(
        workspace_root=args.repo,
        query_text=args.query or "",
        cache_dir=args.cache_dir,
        generation=args.generation,
        explicit_paths=tuple(args.path or ()),
        explicit_symbols=tuple(args.symbol or ()),
        explicit_routes=tuple(args.route or ()),
        stack_text=args.stack or "",
        log_path=args.log_path,
        authorized_log_roots=auth_roots,
        profile=RetrievalProfile(args.profile),
        limit=args.limit,
        deadline_ms=args.deadline_ms,
        response_budget_bytes=args.budget_bytes,
        include_tests=bool(args.include_tests),
        include_docs=bool(args.include_docs),
        emit_receipt=bool(args.receipt),
        fusion_mode=args.fusion_mode,
    )
    svc = RetrievalService()
    resp, packed, feat = svc.retrieve(
        req,
        explicit_broaden=bool(args.broaden),
        broaden_cap=args.max_broaden_files,
        emit_features=bool(args.export_features),
    )
    _persist_cli_cursor(args.repo, args.cache_dir, resp, query_text=args.query or "")
    if args.export_features and feat is not None:
        from ontograph.retrieval.features import save_feature_bundle

        save_feature_bundle(
            Path(args.export_features),
            stem=f"req_{resp.request_id}",
            features=feat["features"],
            manifest=feat["manifest"],
            projection=feat["projection"],
        )
    if args.receipt and resp.receipt is not None and args.json:
        packed["receipt"] = asdict(resp.receipt)
    _emit(packed, as_json=args.json, human_text=_format_retrieval_human(packed))
    return 0 if resp.status.value in ("OK", "WEAK_EVIDENCE", "NO_MATCH", "PARTIAL") else 1


def _cmd_retrieve_page(args: argparse.Namespace) -> int:
    import time

    from ontograph.retrieval.service import _open_snapshot_or_lexical_fallback
    from ontograph.workspace import WorkspaceJail

    cp = _cursor_cache_path(args.repo, args.cache_dir, args.cursor)
    if not cp.is_file():
        payload = {"status": "INVALID_INPUT", "degraded": ["cursor_unknown_or_expired"]}
        _emit(payload, as_json=args.json, human_text="error: cursor unknown or expired")
        return 1
    data = json.loads(cp.read_text(encoding="utf-8"))
    if data.get("kind") != "page" or float(data.get("expires_at", 0)) < time.time():
        payload = {"status": "INVALID_INPUT", "degraded": ["cursor_expired"]}
        _emit(payload, as_json=args.json, human_text="error: cursor expired")
        return 1
    snap, _fb, ws_id = _open_snapshot_or_lexical_fallback(
        WorkspaceJail(args.repo).root,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
    )
    try:
        cur_gen = snap.generation
    finally:
        snap.close()
    if ws_id != data.get("workspace_id"):
        payload = {"status": "INVALID_INPUT", "degraded": ["cursor_workspace_mismatch"]}
        _emit(payload, as_json=args.json, human_text="error: cursor workspace mismatch")
        return 1
    if cur_gen != data.get("generation"):
        payload = {"status": "STALE_SNAPSHOT", "degraded": ["cursor_generation_superseded"]}
        _emit(payload, as_json=args.json, human_text="error: snapshot updated since cursor")
        return 1
    pool = data.get("pool", [])
    off = int(args.offset if args.offset is not None else data.get("offset", 0))
    psize = max(1, min(200, int(args.limit or data.get("page_size", 5))))
    items = pool[off : off + psize]
    page_payload: dict[str, Any] = {
        "status": "OK" if items else "NO_MATCH",
        "gen": cur_gen,
        "offset": off,
        "total": len(pool),
        "more": (off + len(items)) < len(pool),
        "results": items,
    }
    human = "\n".join(
        [f"Page gen={cur_gen} [{off}..{off + len(items)}/{len(pool)}]:"]
        + [f"  #{c['rank']:<2} {c['score']:.4f}  {c['path']}" for c in items]
    )
    _emit(page_payload, as_json=args.json, human_text=human)
    return 0


def _cmd_retrieve_broaden(args: argparse.Namespace) -> int:
    import time

    from ontograph.retrieval.contracts import RetrievalProfile, RetrievalRequest
    from ontograph.retrieval.service import RetrievalService

    bp = _cursor_cache_path(args.repo, args.cache_dir, args.token)
    if not bp.is_file():
        payload = {"status": "INVALID_INPUT", "degraded": ["broaden_token_unknown_or_expired"]}
        _emit(payload, as_json=args.json, human_text="error: broaden token unknown or expired")
        return 1
    data = json.loads(bp.read_text(encoding="utf-8"))
    if data.get("kind") != "broaden" or float(data.get("expires_at", 0)) < time.time():
        payload = {"status": "INVALID_INPUT", "degraded": ["broaden_token_expired"]}
        _emit(payload, as_json=args.json, human_text="error: broaden token expired")
        return 1
    next_cap = 1000 if int(data.get("broaden_step", 0)) >= 1 else 500
    q_txt = args.query or str(data.get("query", ""))
    req = RetrievalRequest(
        workspace_root=args.repo,
        workspace_id=data.get("workspace_id"),
        generation=int(data["generation"]),
        query_text=q_txt,
        cache_dir=args.cache_dir,
        profile=RetrievalProfile(str(data.get("profile", "default"))),
        limit=int(args.limit or data.get("page_size", 5)),
        max_broaden_files=next_cap,
        response_budget_bytes=args.budget_bytes,
    )
    svc = RetrievalService()
    resp, packed, _ = svc.retrieve(req, explicit_broaden=True, broaden_cap=next_cap)
    _persist_cli_cursor(args.repo, args.cache_dir, resp, query_text=args.query or "")
    _emit(packed, as_json=args.json, human_text=_format_retrieval_human(packed))
    return 0 if resp.status.value in ("OK", "WEAK_EVIDENCE", "NO_MATCH", "PARTIAL") else 1


def _cmd_retrieve_eval(args: argparse.Namespace) -> int:
    from ontograph.retrieval.evaluation import validate_phase02_bundle

    res = validate_phase02_bundle(Path(args.report_dir))
    _emit(
        res,
        as_json=args.json,
        human_text=f"Phase 2 bundle valid={res['valid']} errors={res['errors']}",
    )
    return 0 if res["valid"] else 1


def _cmd_locate(args: argparse.Namespace) -> int:
    from ontograph.inference.config import InferenceConfig, RankingMode
    from ontograph.inference.engine import InferenceEngine
    from ontograph.inputs.contracts import DEFAULT_INLINE_LOG_MAX_BYTES, InputLimits
    from ontograph.intelligence.contracts import RouteRequest
    from ontograph.intelligence.router import (
        AdaptiveOptimizationController,
        is_adaptive_routing_enabled,
    )

    if args.log and args.log_stdin:
        print("error: pass either --log or --log-stdin, not both", file=sys.stderr)
        return 2

    max_inline = (
        int(args.max_inline_log_bytes)
        if args.max_inline_log_bytes is not None
        else DEFAULT_INLINE_LOG_MAX_BYTES
    )
    limits = InputLimits(max_inline_log_bytes=max_inline)
    limits.validate()

    inline_log = args.log or ""
    if args.log_stdin:
        raw_stdin = sys.stdin.buffer.read(limits.max_inline_log_bytes + 1)
        inline_log = raw_stdin.decode("utf-8", errors="replace")

    adaptive_on = is_adaptive_routing_enabled(
        False if bool(getattr(args, "no_adaptive_routing", False)) else None
    )
    mode = RankingMode(args.mode)
    cfg = InferenceConfig(
        default_mode=mode,
        model_root=Path(args.model_dir) if args.model_dir else None,
        lightgbm_bundle_dir=Path(args.lightgbm_dir) if args.lightgbm_dir else None,
        compact_gnn_bundle_dir=Path(args.gnn_dir) if args.gnn_dir else None,
        prefer_safetensors=bool(args.prefer_safetensors),
        cpu_threads=int(args.cpu_threads),
        adaptive_routing=adaptive_on,
    )
    ctrl = AdaptiveOptimizationController(enabled=adaptive_on)
    route_plan = ctrl.decide(
        RouteRequest(
            query=args.query or "",
            tool_name="cli_locate",
            explicit_paths=tuple(args.path or ()),
            explicit_symbols=tuple(args.symbol or ()),
            explicit_routes=tuple(args.route or ()),
            log=inline_log,
            stack=args.stack or "",
            log_path=args.log_path,
            mode_override=(mode.value if mode != RankingMode.AUTO else None),
            budget_override=args.budget,
            deadline_ms=float(args.deadline_ms),
        )
    )
    exec_state = ctrl.begin_execution(route_plan)
    engine = InferenceEngine(cfg, input_limits=limits)
    result = engine.locate(
        args.repo,
        query=args.query or "",
        log=inline_log,
        mode=mode,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        explicit_paths=tuple(args.path or ()),
        explicit_symbols=tuple(args.symbol or ()),
        explicit_routes=tuple(args.route or ()),
        stack_text=args.stack or "",
        log_path=args.log_path,
        authorized_log_roots=tuple(args.authorized_log_root or ()),
        session_id=args.session_id,
        include_tests=bool(args.include_tests),
        include_docs=bool(args.include_docs),
        deadline_ms=float(args.deadline_ms),
        limit=int(args.limit),
        route_plan=route_plan,
        exec_state=exec_state,
    )
    rm = result.ranking
    if args.budget is not None or args.budget_bytes is not None:
        from ontograph.context_packing.packers import pack_bug_localization

        pol = _resolve_cli_budget(args)
        _doc, raw, _tok = pack_bug_localization(result, pol)
        _emit_budgeted(
            raw,
            as_json=args.json,
            fallback_human=(
                f"Locate [{result.retrieval_status}] ranker={rm.actual_ranker} "
                f"cands={len(result.candidates)}"
            ),
        )
        return (
            0 if result.retrieval_status in ("OK", "WEAK_EVIDENCE", "NO_MATCH", "PARTIAL") else 1
        )
    payload = asdict(result)
    lines = [
        f"Locate [{result.retrieval_status}] mode={rm.requested_mode} -> "
        f"ranker={rm.actual_ranker} ({rm.model_version}) "
        f"health={rm.health_status.value} degraded={rm.degraded}",
        f"Selection: {rm.selection_reason or 'n/a'}"
        + (f" | fallback={rm.fallback_reason}" if rm.fallback_reason else ""),
        f"Snapshot: {result.snapshot_id} (gen={result.generation}) | "
        f"pool={result.total_pool_size} nodes={result.projected_nodes} "
        f"edges={result.projected_edges}",
        f"Timing: retrieval={result.retrieval_ms:.2f}ms ranking={rm.ranking_ms:.2f}ms "
        f"(weights_load={rm.weights_load_ms:.2f}ms) total={result.total_ms:.2f}ms",
        f"Anchors: retention={rm.anchor_retention_enforced} "
        f"final_protect={rm.protect_direct_anchors}",
    ]
    if args.show_diagnostics and result.input_summary is not None:
        isum = result.input_summary
        ext = isum["extracted"]
        lines.append(
            f"Diagnostics: mode={isum['input_mode']} status={isum['status']} "
            f"bytes={isum['input_bytes']} lines={isum['input_lines']} "
            f"distilled={isum['distilled_bytes']}B "
            f"dup_collapsed={isum['duplicate_lines_collapsed']} "
            f"redactions={isum['redactions_applied']} truncated={isum['truncated']}"
        )
        for err in ext["errors"][:5]:
            lines.append(
                f"  error[{err['kind']} x{err['count']} L{err['line']}]: {err['message'][:120]}"
            )
        for fr in ext["frames"][:5]:
            tp_note = f" (tp:{fr['kept_reason']})" if fr["third_party"] else ""
            lines.append(
                f"  frame[{fr['lang']}]: {fr['path']}:{fr['line']} "
                f"{fr['symbol'] or ''}{tp_note}"
            )
    if rm.fallback_reason:
        lines.append(f"Fallback: {rm.fallback_reason}")
    if result.degraded_reasons:
        lines.append("Degraded: " + ", ".join(result.degraded_reasons))
    for c in result.candidates:
        anc = "anchor" if c.is_direct_anchor else "-"
        lines.append(
            f"  #{c.rank:<2} {c.score:.4f} (c1=#{c.c1_rank:<2} base={c.base_score:.4f}) "
            f"{c.path} [{','.join(c.channels)}] {anc}"
        )
    _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0 if result.retrieval_status in ("OK", "WEAK_EVIDENCE", "NO_MATCH", "PARTIAL") else 1


def _cmd_context(args: argparse.Namespace) -> int:
    from ontograph.intelligence.service import CodebaseIntelligenceService

    svc = CodebaseIntelligenceService()
    ctx = svc.get_codebase_context(
        args.repo,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        check_live=bool(args.check_live),
    )
    if args.budget is not None or args.budget_bytes is not None:
        from ontograph.context_packing.packers import pack_codebase_context

        pol = _resolve_cli_budget(args)
        _doc, raw, _tok = pack_codebase_context(ctx, pol)
        _emit_budgeted(
            raw,
            as_json=args.json,
            fallback_human=(
                f"Context {ctx.workspace_root} mods={len(ctx.modules)} "
                f"fw={len(ctx.detected_frameworks)}"
            ),
        )
        return 0
    payload = asdict(ctx)
    fws = ", ".join(f["name"] for f in ctx.detected_frameworks) or "none verified"
    lines = [
        f"Context {ctx.workspace_root} ({ctx.snapshot_id}, freshness={ctx.freshness}, "
        f"dirty={ctx.dirty_count}, {ctx.elapsed_ms:.2f}ms)",
        f"Languages: {ctx.languages}",
        f"Frameworks (manifest-verified): {fws}",
        f"Modules ({len(ctx.modules)}): "
        + ", ".join(f"{m['module']}({m['file_count']})" for m in ctx.modules[:8]),
        f"Routes={len(ctx.routes)} Controllers={len(ctx.controllers)} "
        f"Services={len(ctx.services)} DataModels={len(ctx.data_models)} Tests={len(ctx.tests)}",
    ]
    if ctx.unknowns:
        lines.append("Unknowns: " + ", ".join(ctx.unknowns[:6]))
    if ctx.coverage_limitations:
        lines.append("Limitations: " + ", ".join(ctx.coverage_limitations[:6]))
    _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_task_context(args: argparse.Namespace) -> int:
    from ontograph.inputs.contracts import DiagnosticInput
    from ontograph.intelligence.router import is_adaptive_routing_enabled
    from ontograph.intelligence.service import CodebaseIntelligenceService

    adaptive_on = is_adaptive_routing_enabled(
        False if bool(getattr(args, "no_adaptive_routing", False)) else None
    )
    svc = CodebaseIntelligenceService(adaptive_routing=adaptive_on)
    d_inp = DiagnosticInput(
        query=args.query or "",
        log=args.log or "",
        log_path=args.log_path,
        stack=args.stack or "",
        paths=tuple(args.path or ()),
        symbols=tuple(args.symbol or ()),
        routes=tuple(args.route or ()),
        authorized_log_roots=tuple(args.authorized_log_root or ()),
        include_tests=bool(args.include_tests),
        include_docs=bool(args.include_docs),
        deadline_ms=float(args.deadline_ms),
        limit=int(args.limit),
    )
    res = svc.get_task_context(
        args.repo,
        diagnostic_input=d_inp,
        intent_override=args.intent,
        use_graph=not bool(args.no_graph),
        bug_mode=args.mode,
        model_root=Path(args.model_dir) if args.model_dir else None,
        include_excerpts=bool(args.include_excerpts),
        limit=int(args.limit),
        deadline_ms=float(args.deadline_ms),
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        check_live=bool(args.check_live),
    )
    if args.budget is not None or args.budget_bytes is not None:
        from ontograph.context_packing.packers import pack_task_context

        pol = _resolve_cli_budget(args)
        _doc, raw, _tok = pack_task_context(res, pol)
        _emit_budgeted(
            raw,
            as_json=args.json,
            fallback_human=(
                f"TaskContext [{res.status}] intent={res.routing.intent.value} "
                f"items={len(res.items)}"
            ),
        )
        return 0 if res.status in ("OK", "WEAK_EVIDENCE", "NO_MATCH", "PARTIAL") else 1
    payload = asdict(res)
    rt = res.routing
    lines = [
        f"TaskContext [{res.status}] intent={rt.intent.value} (ambig={rt.is_ambiguous}) "
        f"route={rt.route_target} retrieval={res.retrieval_mode} ({res.elapsed_ms:.2f}ms)",
        f"Snapshot: {res.snapshot_id} (freshness={res.freshness}, dirty={res.dirty_count})",
    ]
    for it in res.items:
        lines.append(
            f"  #{it.rank:<2} {it.score:.4f} [{it.role}] {it.path} "
            f"({', '.join(it.reasons[:3])})"
        )
    if res.related_tests:
        lines.append(
            "Related tests: " + ", ".join(t["path"] for t in res.related_tests[:5])
        )
    if res.uncertainties:
        lines.append("Uncertainties: " + ", ".join(res.uncertainties))
    _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0 if res.status in ("OK", "WEAK_EVIDENCE", "NO_MATCH", "PARTIAL") else 1


def _cmd_find_symbol_v4(args: argparse.Namespace) -> int:
    from ontograph.intelligence.service import CodebaseIntelligenceService

    svc = CodebaseIntelligenceService()
    res = svc.find_symbol(
        args.repo,
        args.symbol,
        kind=args.kind,
        path_hint=args.path,
        allow_partial=not bool(args.no_partial),
        limit=int(args.limit),
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        check_live=bool(args.check_live),
    )
    if args.budget is not None or args.budget_bytes is not None:
        from ontograph.context_packing.packers import pack_symbol_lookup

        pol = _resolve_cli_budget(args)
        _doc, raw, _tok = pack_symbol_lookup(res, pol)
        _emit_budgeted(
            raw,
            as_json=args.json,
            fallback_human=(
                f"FindSymbol {res.query_symbol!r} matches={len(res.matches)} "
                f"ambig={res.ambiguous}"
            ),
        )
        return 0
    payload = asdict(res)
    lines = [
        f"FindSymbol {res.query_symbol!r} mode={res.match_mode} ambiguous={res.ambiguous} "
        f"matches={len(res.matches)} truncated={res.truncated} ({res.elapsed_ms:.2f}ms)"
    ]
    for m in res.matches:
        lines.append(
            f"  [{m.node_id}] {m.subtype} {m.qualname} @ "
            f"{m.file_path}:{m.line_start}-{m.line_end} ({m.match_kind})"
        )
    _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_impact(args: argparse.Namespace) -> int:
    from ontograph.intelligence.service import CodebaseIntelligenceService

    svc = CodebaseIntelligenceService()
    res = svc.analyze_change_impact(
        args.repo,
        tuple(args.target),
        max_depth=int(args.depth),
        max_nodes=int(args.max_nodes),
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        check_live=bool(args.check_live),
    )
    if args.budget is not None or args.budget_bytes is not None:
        from ontograph.context_packing.packers import pack_change_impact

        pol = _resolve_cli_budget(args)
        _doc, raw, _tok = pack_change_impact(res, pol)
        _emit_budgeted(
            raw,
            as_json=args.json,
            fallback_human=(
                f"Impact direct={len(res.direct_dependents)} "
                f"trans={len(res.transitive_dependents)}"
            ),
        )
        return 0
    payload = asdict(res)
    lines = [
        f"Impact targets={args.target} direct={len(res.direct_dependents)} "
        f"transitive={len(res.transitive_dependents)} routes={len(res.affected_routes)} "
        f"data={len(res.affected_data_entities)} tests={len(res.affected_tests)} "
        f"cycles={len(res.cycles_detected)} truncated={res.truncated} ({res.elapsed_ms:.2f}ms)"
    ]
    for d in res.direct_dependents[:10]:
        lines.append(
            f"  [direct/{d['via_relation']}] {d['qualname']} ({d['file_path']})"
        )
    if res.risk_notes:
        lines.append("Risk notes: " + ", ".join(res.risk_notes))
    lines.append(f"Note: {res.exhaustiveness_note}")
    _emit(payload, as_json=args.json, human_text="\n".join(lines))
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    try:
        import mcp as _mcp  # noqa: F401
    except ImportError:
        print(
            "error: MCP SDK not installed. Run `./scripts/install.sh` (or `scripts\\install.ps1` "
            "on Windows), or `uv sync --extra mcp` from a checkout.",
            file=sys.stderr,
        )
        return 2
    from ontograph.intelligence.router import is_adaptive_routing_enabled
    from ontograph.mcp.config import MCPServerConfig
    from ontograph.mcp.server import run_stdio, run_streamable_http

    budget_val: str | int = args.budget
    if isinstance(budget_val, str) and budget_val.isascii() and budget_val.isdigit():
        budget_val = int(budget_val)
    raw_ws = str(args.workspace).strip()
    is_auto_ws = raw_ws.lower() == "auto"
    allowed_roots = tuple(Path(p) for p in (args.allowed_root or ()))
    from ontograph.v3 import default_v3_config_from_env

    adaptive_on = is_adaptive_routing_enabled(
        False if bool(getattr(args, "no_adaptive_routing", False)) else None
    )
    env_v3 = default_v3_config_from_env()
    cli_v3 = getattr(args, "v3_engine", None)
    v3_on = env_v3.v3_engine if cli_v3 is None else bool(cli_v3)
    cli_v3_gnn = getattr(args, "v3_gnn_mode", None)
    v3_gnn_mode = env_v3.effective_gnn_mode() if cli_v3_gnn is None else cli_v3_gnn
    cfg = MCPServerConfig(
        workspace=Path.cwd() if is_auto_ws else Path(raw_ws),
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        dynamic_workspace=is_auto_ws,
        allowed_roots=allowed_roots,
        transport=args.transport,
        host=args.host,
        port=args.port,
        streamable_http_path=args.http_path,
        allowed_hosts=tuple(args.allowed_host or ()),
        allowed_origins=tuple(args.allowed_origin or ()),
        output_mode=args.output_mode,
        wire_format=getattr(args, "wire_format", "json"),
        tool_profile=getattr(args, "tool_profile", "full"),
        default_budget=budget_val,
        default_bug_mode=args.bug_mode,
        model_root=Path(args.model_dir) if args.model_dir else None,
        lightgbm_dir=Path(args.lightgbm_dir) if args.lightgbm_dir else None,
        gnn_dir=Path(args.gnn_dir) if args.gnn_dir else None,
        cpu_threads=args.cpu_threads,
        max_request_body_bytes=args.max_request_body_bytes,
        inline_log_max_bytes=args.inline_log_max_bytes,
        max_concurrent_requests=args.max_concurrent_requests,
        rate_limit_per_minute=args.rate_limit_per_minute,
        request_timeout_s=args.request_timeout_s,
        log_file=Path(args.log_file) if args.log_file else None,
        bearer_token_env=args.token_env,
        issuer_url=args.issuer_url,
        resource_server_url=args.resource_server_url,
        required_scopes=tuple(args.required_scope or ()),
        jwks_url=args.jwks_url,
        jwt_public_key_pem_env=args.jwt_public_key_env,
        workspace_claim=args.workspace_claim,
        allow_non_loopback=bool(args.allow_non_loopback),
        tls_terminated=bool(args.tls_terminated),
        require_auth=bool(args.require_auth),
        auto_index=not bool(getattr(args, "no_auto_index", False)),
        live_sync=not bool(getattr(args, "no_live_sync", False)),
        max_concurrent_index_jobs=int(getattr(args, "max_index_jobs", 1)),
        index_debounce_ms=float(getattr(args, "index_debounce_ms", 200.0)),
        index_max_queue_size=int(getattr(args, "index_max_queue_size", 2048)),
        adaptive_routing=adaptive_on,
        v3_engine=v3_on,
        v3_gnn_mode=v3_gnn_mode,
    )
    if cfg.transport == "stdio":
        run_stdio(cfg)
    else:
        run_streamable_http(cfg)
    return 0


def _cmd_mcp_config(args: argparse.Namespace) -> int:
    from ontograph.mcp.client_configs import generate_client_config, generate_ide_rules

    try:
        out = generate_client_config(
            args.client,
            args.workspace,
            command=args.command_bin,
            transport=args.transport,
            url=args.url,
            server_name=args.server_name,
            bug_mode=args.bug_mode,
            budget=args.budget,
            auth_header_env=args.auth_header_env,
            dynamic_workspace=bool(getattr(args, "dynamic", False)),
            allowed_roots=tuple(str(x) for x in (getattr(args, "allowed_root", None) or ())),
            wire_format=getattr(args, "wire_format", None),
            tool_profile=getattr(args, "tool_profile", None),
        )
        rules_out = (
            generate_ide_rules(args.client, server_name=args.server_name)
            if bool(getattr(args, "show_rules", False))
            else None
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    payload = asdict(out)
    if rules_out is not None:
        payload["rules"] = asdict(rules_out)
    human_parts = [
        f"# Client: {out.client} ({out.verification_status})",
        f"# Target: {out.target_path} ({out.fmt})",
        out.content,
        "",
        *[f"# Note: {n}" for n in out.notes],
    ]
    if rules_out is not None:
        human_parts.extend(
            ["", f"# IDE Rules Target: {rules_out.target_path}", rules_out.content.rstrip()]
        )
    human = "\n".join(human_parts)
    _emit(payload, as_json=args.json, human_text=human)
    return 0


def _cmd_runtime(args: argparse.Namespace) -> int:
    from ontograph.runtime_manager import (
        inspect_runtime_status,
        install_ml_runtime,
        provision_local_model_bundle,
        verify_pinned_requirements,
    )

    action = str(args.runtime_action)
    if action == "status":
        data = inspect_runtime_status(
            model_root=Path(args.model_dir) if args.model_dir else None
        )
        human_lines = [
            f"OntoGraph Runtime ({data['platform']['os_name']}/{data['platform']['arch']}, "
            f"Python {data['platform']['python_version']})",
            f"Default bug mode: {data['default_bug_mode']} | "
            f"MCP installed: {data['mcp_installed']}",
            f"Install root: {data['platform']['install_root']}",
            f"Models dir:   {data['platform']['models_dir']}",
            f"Auto-download weights: {data['auto_download_allowed']} "
            f"({data['auto_download_reason']})",
        ]
        for rk, info in data["rankers"].items():
            human_lines.append(
                f"  - {rk}: runtime_installed={info['runtime_installed']} "
                f"bundle_present={info['bundle_present']} "
                f"bundle_verified={info['bundle_verified']} "
                f"loaded={info['loaded']} active={info['active']}"
            )
        _emit(data, as_json=bool(args.json), human_text="\n".join(human_lines))
        return 0
    if action == "verify":
        req_p = Path(args.requirements)
        ok_req, specs, errs = verify_pinned_requirements(req_p)
        data = {"ok": ok_req, "requirements": str(req_p), "specs": specs, "errors": errs}
        _emit(
            data,
            as_json=bool(args.json),
            human_text=(
                f"Requirements pin check: {'OK' if ok_req else 'FAILED'} ({len(specs)} pins)"
            ),
        )
        return 0 if ok_req else 1
    if action == "install-ml":
        res = install_ml_runtime(
            args.tier,
            install_root=Path(args.install_root) if args.install_root else None,
            requirements_path=Path(args.requirements) if args.requirements else None,
            source_spec=args.source_spec,
            dry_run=bool(args.dry_run),
        )
        _emit(res, as_json=bool(args.json), human_text=json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if action == "provision-model":
        res = provision_local_model_bundle(
            Path(args.source),
            kind=args.kind,
            models_root=Path(args.models_root) if args.models_root else None,
            dry_run=bool(args.dry_run),
        )
        _emit(res, as_json=bool(args.json), human_text=json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    return 2


def _cmd_ui(args: argparse.Namespace) -> int:
    try:
        import starlette as _st  # noqa: F401
        import uvicorn as _uv  # noqa: F401
    except ImportError:
        print(
            "error: Local UI requires optional [mcp] extra (`starlette` + `uvicorn`).",
            file=sys.stderr,
        )
        return 2
    from ontograph.ui_server import run_ui_server

    allowed = tuple(Path(p) for p in (args.allowed_root or ()))
    init_ws = Path(args.workspace) if args.workspace else None
    run_ui_server(
        host=args.host,
        port=args.port,
        initial_workspace=init_ws,
        allowed_roots=allowed,
        model_root=Path(args.model_dir) if args.model_dir else None,
        open_browser=bool(args.open),
    )
    return 0


def _cmd_tray(args: argparse.Namespace) -> int:
    from ontograph.tray import launch_tray

    return launch_tray(
        cache_root=Path(args.cache_dir) if args.cache_dir else None,
        ontograph_bin=args.ontograph_bin,
        poll_seconds=int(args.poll_seconds),
        check_only=bool(args.check),
        status_json=bool(args.status_json),
        do_install_autostart=bool(args.install_autostart),
        do_remove_autostart=bool(args.remove_autostart),
    )


def _cmd_lifecycle(args: argparse.Namespace) -> int:
    from ontograph.index.lifecycle import (
        LifecycleConfig,
        WorkspaceLifecycleManager,
        clear_control_command,
        write_control_command,
    )

    ws = Path(args.workspace)
    cdir = Path(args.cache_dir) if args.cache_dir else None
    mgr = WorkspaceLifecycleManager(
        ws,
        cache_dir=cdir,
        config=LifecycleConfig(
            auto_first_index=True,
            live_sync=bool(getattr(args, "watch", False)),
        ),
    )
    act = str(args.lifecycle_action)
    if act == "status":
        data = mgr.status()
    elif act == "pause":
        data = {"ok": True, "control": write_control_command(mgr.cache_dir, "pause")}
    elif act == "resume":
        clear_control_command(mgr.cache_dir)
        data = {"ok": True, "control": {"command": "resume"}, "status": mgr.status()}
    elif act == "cancel":
        data = {"ok": True, "control": write_control_command(mgr.cache_dir, "cancel")}
    elif act == "start":
        if not args.wait:
            cur_st = mgr.status()
            cur_state = str(cur_st.get("state", ""))
            active_states = ("DISCOVERING", "INDEXING", "FINALIZING", "UPDATING", "PAUSED")
            already_running = (
                cur_state in active_states and bool(cur_st.get("writer_active"))
            ) or (bool(args.watch) and bool(cur_st.get("watcher_active")))
            already_ready = (
                not args.force
                and not args.watch
                and cur_state == "READY"
                and int(cur_st.get("dirty_count", 0) or 0) == 0
            )
            if already_running or already_ready:
                data = {"ok": True, "started": False, "detached": False, "status": cur_st}
            else:
                import subprocess

                cmd = [
                    sys.executable,
                    "-m",
                    "ontograph",
                    "lifecycle",
                    "start",
                    "--workspace",
                    str(mgr.jail.root),
                    "--wait",
                ]
                if cdir is not None:
                    cmd.extend(["--cache-dir", str(cdir.resolve())])
                if args.force:
                    cmd.append("--force")
                if args.watch:
                    cmd.append("--watch")
                popen_kwargs: dict[str, Any] = {
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL,
                }
                if sys.platform == "win32":
                    popen_kwargs["creationflags"] = (
                        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                        | getattr(subprocess, "DETACHED_PROCESS", 0)
                    )
                    popen_kwargs["close_fds"] = True
                else:
                    popen_kwargs["start_new_session"] = True
                proc = subprocess.Popen(cmd, **popen_kwargs)
                data = {
                    "ok": True,
                    "started": True,
                    "detached": True,
                    "worker_pid": proc.pid,
                    "status": cur_st,
                }
        else:
            started = mgr.start_background_index(force_reconcile=bool(args.force))
            try:
                if started:
                    t = mgr._index_thread
                    if t is not None:
                        t.join()
                if args.watch:
                    if not started:
                        clear_control_command(mgr.cache_dir)
                        mgr.start_live_watcher()
                    tw = mgr._watch_thread
                    if tw is not None:
                        tw.join()
            except KeyboardInterrupt:
                mgr.cancel()
            data = {"ok": True, "started": started, "status": mgr.status()}
    else:
        return 2
    _emit(data, as_json=bool(args.json), human_text=json.dumps(data, indent=2))
    return 0


def _version_string() -> str:
    import importlib.metadata

    from ontograph import __version__

    try:
        meta = importlib.metadata.metadata("ontograph-mcp")
        name = str(meta["Name"] or "")
        ver = str(meta["Version"] or __version__)
        if name.lower() == "ontograph-mcp":
            return f"%(prog)s {__version__} ({name}=={ver})"
    except Exception:
        pass
    return f"%(prog)s {__version__} (ontograph-mcp=={__version__}, source)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ontograph",
        description="OntoGraph local-first code intelligence & MCP CLI",
    )
    parser.add_argument("--version", action="version", version=_version_string())
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check runtime, SQLite FTS5, and Tree-sitter ABIs")
    p_doc.add_argument("--mcp", action="store_true", help="Include MCP SDK and server readiness")
    p_doc.add_argument(
        "--gnn",
        action="store_true",
        help="Verify bundled/configured Compact Rel-GATv2 GNN and run deterministic self-test",
    )
    p_doc.add_argument("--workspace", default=None, help="Optional workspace to inspect with --mcp")
    p_doc.add_argument("--model-dir", default=None, help="Optional model bundle root for --mcp")
    p_doc.add_argument(
        "--bug-mode",
        choices=("auto", "fast", "graph", "light"),
        default="auto",
        help="Optional bug-localization mode to diagnose with --mcp",
    )
    p_doc.add_argument("--cache-dir", default=None)
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=_cmd_doctor)

    p_idx = sub.add_parser("index", help="Index or incrementally sync a repository")
    p_idx.add_argument("repo")
    p_idx.add_argument("--force", action="store_true")
    p_idx.add_argument("--verify-hashes", action="store_true")
    p_idx.add_argument("--base-commit", default=None)
    p_idx.add_argument("--no-cochange", action="store_true")
    p_idx.add_argument("--staged", action="store_true")
    p_idx.add_argument("--scip-index", default=None)
    p_idx.add_argument(
        "--pack-cas",
        action="store_true",
        help="Store CAS blobs in pack files (now enabled by default)",
    )
    p_idx.add_argument(
        "--no-pack-cas",
        action="store_true",
        help="Store CAS blobs as loose per-file .zlib blobs instead of pack files",
    )
    p_idx.add_argument(
        "--progress",
        action="store_true",
        help="Print indexing progress percentage and ETA to stderr",
    )
    p_idx.add_argument("--cache-dir", default=None)
    p_idx.add_argument("--json", action="store_true")
    p_idx.set_defaults(func=_cmd_index)

    p_stats = sub.add_parser("stats", help="Show index statistics and inventory denominators")
    p_stats.add_argument(
        "repo", nargs="?", default=None, help="Repository path (or use --workspace)"
    )
    p_stats.add_argument(
        "--workspace", default=None, help="Repository path (alias for positional repo)"
    )
    p_stats.add_argument("--check-live", action="store_true")
    p_stats.add_argument("--cache-dir", default=None)
    p_stats.add_argument("--budget", default=None, help="Phase 4D minimal|balanced|deep|<tokens>")
    p_stats.add_argument("--budget-bytes", type=int, default=None)
    p_stats.add_argument("--json", action="store_true")
    p_stats.set_defaults(func=_cmd_stats)

    p_watch = sub.add_parser("watch", help="Opt-in debounced workspace watcher (scan fallback)")
    p_watch.add_argument("repo")
    p_watch.add_argument("--debounce-ms", type=float, default=120.0)
    p_watch.add_argument("--max-wait-ms", type=float, default=800.0)
    p_watch.add_argument("--poll-interval-ms", type=float, default=200.0)
    p_watch.add_argument("--max-cycles", type=int, default=1)
    p_watch.add_argument("--base-commit", default=None)
    p_watch.add_argument("--no-cochange", action="store_true")
    p_watch.add_argument("--cache-dir", default=None)
    p_watch.add_argument("--json", action="store_true")
    p_watch.set_defaults(func=_cmd_watch)

    p_search = sub.add_parser("search", help="Run weighted SQLite FTS5 lexical search")
    p_search.add_argument("repo")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=20)
    p_search.add_argument("--cache-dir", default=None)
    p_search.add_argument("--json", action="store_true")
    p_search.set_defaults(func=_cmd_search)

    p_sym = sub.add_parser("symbol", help="Look up symbols by qualname or short name")
    p_sym.add_argument("repo")
    p_sym.add_argument("name")
    p_sym.add_argument("--kind", default=None)
    p_sym.add_argument("--path", default=None)
    p_sym.add_argument("--limit", type=int, default=50)
    p_sym.add_argument("--cache-dir", default=None)
    p_sym.add_argument("--json", action="store_true")
    p_sym.set_defaults(func=_cmd_symbol)

    p_nbr = sub.add_parser("neighbors", help="Inspect 1-hop graph neighbors")
    p_nbr.add_argument("repo")
    p_nbr.add_argument("node")
    p_nbr.add_argument("--direction", choices=("both", "out", "in"), default="both")
    p_nbr.add_argument("--relation", action="append", default=None)
    p_nbr.add_argument("--limit", type=int, default=50)
    p_nbr.add_argument("--cache-dir", default=None)
    p_nbr.add_argument("--json", action="store_true")
    p_nbr.set_defaults(func=_cmd_neighbors)

    p_tr = sub.add_parser("trace", help="Bounded multi-hop graph or symbol dependency traversal")
    p_tr.add_argument("repo")
    p_tr.add_argument("node", nargs="?", default=None)
    p_tr.add_argument("--symbol", default=None, help="Phase 4C confirmed+inferred symbol trace")
    p_tr.add_argument("--depth", type=int, default=2)
    p_tr.add_argument("--direction", choices=("both", "out", "in"), default="both")
    p_tr.add_argument("--relation", action="append", default=None)
    p_tr.add_argument("--max-nodes", type=int, default=128)
    p_tr.add_argument("--max-edges", type=int, default=256)
    p_tr.add_argument("--no-inferred", action="store_true")
    p_tr.add_argument("--check-live", action="store_true")
    p_tr.add_argument("--cache-dir", default=None)
    p_tr.add_argument("--budget", default=None, help="Phase 4D minimal|balanced|deep|<tokens>")
    p_tr.add_argument("--budget-bytes", type=int, default=None)
    p_tr.add_argument("--json", action="store_true")
    p_tr.set_defaults(func=_cmd_trace)

    p_aud = sub.add_parser("audit", help="Verify DB, FTS5, OGCSR v1, and CAS byte recovery")
    p_aud.add_argument("repo")
    p_aud.add_argument("--reparse", action="store_true")
    p_aud.add_argument("--cache-dir", default=None)
    p_aud.add_argument("--json", action="store_true")
    p_aud.set_defaults(func=_cmd_audit)

    p_vs = sub.add_parser("verify-source", help="Verify byte-exact source recovery")
    p_vs.add_argument("repo")
    p_vs.add_argument("--path", default=None)
    p_vs.add_argument("--line-start", type=int, default=None)
    p_vs.add_argument("--line-end", type=int, default=None)
    p_vs.add_argument("--cache-dir", default=None)
    p_vs.add_argument("--json", action="store_true")
    p_vs.set_defaults(func=_cmd_verify_source)

    p_se = sub.add_parser("sample-edges", help="Stratified edge sampling with blank verdicts")
    p_se.add_argument("repo")
    p_se.add_argument("--n", type=int, default=20)
    p_se.add_argument("--seed", type=int, default=42)
    p_se.add_argument("--out", default=None)
    p_se.add_argument("--cache-dir", default=None)
    p_se.add_argument("--json", action="store_true")
    p_se.set_defaults(func=_cmd_sample_edges)

    p_hc = sub.add_parser("handcheck", help="Sample or score independent edge adjudications")
    p_hc.add_argument("repo")
    p_hc.add_argument("--n", type=int, default=20)
    p_hc.add_argument("--seed", type=int, default=42)
    p_hc.add_argument("--out", default=None)
    p_hc.add_argument("--file", default=None)
    p_hc.add_argument("--interactive", action="store_true")
    p_hc.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True)
    p_hc.add_argument("--reviewer", default=None)
    p_hc.add_argument("--strict", action="store_true")
    p_hc.add_argument("--cache-dir", default=None)
    p_hc.add_argument("--json", action="store_true")
    p_hc.set_defaults(func=_cmd_handcheck)

    p_stor = sub.add_parser("storage", help="Inspect cache storage breakdown, quotas, or purge")
    p_stor.add_argument("repo")
    p_stor.add_argument("--dry-run", action="store_true")
    p_stor.add_argument("--purge", action="store_true")
    p_stor.add_argument("--max-bytes", type=int, default=None)
    p_stor.add_argument("--max-generations", type=int, default=2)
    p_stor.add_argument("--cache-dir", default=None)
    p_stor.add_argument("--json", action="store_true")
    p_stor.set_defaults(func=_cmd_storage)

    p_exp = sub.add_parser("export", help="Export canonical graph JSON")
    p_exp.add_argument("repo")
    p_exp.add_argument("--format", choices=("json",), default="json")
    p_exp.add_argument("--out", default=None)
    p_exp.add_argument("--cache-dir", default=None)
    p_exp.set_defaults(func=_cmd_export)

    p_ret = sub.add_parser("retrieve", help="Phase 2 diagnostic retrieval (compact 4 KiB envelope)")
    p_ret.add_argument("repo")
    p_ret.add_argument("--query", default="")
    p_ret.add_argument("--path", action="append", default=None)
    p_ret.add_argument("--symbol", action="append", default=None)
    p_ret.add_argument("--route", action="append", default=None)
    p_ret.add_argument("--stack", default="")
    p_ret.add_argument("--log-path", default=None)
    p_ret.add_argument("--authorized-log-root", action="append", default=None)
    p_ret.add_argument(
        "--profile",
        choices=(
            "default",
            "exact_only",
            "lexical",
            "plain_bm25",
            "diagnostic_off",
            "lexical_recovery",
            "experimental",
        ),
        default="default",
    )
    p_ret.add_argument("--fusion-mode", choices=("auto", "bm25_first", "rrf"), default="auto")
    p_ret.add_argument("--limit", type=int, default=5)
    p_ret.add_argument("--deadline-ms", type=float, default=1500.0)
    p_ret.add_argument("--budget-bytes", type=int, default=4096)
    p_ret.add_argument("--generation", type=int, default=None)
    p_ret.add_argument("--broaden", action="store_true")
    p_ret.add_argument("--max-broaden-files", type=int, default=500)
    p_ret.add_argument("--include-tests", action="store_true")
    p_ret.add_argument("--include-docs", action="store_true")
    p_ret.add_argument("--receipt", action="store_true")
    p_ret.add_argument("--export-features", default=None)
    p_ret.add_argument("--cache-dir", default=None)
    p_ret.add_argument("--json", action="store_true")
    p_ret.set_defaults(func=_cmd_retrieve)

    p_rp = sub.add_parser("retrieve-page", help="Fetch next page from a snapshot-bound cursor")
    p_rp.add_argument("repo")
    p_rp.add_argument("cursor")
    p_rp.add_argument("--offset", type=int, default=None)
    p_rp.add_argument("--limit", type=int, default=None)
    p_rp.add_argument("--cache-dir", default=None)
    p_rp.add_argument("--json", action="store_true")
    p_rp.set_defaults(func=_cmd_retrieve_page)

    p_rb = sub.add_parser("retrieve-broaden", help="Widen discovery on a pinned generation")
    p_rb.add_argument("repo")
    p_rb.add_argument("token")
    p_rb.add_argument("--query", default="")
    p_rb.add_argument("--limit", type=int, default=None)
    p_rb.add_argument("--budget-bytes", type=int, default=4096)
    p_rb.add_argument("--cache-dir", default=None)
    p_rb.add_argument("--json", action="store_true")
    p_rb.set_defaults(func=_cmd_retrieve_broaden)

    p_re = sub.add_parser("retrieve-eval", help="Validate a Phase 2 v1.1 report bundle")
    p_re.add_argument("report_dir")
    p_re.add_argument("--json", action="store_true")
    p_re.set_defaults(func=_cmd_retrieve_eval)

    p_loc = sub.add_parser(
        "locate",
        help="Phase 4A local CPU bug localization (auto|graph|fast|light ranker modes)",
    )
    p_loc.add_argument("repo")
    p_loc.add_argument("--query", default="")
    p_loc.add_argument("--mode", choices=("auto", "fast", "graph", "light"), default="auto")
    p_loc.add_argument("--model-dir", default=None)
    p_loc.add_argument("--lightgbm-dir", default=None)
    p_loc.add_argument("--gnn-dir", default=None)
    p_loc.add_argument("--prefer-safetensors", action="store_true")
    p_loc.add_argument("--cpu-threads", type=int, default=2)
    p_loc.add_argument("--path", action="append", default=None)
    p_loc.add_argument("--symbol", action="append", default=None)
    p_loc.add_argument("--route", action="append", default=None)
    p_loc.add_argument("--stack", default="")
    p_loc.add_argument("--log", default="", help="Inline terminal/log text (never written to disk)")
    p_loc.add_argument(
        "--log-stdin", action="store_true", help="Read bounded inline log from stdin (in-memory)"
    )
    p_loc.add_argument("--log-path", default=None)
    p_loc.add_argument("--authorized-log-root", action="append", default=None)
    p_loc.add_argument("--session-id", default=None)
    p_loc.add_argument("--max-inline-log-bytes", type=int, default=None)
    p_loc.add_argument(
        "--show-diagnostics",
        action="store_true",
        help="Include compact redacted diagnostic summary in text output",
    )
    p_loc.add_argument("--include-tests", action="store_true")
    p_loc.add_argument("--include-docs", action="store_true")
    p_loc.add_argument("--limit", type=int, default=10)
    p_loc.add_argument("--deadline-ms", type=float, default=1500.0)
    p_loc.add_argument("--cache-dir", default=None)
    p_loc.add_argument("--budget", default=None, help="Phase 4D minimal|balanced|deep|<tokens>")
    p_loc.add_argument("--budget-bytes", type=int, default=None)
    p_loc.add_argument(
        "--no-adaptive-routing",
        action="store_true",
        help="Disable Phase C adaptive routing (ablation mode)",
    )
    p_loc.add_argument("--json", action="store_true")
    p_loc.set_defaults(func=_cmd_locate)

    p_ctx = sub.add_parser(
        "context", help="Phase 4C bounded repository architecture overview"
    )
    p_ctx.add_argument("repo")
    p_ctx.add_argument("--check-live", action="store_true")
    p_ctx.add_argument("--cache-dir", default=None)
    p_ctx.add_argument("--budget", default=None, help="Phase 4D minimal|balanced|deep|<tokens>")
    p_ctx.add_argument("--budget-bytes", type=int, default=None)
    p_ctx.add_argument("--json", action="store_true")
    p_ctx.set_defaults(func=_cmd_context)

    p_tc = sub.add_parser(
        "task-context", help="Phase 4C task-aware context retrieval (general & bug tasks)"
    )
    p_tc.add_argument("repo")
    p_tc.add_argument("--query", default="")
    p_tc.add_argument("--intent", default=None)
    p_tc.add_argument("--mode", choices=("auto", "fast", "graph", "light"), default=None)
    p_tc.add_argument("--model-dir", default=None)
    p_tc.add_argument("--log", default="")
    p_tc.add_argument("--log-path", default=None)
    p_tc.add_argument("--authorized-log-root", action="append", default=None)
    p_tc.add_argument("--stack", default="")
    p_tc.add_argument("--path", action="append", default=None)
    p_tc.add_argument("--symbol", action="append", default=None)
    p_tc.add_argument("--route", action="append", default=None)
    p_tc.add_argument("--no-graph", action="store_true")
    p_tc.add_argument("--include-excerpts", action="store_true")
    p_tc.add_argument("--include-tests", action="store_true")
    p_tc.add_argument("--include-docs", action="store_true")
    p_tc.add_argument("--limit", type=int, default=10)
    p_tc.add_argument("--deadline-ms", type=float, default=1500.0)
    p_tc.add_argument("--check-live", action="store_true")
    p_tc.add_argument("--cache-dir", default=None)
    p_tc.add_argument("--budget", default=None, help="Phase 4D minimal|balanced|deep|<tokens>")
    p_tc.add_argument("--budget-bytes", type=int, default=None)
    p_tc.add_argument(
        "--no-adaptive-routing",
        action="store_true",
        help="Disable Phase C adaptive routing (ablation mode)",
    )
    p_tc.add_argument("--json", action="store_true")
    p_tc.set_defaults(func=_cmd_task_context)

    p_fs = sub.add_parser(
        "find-symbol", help="Phase 4C exact/partial symbol lookup with ambiguity flags"
    )
    p_fs.add_argument("repo")
    p_fs.add_argument("--symbol", required=True)
    p_fs.add_argument("--kind", default=None)
    p_fs.add_argument("--path", default=None)
    p_fs.add_argument("--no-partial", action="store_true")
    p_fs.add_argument("--limit", type=int, default=25)
    p_fs.add_argument("--check-live", action="store_true")
    p_fs.add_argument("--cache-dir", default=None)
    p_fs.add_argument("--budget", default=None, help="Phase 4D minimal|balanced|deep|<tokens>")
    p_fs.add_argument("--budget-bytes", type=int, default=None)
    p_fs.add_argument("--json", action="store_true")
    p_fs.set_defaults(func=_cmd_find_symbol_v4)

    p_imp = sub.add_parser(
        "impact", help="Phase 4C bounded incoming change-impact analysis"
    )
    p_imp.add_argument("repo")
    p_imp.add_argument("--target", action="append", required=True)
    p_imp.add_argument("--depth", type=int, default=2)
    p_imp.add_argument("--max-nodes", type=int, default=128)
    p_imp.add_argument("--check-live", action="store_true")
    p_imp.add_argument("--cache-dir", default=None)
    p_imp.add_argument("--budget", default=None, help="Phase 4D minimal|balanced|deep|<tokens>")
    p_imp.add_argument("--budget-bytes", type=int, default=None)
    p_imp.add_argument("--json", action="store_true")
    p_imp.set_defaults(func=_cmd_impact)

    p_srv = sub.add_parser(
        "serve", help="Phase 4E universal read-only MCP server (stdio | streamable-http)"
    )
    p_srv.add_argument(
        "--workspace",
        required=True,
        help="Explicit workspace directory, or 'auto' for STDIO dynamic resolution",
    )
    p_srv.add_argument(
        "--allowed-root",
        action="append",
        default=None,
        help="Repeatable authorized parent directory for --workspace auto",
    )
    p_srv.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--http-path", default="/mcp")
    p_srv.add_argument("--allowed-host", action="append", default=None)
    p_srv.add_argument("--allowed-origin", action="append", default=None)
    p_srv.add_argument("--output-mode", choices=("auto", "structured", "text"), default="auto")
    p_srv.add_argument("--wire-format", choices=("json", "markdown"), default="markdown")
    p_srv.add_argument("--tool-profile", choices=("full", "compact"), default="compact")
    p_srv.add_argument("--budget", default="balanced")
    p_srv.add_argument("--bug-mode", choices=("auto", "fast", "graph", "light"), default="auto")
    p_srv.add_argument("--model-dir", default=None)
    p_srv.add_argument("--lightgbm-dir", default=None)
    p_srv.add_argument("--gnn-dir", default=None)
    p_srv.add_argument("--cpu-threads", type=int, default=2)
    p_srv.add_argument("--max-request-body-bytes", type=int, default=8_388_608)
    p_srv.add_argument("--inline-log-max-bytes", type=int, default=None)
    p_srv.add_argument("--max-concurrent-requests", type=int, default=8)
    p_srv.add_argument("--rate-limit-per-minute", type=int, default=120)
    p_srv.add_argument("--request-timeout-s", type=float, default=30.0)
    p_srv.add_argument("--cache-dir", default=None)
    p_srv.add_argument("--log-file", default=None)
    p_srv.add_argument("--token-env", default=None, help="Loopback-only bearer token env var name")
    p_srv.add_argument("--issuer-url", default=None)
    p_srv.add_argument("--resource-server-url", default=None)
    p_srv.add_argument("--jwks-url", default=None)
    p_srv.add_argument("--jwt-public-key-env", default=None)
    p_srv.add_argument("--required-scope", action="append", default=None)
    p_srv.add_argument("--workspace-claim", default="workspaces")
    p_srv.add_argument("--allow-non-loopback", action="store_true")
    p_srv.add_argument("--tls-terminated", action="store_true")
    p_srv.add_argument("--require-auth", action="store_true")
    p_srv.add_argument("--no-auto-index", action="store_true")
    p_srv.add_argument("--no-live-sync", action="store_true")
    p_srv.add_argument("--max-index-jobs", type=int, default=1)
    p_srv.add_argument("--index-debounce-ms", type=float, default=200.0)
    p_srv.add_argument("--index-max-queue-size", type=int, default=2048)
    p_srv.add_argument(
        "--no-adaptive-routing",
        action="store_true",
        help="Disable Phase C adaptive routing (ablation mode)",
    )
    p_srv.add_argument(
        "--v3-engine",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable/disable reversible OntoGraph V3 causal localization engine (default: off)",
    )
    p_srv.add_argument(
        "--v3-gnn-mode",
        choices=("adaptive", "fixed", "off"),
        default=None,
        help="V3 frozen Rel-GATv2 GNN fusion mode: adaptive (default), fixed, or off (ablation)",
    )
    p_srv.set_defaults(func=_cmd_serve)

    from ontograph.mcp.client_configs import ALL_CLIENTS

    p_cfg = sub.add_parser(
        "mcp-config", help="Print MCP client configuration snippet (never overwrites files)"
    )
    p_cfg.add_argument("--client", choices=ALL_CLIENTS, required=True)
    p_cfg.add_argument("--workspace", required=True)
    p_cfg.add_argument("--command", dest="command_bin", default="ontograph")
    p_cfg.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    p_cfg.add_argument("--url", default="http://127.0.0.1:8765/mcp")
    p_cfg.add_argument("--server-name", default="ontograph")
    p_cfg.add_argument("--bug-mode", choices=("auto", "fast", "graph", "light"), default="auto")
    p_cfg.add_argument("--budget", default="balanced")
    p_cfg.add_argument("--wire-format", choices=("json", "markdown"), default="markdown")
    p_cfg.add_argument("--tool-profile", choices=("full", "compact"), default="compact")
    p_cfg.add_argument("--show-rules", action="store_true")
    p_cfg.add_argument("--auth-header-env", default=None)
    p_cfg.add_argument(
        "--dynamic",
        action="store_true",
        help="Use client workspace variable (${workspaceFolder}, ${CLAUDE_PROJECT_DIR:-.}) or auto",
    )
    p_cfg.add_argument(
        "--allowed-root",
        action="append",
        default=None,
        help="Repeatable authorized parent directory when emitting --workspace auto",
    )
    p_cfg.add_argument("--json", action="store_true")
    p_cfg.set_defaults(func=_cmd_mcp_config)

    p_rt = sub.add_parser("runtime", help="Inspect, install, and verify local runtimes and models")
    rt_sub = p_rt.add_subparsers(dest="runtime_action", required=True)

    p_rt_st = rt_sub.add_parser("status", help="Show installed runtimes and verified local bundles")
    p_rt_st.add_argument("--model-dir", default=None)
    p_rt_st.add_argument("--json", action="store_true")
    p_rt_st.set_defaults(func=_cmd_runtime)

    p_rt_vf = rt_sub.add_parser("verify", help="Verify pinned ML requirements file")
    p_rt_vf.add_argument("--requirements", default="requirements-ml-cpu.txt")
    p_rt_vf.add_argument("--json", action="store_true")
    p_rt_vf.set_defaults(func=_cmd_runtime)

    p_rt_in = rt_sub.add_parser(
        "install-ml", help="Install optional pinned CPU ML packages into isolated ml-venv"
    )
    p_rt_in.add_argument("--tier", choices=("light", "lightgbm", "ml-cpu"), required=True)
    p_rt_in.add_argument("--install-root", default=None)
    p_rt_in.add_argument("--requirements", default=None)
    p_rt_in.add_argument("--from", dest="source_spec", default=None)
    p_rt_in.add_argument("--dry-run", action="store_true")
    p_rt_in.add_argument("--json", action="store_true")
    p_rt_in.set_defaults(func=_cmd_runtime)

    p_rt_pm = rt_sub.add_parser(
        "provision-model", help="Validate and copy a local verified model bundle (no downloads)"
    )
    p_rt_pm.add_argument("--kind", choices=("lightgbm", "compact_gnn"), required=True)
    p_rt_pm.add_argument("--source", required=True)
    p_rt_pm.add_argument("--models-root", default=None)
    p_rt_pm.add_argument("--dry-run", action="store_true")
    p_rt_pm.add_argument("--json", action="store_true")
    p_rt_pm.set_defaults(func=_cmd_runtime)

    from ontograph.setup_ux import register_setup

    p_lc = sub.add_parser(
        "lifecycle", help="Inspect or control automatic indexing and live sync lifecycle"
    )
    lc_sub = p_lc.add_subparsers(dest="lifecycle_action", required=True)
    for act_name, help_txt in (
        ("status", "Show lifecycle state and indexing progress"),
        ("start", "Start background indexing/reconciliation"),
        ("pause", "Request pause for an active indexing job"),
        ("resume", "Resume a paused indexing job"),
        ("cancel", "Cancel an active indexing job cleanly"),
    ):
        sub_p = lc_sub.add_parser(act_name, help=help_txt)
        sub_p.add_argument("--workspace", default=".")
        sub_p.add_argument("--cache-dir", default=None)
        if act_name == "start":
            sub_p.add_argument("--force", action="store_true")
            sub_p.add_argument("--watch", action="store_true")
            sub_p.add_argument("--wait", action="store_true")
        sub_p.add_argument("--json", action="store_true")
        sub_p.set_defaults(func=_cmd_lifecycle)

    register_setup(sub.add_parser("setup", help="Index a project and connect an MCP client"))

    p_ui = sub.add_parser(
        "ui", help="Launch loopback-only local setup and runtime management interface"
    )
    p_ui.add_argument("--host", default="127.0.0.1", help="Loopback bind host (default: 127.0.0.1)")
    p_ui.add_argument("--port", type=int, default=8766)
    p_ui.add_argument("--workspace", default=None, help="Optional initial repository to authorize")
    p_ui.add_argument("--allowed-root", action="append", default=None)
    p_ui.add_argument("--model-dir", default=None)
    p_ui.add_argument("--open", action="store_true", help="Open browser after binding")
    p_ui.set_defaults(func=_cmd_ui)

    p_tray = sub.add_parser(
        "tray", help="Optional lightweight Linux status tray (zero core GUI dependencies)"
    )
    p_tray.add_argument("--cache-dir", default=None)
    p_tray.add_argument("--ontograph-bin", default=None)
    p_tray.add_argument("--poll-seconds", type=int, default=2)
    p_tray.add_argument("--check", action="store_true", help="Report detected tray backend")
    p_tray.add_argument("--status-json", action="store_true", help="Print aggregated tray JSON")
    p_tray.add_argument("--install-autostart", action="store_true")
    p_tray.add_argument("--remove-autostart", action="store_true")
    p_tray.set_defaults(func=_cmd_tray)

    p_gnn = sub.add_parser(
        "setup-gnn",
        help="Validate and provision local Pure-NumPy Compact GNN weights (zero PyTorch)",
    )
    p_gnn.add_argument(
        "--from",
        dest="source",
        default=None,
        help="Verified local compact_typed_s42_full_v1 bundle directory",
    )
    p_gnn.add_argument("--models-root", default=None, help="Override destination models directory")
    p_gnn.add_argument(
        "--online",
        action="store_true",
        help="Request online download (blocked while upstream dataset rights remain unapproved)",
    )
    p_gnn.add_argument("--dry-run", action="store_true")
    p_gnn.add_argument("--verify-only", action="store_true")
    p_gnn.add_argument("--json", action="store_true")
    p_gnn.set_defaults(func=_cmd_setup_gnn)

    p_sem = sub.add_parser(
        "setup-semantic",
        help="Opt-in download & verify local MIT/Apache quantized CPU ONNX semantic encoder",
    )
    p_sem.add_argument(
        "--model",
        choices=("bge-small-en-v1.5", "all-MiniLM-L6-v2"),
        default="bge-small-en-v1.5",
    )
    p_sem.add_argument(
        "--from",
        dest="source",
        default=None,
        help="Optional local directory containing verified ONNX model + tokenizer files",
    )
    p_sem.add_argument("--dir", default=None, help="Override destination model directory")
    p_sem.add_argument("--dry-run", action="store_true")
    p_sem.add_argument("--verify-only", action="store_true")
    p_sem.add_argument("--json", action="store_true")
    p_sem.set_defaults(func=_cmd_setup_semantic)

    p_map = sub.add_parser("map", help="Print graph-ranked repository map (PageRank hubs)")
    p_map.add_argument("--workspace", default=".")
    p_map.add_argument("--max-files", type=int, default=40)
    p_map.add_argument("--cache-dir", default=None)
    p_map.add_argument("--json", action="store_true")
    p_map.set_defaults(func=_cmd_map)

    p_diff = sub.add_parser("diff", help="Analyze git diff blast radius and minimal targeted tests")
    p_diff.add_argument("--workspace", default=".")
    p_diff.add_argument("--base", default="HEAD")
    p_diff.add_argument("--cache-dir", default=None)
    p_diff.add_argument("--json", action="store_true")
    p_diff.set_defaults(func=_cmd_diff)

    p_skel = sub.add_parser("skeleton", help="Print compact AST skeleton for one or more files")
    p_skel.add_argument("files", nargs="+")
    p_skel.add_argument("--workspace", default=".")
    p_skel.add_argument("--cache-dir", default=None)
    p_skel.add_argument("--json", action="store_true")
    p_skel.set_defaults(func=_cmd_skeleton)

    p_comp = sub.add_parser(
        "compress", help="Compress noisy pytest/tsc/cargo/server stdout from --file or stdin"
    )
    p_comp.add_argument("--file", default=None)
    p_comp.add_argument("--max-bytes", type=int, default=4096)
    p_comp.add_argument("--json", action="store_true")
    p_comp.set_defaults(func=_cmd_compress)

    p_run = sub.add_parser(
        "run",
        help="Run a command (shell=False) with streaming output compression and recovery",
    )
    p_run.add_argument("--max-bytes", type=int, default=4096)
    p_run.add_argument("--workspace", default=".")
    p_run.add_argument("--cache-dir", default=None)
    p_run.add_argument("--raw", action="store_true", help="Direct raw passthrough (no compression)")
    p_run.add_argument("--force-compress", action="store_true")
    p_run.add_argument("--session", default="")
    p_run.add_argument("--json", action="store_true")
    p_run.add_argument("cmd", nargs=argparse.REMAINDER)
    p_run.set_defaults(func=_cmd_run)

    p_rec = sub.add_parser(
        "recover", help="Recover redacted omitted output from a previous `ontograph run` handle"
    )
    p_rec.add_argument("handle")
    p_rec.add_argument("--workspace", default=".")
    p_rec.add_argument("--cache-dir", default=None)
    p_rec.add_argument("--session", default="")
    p_rec.add_argument("--lines", default=None, help="Line range START:END (1-based)")
    p_rec.add_argument("--search", default=None, help="Search term in stored redacted output")
    p_rec.add_argument("--group", type=int, default=None, help="Omitted diagnostic group ID")
    p_rec.add_argument("--max-bytes", type=int, default=4096)
    p_rec.add_argument("--json", action="store_true")
    p_rec.set_defaults(func=_cmd_recover)

    p_roi = sub.add_parser("roi", help="Show observed local telemetry and approximate token counts")
    p_roi.add_argument("--workspace", default=".")
    p_roi.add_argument("--cache-dir", default=None)
    p_roi.add_argument("--json", action="store_true")
    p_roi.set_defaults(func=_cmd_roi)

    p_hook = sub.add_parser(
        "hook", help="Process a coding-agent post-tool hook JSON payload from stdin"
    )
    p_hook.add_argument(
        "--client",
        choices=("opencode", "claude-code", "devin"),
        required=True,
        help="Host client hook protocol",
    )
    p_hook.add_argument("--max-bytes", type=int, default=4096)
    p_hook.set_defaults(func=_cmd_hook)

    p_st = sub.add_parser(
        "status", help="Show setup, live connection, and workspace indexing status"
    )
    p_st.add_argument("--workspace", default=".")
    p_st.add_argument("--cache-dir", default=None)
    p_st.add_argument("--plain-text", action="store_true")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=_cmd_status)
    return parser


def _cmd_setup_gnn(args: argparse.Namespace) -> int:
    from ontograph.runtime_manager import setup_gnn_model

    res = setup_gnn_model(
        source_dir=str(args.source) if args.source else None,
        models_root=Path(args.models_root) if args.models_root else None,
        online=bool(args.online),
        dry_run=bool(args.dry_run),
        verify_only=bool(args.verify_only),
    )
    lines = [
        f"Compact GNN provisioning: {'OK' if res.get('ok') else 'FAILED'}"
        + (" [dry-run]" if res.get("dry_run") else ""),
    ]
    if res.get("target"):
        lines.append(f"Target: {res['target']}")
    if res.get("message"):
        lines.append(str(res["message"]))
    if res.get("error"):
        lines.append(f"Error: {res['error']}")
    _emit(res, as_json=bool(args.json), human_text="\n".join(lines))
    return 0 if res.get("ok") else (2 if res.get("blocked") else 1)


def _cmd_setup_semantic(args: argparse.Namespace) -> int:
    from ontograph.retrieval.semantic_onnx import install_semantic_model

    res = install_semantic_model(
        args.model,
        source_dir=Path(args.source) if getattr(args, "source", None) else None,
        target_dir=Path(args.dir) if args.dir else None,
        dry_run=bool(args.dry_run),
        verify_only=bool(args.verify_only),
    )
    lines = [
        f"Semantic ONNX model: {res.get('model')} ({res.get('license', '')})",
        f"Target dir: {res.get('target_dir')}",
        f"Status: {'OK' if res.get('ok') else 'INCOMPLETE'}"
        + (" [dry-run]" if res.get("dry_run") else ""),
        f"Runtime: onnxruntime={res.get('onnxruntime_installed')} "
        f"tokenizers={res.get('tokenizers_installed')}",
    ]
    if not res.get("onnxruntime_installed"):
        lines.append("Install runtime extra: `pip install 'ontograph-mcp[semantic]'`")
    _emit(res, as_json=bool(args.json), human_text="\n".join(lines))
    return 0 if res.get("ok") else 1


def _cmd_map(args: argparse.Namespace) -> int:
    from ontograph.intelligence.v2_tools import render_repo_map_markdown
    from ontograph.snapshots import pin_snapshot

    ws = Path(args.workspace)
    cdir = Path(args.cache_dir) if args.cache_dir else None
    snap = pin_snapshot(ws, cache_dir=cdir)
    try:
        md = render_repo_map_markdown(snap, max_files=int(args.max_files))
    finally:
        snap.close()
    _emit(
        {"ok": True, "workspace": str(ws), "markdown": md},
        as_json=bool(args.json),
        human_text=md,
    )
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    from ontograph.intelligence.v2_tools import analyze_git_diff_impact
    from ontograph.snapshots import pin_snapshot

    ws = Path(args.workspace)
    cdir = Path(args.cache_dir) if args.cache_dir else None
    snap = pin_snapshot(ws, cache_dir=cdir)
    try:
        md, avoided = analyze_git_diff_impact(ws.resolve(), snap, base=str(args.base))
    finally:
        snap.close()
    _emit(
        {"ok": True, "base": str(args.base), "avoided_bytes": avoided, "markdown": md},
        as_json=bool(args.json),
        human_text=md,
    )
    return 0


def _cmd_skeleton(args: argparse.Namespace) -> int:
    from ontograph.intelligence.v2_tools import build_file_skeleton
    from ontograph.snapshots import pin_snapshot

    ws = Path(args.workspace)
    cdir = Path(args.cache_dir) if args.cache_dir else None
    snap = pin_snapshot(ws, cache_dir=cdir)
    try:
        md, avoided = build_file_skeleton(snap, list(args.files))
    finally:
        snap.close()
    _emit(
        {"ok": True, "files": list(args.files), "avoided_bytes": avoided, "markdown": md},
        as_json=bool(args.json),
        human_text=md,
    )
    return 0


def _cmd_compress(args: argparse.Namespace) -> int:
    from ontograph.intelligence.terminal import READ_CHUNK_BYTES, StreamingTerminalCompressor

    comp = StreamingTerminalCompressor(
        max_bytes=int(args.max_bytes), force_compress=True, capture_recovery=False
    )
    if args.file:
        with Path(args.file).open("rb") as fh:
            while chunk := fh.read(READ_CHUNK_BYTES):
                comp.feed(chunk, stream="stdout")
    else:
        src = getattr(sys.stdin, "buffer", None)
        if src is not None:
            while chunk := src.read(READ_CHUNK_BYTES):
                comp.feed(chunk, stream="stdout")
        else:
            comp.feed_text(sys.stdin.read(), stream="stdout")
    res = comp.finish()
    stats = {
        "raw_bytes": res.raw_bytes,
        "compressed_bytes": res.compressed_bytes,
        "reduction_pct": int(round(res.reduction_pct)),
        "lines_in": res.lines_in,
        "lines_out": res.lines_out,
        "redacted_count": res.redacted_count,
        "omitted_groups": res.omitted_groups,
    }
    _emit(
        {"ok": True, "stats": stats, "markdown": res.markdown},
        as_json=bool(args.json),
        human_text=res.markdown,
    )
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    import io

    from ontograph.intelligence.terminal import run_wrapped_command

    buf_out = io.BytesIO() if args.json else None
    buf_err = io.BytesIO() if args.json else None
    rc, meta = run_wrapped_command(
        list(args.cmd),
        workspace=args.workspace,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        max_bytes=int(args.max_bytes),
        raw_passthrough=bool(args.raw),
        force_compress=bool(args.force_compress),
        session_id=str(args.session or ""),
        stdout_io=buf_out,
        stderr_io=buf_err,
    )
    if args.json:
        if buf_out is not None and "markdown" not in meta:
            meta["output"] = buf_out.getvalue().decode("utf-8", "replace")
        if buf_err is not None and buf_err.tell() > 0:
            meta["stderr"] = buf_err.getvalue().decode("utf-8", "replace")
        print(json.dumps(meta, indent=2, default=str))
    return rc


def _cmd_recover(args: argparse.Namespace) -> int:
    from ontograph.config import default_workspace_cache_dir, workspace_id_for
    from ontograph.intelligence.terminal import TerminalRecoveryStore
    from ontograph.workspace import WorkspaceJail

    ws_root = WorkspaceJail(args.workspace).root
    cdir = Path(args.cache_dir) if args.cache_dir else default_workspace_cache_dir(ws_root)
    ls: int | None = None
    le: int | None = None
    if args.lines:
        try:
            parts = str(args.lines).split(":", 1)
            ls = int(parts[0])
            le = int(parts[1]) if len(parts) == 2 and parts[1] else ls + 79
        except ValueError:
            err = {"ok": False, "status": "INVALID_ARGS", "error": "invalid --lines START:END"}
            _emit(err, as_json=bool(args.json), human_text="error: invalid --lines START:END")
            return 2
    res = TerminalRecoveryStore(cdir).recover(
        args.handle,
        workspace_id=workspace_id_for(ws_root),
        session_id=str(args.session or ""),
        line_start=ls,
        line_end=le,
        search=args.search,
        group_index=args.group,
        max_bytes=int(args.max_bytes),
    )
    human = str(res.get("markdown") or f"error: {res.get('status')} ({res.get('error')})")
    _emit(res, as_json=bool(args.json), human_text=human)
    return 0 if res.get("ok") else 1


def _cmd_roi(args: argparse.Namespace) -> int:
    from ontograph.config import default_workspace_cache_dir
    from ontograph.mcp.roi import WorkspaceROILedger, format_roi_markdown

    ws = Path(args.workspace).resolve()
    cdir = Path(args.cache_dir) if args.cache_dir else default_workspace_cache_dir(ws)
    snap = WorkspaceROILedger(cdir).snapshot()
    md = format_roi_markdown(snap)
    _emit(snap.to_dict(), as_json=bool(args.json), human_text=md)
    return 0


def _cmd_hook(args: argparse.Namespace) -> int:
    from ontograph.intelligence.adapters import MAX_HOOK_STDIN_BYTES, handle_hook_stdin

    src = getattr(sys.stdin, "buffer", None)
    if src is not None:
        raw_b = src.read(MAX_HOOK_STDIN_BYTES + 1)
        if len(raw_b) > MAX_HOOK_STDIN_BYTES:
            raw_b = raw_b[:MAX_HOOK_STDIN_BYTES]
        raw_text = raw_b.decode("utf-8", errors="replace")
    else:
        raw_text = sys.stdin.read(MAX_HOOK_STDIN_BYTES)
    out = handle_hook_stdin(str(args.client), raw_text, max_bytes=int(args.max_bytes))
    sys.stdout.write(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from ontograph.setup_ux import build_status_report

    ws = Path(args.workspace)
    cdir = Path(args.cache_dir) if args.cache_dir else None
    payload, human = build_status_report(
        ws, cache_dir=cdir, plain_text=bool(getattr(args, "plain_text", False))
    )
    _emit(payload, as_json=bool(args.json), human_text=human)
    return 0 if payload["ok"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OntoGraphError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
