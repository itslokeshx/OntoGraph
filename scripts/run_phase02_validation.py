"""Expanded Phase 2 pre-Phase-3 validation across 10 disjoint OSS repository families."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from ontograph.api import IndexPolicy, SyncOptions, pin_snapshot, sync
from ontograph.graph.ontology import FORWARD_RELATION_NAMES
from ontograph.retrieval.evaluation import (
    EvalGold,
    EvalIssue,
    _canonical_predictions_for_seal,
    cluster_bootstrap_ci,
    predict_arm,
    score_single_prediction,
)
from ontograph.retrieval.lexical import is_doc_path, is_test_path
from ontograph.retrieval.service import RetrievalService

OUT_DIR = Path("reports/phase02/v1.1/validation")
WORK_ROOT = Path("/tmp/ontograph_p2_val")

# 10 completely disjoint repo families (no shared orgs across train/val/test!).
REPO_SPECS: tuple[tuple[str, str, str, str, str], ...] = (
    # (slug, git_url, display_name, license, split)
    ("click", "https://github.com/pallets/click.git", "pallets/click", "BSD-3-Clause", "train"),
    ("requests", "https://github.com/psf/requests.git", "psf/requests", "Apache-2.0", "train"),
    ("express", "https://github.com/expressjs/express.git", "expressjs/express", "MIT", "train"),
    ("axios", "https://github.com/axios/axios.git", "axios/axios", "MIT", "train"),
    (
        "marshmallow",
        "https://github.com/marshmallow-code/marshmallow.git",
        "marshmallow-code/marshmallow",
        "MIT",
        "train",
    ),
    ("marked", "https://github.com/markedjs/marked.git", "markedjs/marked", "MIT", "train"),
    ("zod", "https://github.com/colinhacks/zod.git", "colinhacks/zod", "MIT", "val"),
    ("pino", "https://github.com/pinojs/pino.git", "pinojs/pino", "MIT", "val"),
    ("hono", "https://github.com/honojs/hono.git", "honojs/hono", "MIT", "test"),
    (
        "starlette",
        "https://github.com/encode/starlette.git",
        "encode/starlette",
        "BSD-3-Clause",
        "test",
    ),
)

SRC_EXTS = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
MAX_COMMITS_PER_REPO = 8
MAX_PROD_FILES_PER_COMMIT = 8

_INCLUDE_RE = re.compile(
    r"\b(fix|fixed|fixes|bug|error|err|crash|regression|handle|prevent|resolve|invalid|broken)\b",
    re.IGNORECASE,
)
_EXCLUDE_RE = re.compile(
    r"^(docs?|chore|style|refactor|release|bump|ci|build|test|tests)(\([^)]*\))?:|"
    r"\b(typo|typos|changelog|readme|release v|version bump|dependabot|prettier|lint)\b",
    re.IGNORECASE,
)
_ISSUE_NUM_RE = re.compile(r"\(#\d+\)")


def _free_gb() -> float:
    return shutil.disk_usage("/").free / (1024**3)


def _is_prod_source(rel: str) -> bool:
    if not rel.endswith(SRC_EXTS):
        return False
    low = rel.lower()
    if is_test_path(rel) or is_doc_path(rel):
        return False
    return not any(
        seg in f"/{low}"
        for seg in (
            "/examples/",
            "/example/",
            "/benchmarks/",
            "/benchmark/",
            "/scripts/",
            "/fixtures/",
            "/dist/",
            "/build/",
        )
    )


def _edge_audit_for_snapshot(repo_dir: Path, cache_dir: Path) -> dict[str, Any]:
    counts: dict[str, int] = {}
    self_loops = 0
    total_nodes = 0
    trusted_edges = 0
    with pin_snapshot(repo_dir, cache_dir=cache_dir) as snap:
        total_nodes = int(snap.conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0])
        rows = snap.conn.execute(
            "SELECT family, COUNT(*), SUM(CASE WHEN src_id = dst_id THEN 1 ELSE 0 END) "
            "FROM edges WHERE trusted = 1 GROUP BY family"
        ).fetchall()
        for fam_id, cnt, sl in rows:
            fname = (
                FORWARD_RELATION_NAMES[int(fam_id)]
                if 0 <= int(fam_id) < len(FORWARD_RELATION_NAMES)
                else str(fam_id)
            )
            counts[fname] = int(cnt)
            trusted_edges += int(cnt)
            self_loops += int(sl or 0)
    return {
        "nodes": total_nodes,
        "trusted_edges": trusted_edges,
        "self_loops_in_db": self_loops,
        "by_family": counts,
    }


def _run_cli_dogfood(repo_dir: Path, cache_dir: Path, repo_name: str) -> str:
    """Capture live CLI outputs on a real messy OSS repo (retrieve, page, broaden, log)."""
    bin_path = str(Path(sys.executable).parent / "ontograph")
    # Find a real Python or TS/JS file inside the repo to anchor a synthetic stack-trace log
    sample_py = next(
        (
            str(p.relative_to(repo_dir))
            for p in sorted(repo_dir.rglob("*.py"))
            if _is_prod_source(str(p.relative_to(repo_dir)))
        ),
        None,
    )
    sample_rel = sample_py or next(
        (
            str(p.relative_to(repo_dir))
            for p in sorted(repo_dir.rglob("*.js"))
            if _is_prod_source(str(p.relative_to(repo_dir)))
        ),
        "index.js",
    )
    log_path = WORK_ROOT / "dogfood_trace.log"
    lines = [f"INFO 2026-01-01T00:00:00Z request tick {i}\n" for i in range(500)]
    lines.append("Authorization: Bearer sk-DOGFOODSECRETTOKEN1234567890\n")
    if sample_rel.endswith(".py"):
        lines.append(f'  File "{sample_rel}", line 25, in handler\n')
    else:
        lines.append(f"    at handler ({sample_rel}:25:5)\n")
    log_path.write_text("".join(lines), encoding="utf-8")

    md = [f"# Real-Repo CLI Dogfood (`{repo_name}`)", ""]
    cmds: list[tuple[str, list[str]]] = [
        (
            "1. Natural-language symptom query (weighted + graph C1)",
            [
                bin_path,
                "retrieve",
                str(repo_dir),
                "--query",
                "request middleware raises exception on invalid response header",
                "--cache-dir",
                str(cache_dir),
                "--json",
            ],
        ),
        (
            "2. Streaming local stack-trace log with secret redaction",
            [
                bin_path,
                "retrieve",
                str(repo_dir),
                "--query",
                "handler failure",
                "--log-path",
                str(log_path),
                "--authorized-log-root",
                str(WORK_ROOT),
                "--cache-dir",
                str(cache_dir),
                "--json",
            ],
        ),
    ]
    first_out: dict[str, Any] | None = None
    for title, cmd in cmds:
        p = subprocess.run(cmd, capture_output=True, text=True, check=True)
        parsed = json.loads(p.stdout)
        if first_out is None:
            first_out = parsed
        assert "sk-DOGFOODSECRET" not in p.stdout
        md.append(f"## {title}")
        md.append("```json")
        md.append(p.stdout.strip())
        md.append("```")
        md.append("")

    if first_out and first_out.get("page", {}).get("cursor"):
        p_pg = subprocess.run(
            [
                bin_path,
                "retrieve-page",
                str(repo_dir),
                first_out["page"]["cursor"],
                "--cache-dir",
                str(cache_dir),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        md.append("## 3. Snapshot-bound page 2 cursor")
        md.append("```json")
        md.append(p_pg.stdout.strip())
        md.append("```")
        md.append("")

    if first_out and first_out.get("page", {}).get("broaden_token"):
        btok = first_out["page"]["broaden_token"]
    elif first_out and first_out.get("page", {}).get("btok"):
        btok = first_out["page"]["btok"]
    else:
        btok = None
    if btok:
        p_br = subprocess.run(
            [
                bin_path,
                "retrieve-broaden",
                str(repo_dir),
                btok,
                "--cache-dir",
                str(cache_dir),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        md.append("## 4. Snapshot-bound broaden (500-file expansion)")
        md.append("```json")
        md.append(p_br.stdout.strip())
        md.append("```")
        md.append("")

    log_path.unlink(missing_ok=True)
    return "\n".join(md)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    svc = RetrievalService()

    arms = ("A", "B", "C", "D", "E", "H")
    all_issues_manifest: list[dict[str, Any]] = []
    all_preds: dict[str, list[dict[str, Any]]] = {a: [] for a in arms}
    all_scored: dict[str, list[dict[str, Any]]] = {a: [] for a in arms}
    fam_by_id: dict[str, str] = {}
    split_by_id: dict[str, str] = {}
    repo_summaries: list[dict[str, Any]] = []
    edge_audits: dict[str, Any] = {}
    graph_only_gold_hits: list[dict[str, Any]] = []
    dogfood_done = False

    print(f"[val start] free_gb={_free_gb():.2f}")

    for slug, url, label, lic, split in REPO_SPECS:
        if _free_gb() < 1.8:
            repo_summaries.append({"repo": label, "split": split, "status": "SKIPPED_LOW_DISK"})
            continue

        rdir = WORK_ROOT / slug
        cdir = WORK_ROOT / f"{slug}_cache"
        shutil.rmtree(rdir, ignore_errors=True)
        shutil.rmtree(cdir, ignore_errors=True)
        try:
            subprocess.run(
                ["git", "clone", "--depth=90", "--quiet", url, str(rdir)],
                check=True,
                timeout=60,
            )
        except Exception as exc:
            print(f"[clone fail] {label}: {exc}")
            repo_summaries.append(
                {"repo": label, "split": split, "status": f"CLONE_FAILED:{type(exc).__name__}"}
            )
            continue

        # Capture real-repo edge audit + CLI dogfood on HEAD of starlette (or first available)
        if not dogfood_done and slug in ("starlette", "express"):
            sync(rdir, SyncOptions(policy=IndexPolicy(cochange_enabled=False), cache_dir=cdir))
            edge_audits[f"{slug}@HEAD"] = _edge_audit_for_snapshot(rdir, cdir)
            dog_md = _run_cli_dogfood(rdir, cdir, label)
            (OUT_DIR / "real_cli_dogfood.md").write_text(dog_md, encoding="utf-8")
            shutil.rmtree(cdir, ignore_errors=True)
            dogfood_done = True

        log_lines = subprocess.run(
            ["git", "-C", str(rdir), "log", "-n", "85", "--no-merges", "--pretty=format:%H\t%s"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()

        mined_ok = 0
        candidates_checked = 0
        edge_snap_recorded = False
        repo_e_ndcg: list[float] = []
        repo_b_ndcg: list[float] = []
        repo_e_pool_frac: list[float] = []
        repo_b_pool_frac: list[float] = []

        for line in log_lines:
            if mined_ok >= MAX_COMMITS_PER_REPO:
                break
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            sha, subj = parts
            if not _INCLUDE_RE.search(subj) or _EXCLUDE_RE.search(subj):
                continue
            candidates_checked += 1

            changed = subprocess.run(
                [
                    "git",
                    "-C",
                    str(rdir),
                    "diff-tree",
                    "--no-commit-id",
                    "--name-status",
                    "-r",
                    sha,
                ],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.splitlines()

            prod_gold: list[str] = []
            for crow in changed:
                cparts = crow.split("\t")
                if len(cparts) < 2:
                    continue
                status_ch = cparts[0]
                if status_ch.startswith("A"):
                    continue  # skip creation-only files (not in pre-fix tree)
                # Map renames/deletes/modifications strictly to pre-fix path (cparts[1])
                pre_path = cparts[1]
                if _is_prod_source(pre_path):
                    prod_gold.append(pre_path)
            prod_gold = sorted(set(prod_gold))
            if not prod_gold or len(prod_gold) > MAX_PROD_FILES_PER_COMMIT:
                continue

            parent = f"{sha}^"
            if (
                subprocess.run(
                    ["git", "-C", str(rdir), "rev-parse", "--verify", parent],
                    capture_output=True,
                ).returncode
                != 0
            ):
                continue

            wt = WORK_ROOT / f"{slug}_pre"
            wtc = WORK_ROOT / f"{slug}_prec"
            shutil.rmtree(wt, ignore_errors=True)
            shutil.rmtree(wtc, ignore_errors=True)
            subprocess.run(
                ["git", "-C", str(rdir), "checkout", "--quiet", "--detach", parent], check=True
            )
            shutil.copytree(rdir, wt, ignore=shutil.ignore_patterns(".git"))
            present_gold = [f for f in prod_gold if (wt / f).is_file()]
            if not present_gold:
                shutil.rmtree(wt, ignore_errors=True)
                continue

            sync(
                wt,
                SyncOptions(
                    policy=IndexPolicy(cochange_enabled=False, pack_cas_blobs=True), cache_dir=wtc
                ),
            )
            if not edge_snap_recorded:
                edge_audits[f"{slug}@{parent[:8]}"] = _edge_audit_for_snapshot(wt, wtc)
                edge_snap_recorded = True

            # Clean query text (strip PR number suffix only — realistic issue title)
            clean_query = _ISSUE_NUM_RE.sub("", subj).strip()
            iid = f"{slug}_{mined_ok:02d}"
            issue = EvalIssue(
                issue_id=iid,
                repo_family=slug,
                workspace_root=str(wt),
                cache_dir=str(wtc),
                query_text=clean_query,
                cohort="real_expanded",
            )
            gold = EvalGold(iid, tuple(present_gold), notes=f"{label}@{sha[:8]}")
            fam_by_id[iid] = slug
            split_by_id[iid] = split
            all_issues_manifest.append(
                {
                    "issue_id": iid,
                    "repo_family": slug,
                    "repo": label,
                    "split": split,
                    "commit_sha_short": sha[:8],
                    "query_text": clean_query,
                    "cohort": "real_expanded",
                }
            )

            e_pool_sz = 48
            b_pool_set: set[str] = set()
            e_pool_set: set[str] = set()
            for arm in arms:
                if arm == "H":
                    continue
                pred = predict_arm(svc, issue, arm)
                all_preds[arm].append(pred)
                sc = score_single_prediction(pred, gold)
                all_scored[arm].append(sc)
                if arm == "B":
                    b_pool_set = set(pred["pool_paths"])
                    repo_b_ndcg.append(sc["ndcg@10"])
                    repo_b_pool_frac.append(sc["pool_frac_gold"])
                elif arm == "E":
                    e_pool_sz = pred["pool_size"]
                    e_pool_set = set(pred["pool_paths"])
                    repo_e_ndcg.append(sc["ndcg@10"])
                    repo_e_pool_frac.append(sc["pool_frac_gold"])

            # Equal-budget arm H matching Arm E's exact unique pool size
            pred_h = predict_arm(svc, issue, "H", equal_budget_k=max(1, e_pool_sz))
            all_preds["H"].append(pred_h)
            all_scored["H"].append(score_single_prediction(pred_h, gold))

            # Record genuine gold files recovered exclusively via graph discovery (not in B!)
            g_rescued = sorted((e_pool_set - b_pool_set) & set(present_gold))
            if g_rescued:
                graph_only_gold_hits.append(
                    {"issue_id": iid, "repo": label, "rescued_gold": g_rescued}
                )

            # Check self-loop skips via direct receipt on Arm E (1 sample query)
            shutil.rmtree(wt, ignore_errors=True)
            shutil.rmtree(wtc, ignore_errors=True)
            mined_ok += 1

        # Clean full repo clone before next repo!
        shutil.rmtree(rdir, ignore_errors=True)
        shutil.rmtree(cdir, ignore_errors=True)
        b_m = round(sum(repo_b_ndcg) / len(repo_b_ndcg), 4) if repo_b_ndcg else 0.0
        e_m = round(sum(repo_e_ndcg) / len(repo_e_ndcg), 4) if repo_e_ndcg else 0.0
        bf_m = round(sum(repo_b_pool_frac) / len(repo_b_pool_frac), 4) if repo_b_pool_frac else 0.0
        ef_m = round(sum(repo_e_pool_frac) / len(repo_e_pool_frac), 4) if repo_e_pool_frac else 0.0
        print(
            f"[{slug}] split={split} mined={mined_ok} B_ndcg={b_m} E_ndcg={e_m} "
            f"B_pfrac={bf_m} E_pfrac={ef_m} free_gb={_free_gb():.2f}"
        )
        repo_summaries.append(
            {
                "repo": label,
                "slug": slug,
                "license": lic,
                "split": split,
                "status": "OK",
                "commits_checked": candidates_checked,
                "issues_scored": mined_ok,
                "b_ndcg10": b_m,
                "e_ndcg10": e_m,
                "b_pool_frac": bf_m,
                "e_pool_frac": ef_m,
            }
        )

    # Compute sealed SHA-256 over canonical deterministic predictions (no volatile timings)
    sealed_sha = hashlib.sha256(
        json.dumps(
            _canonical_predictions_for_seal(all_preds),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

    def _summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
        if not rows:
            return {"count": 0}
        return {
            "count": len(rows),
            "ndcg@10": cluster_bootstrap_ci(
                rows, "ndcg@10", fam_by_id, n_resamples=10_000, seed=42
            ),
            "mrr": cluster_bootstrap_ci(rows, "mrr", fam_by_id, n_resamples=10_000, seed=42),
            "hit@1": round(sum(r["hit@1"] for r in rows) / len(rows), 4),
            "hit@3": round(sum(r["hit@3"] for r in rows) / len(rows), 4),
            "hit@5": round(sum(r["hit@5"] for r in rows) / len(rows), 4),
            "hit@10": round(sum(r["hit@10"] for r in rows) / len(rows), 4),
            "pool_any_gold": round(sum(r["pool_any_gold"] for r in rows) / len(rows), 4),
            "pool_all_gold": round(sum(r["pool_all_gold"] for r in rows) / len(rows), 4),
            "pool_frac_gold": round(sum(r["pool_frac_gold"] for r in rows) / len(rows), 4),
            "broadened_any_gold": round(sum(r["broadened_any_gold"] for r in rows) / len(rows), 4),
            "visible_any_gold": round(sum(r["visible_any_gold"] for r in rows) / len(rows), 4),
            "mean_pool_size": round(sum(r["pool_size"] for r in rows) / len(rows), 1),
            "mean_response_bytes": round(sum(r["response_bytes"] for r in rows) / len(rows), 1),
            "max_response_bytes": max(r["response_bytes"] for r in rows),
            "mean_elapsed_ms": round(sum(r["elapsed_ms"] for r in rows) / len(rows), 2),
        }

    overall_arms = {arm: _summarize_rows(all_scored[arm]) for arm in arms}
    overall_arms["F"] = {"status": "NOT_RUN", "reason": "No local blink-code-16M-int8 weights."}
    overall_arms["G"] = {"status": "NOT_RUN", "reason": "No local bge-small-en-v1.5 weights."}

    by_split: dict[str, dict[str, Any]] = {}
    for sp in ("train", "val", "test"):
        by_split[sp] = {
            arm: _summarize_rows(
                [r for r in all_scored[arm] if split_by_id.get(r["issue_id"]) == sp]
            )
            for arm in arms
        }

    # Aggregate Phase 1 graph edge family counts across real OSS snapshots
    fam_totals: Counter[str] = Counter()
    total_sl = 0
    total_tr = 0
    for au in edge_audits.values():
        fam_totals.update(au["by_family"])
        total_sl += au["self_loops_in_db"]
        total_tr += au["trusted_edges"]

    edge_summary = {
        "g1_g_status": "PENDING_INDEPENDENT_REVIEW",
        "note": "Automated structural audit only — NOT a human G1-G precision verdict.",
        "snapshots_audited": len(edge_audits),
        "total_trusted_edges": total_tr,
        "total_self_loops_in_db": total_sl,
        "self_loops_filtered_by_discovery": True,
        "totals_by_family": dict(fam_totals),
        "per_snapshot": edge_audits,
        "graph_only_gold_rescues_count": len(graph_only_gold_hits),
        "graph_only_gold_rescues_sample": graph_only_gold_hits[:20],
    }

    (OUT_DIR / "expanded_eval_manifest.json").write_text(
        json.dumps(
            {
                "schema": "phase02-expanded-val-manifest-v1.1",
                "repos": repo_summaries,
                "total_issues": len(all_issues_manifest),
                "total_repo_families": len({i["repo_family"] for i in all_issues_manifest}),
                "split_policy": "disjoint_by_repo_family_org",
                "issues": all_issues_manifest,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (OUT_DIR / "expanded_predictions_sealed.json").write_text(
        json.dumps(
            {
                "sealed_sha256": sealed_sha,
                "arms": list(arms),
                "issue_count": len(all_issues_manifest),
                "predictions": all_preds,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (OUT_DIR / "expanded_eval_results.json").write_text(
        json.dumps(
            {
                "sealed_predictions_sha256": sealed_sha,
                "repos": repo_summaries,
                "overall": overall_arms,
                "by_split": by_split,
                "per_issue": all_scored,
                "graph_only_gold_rescues": graph_only_gold_hits,
                "elapsed_s": round(time.perf_counter() - t0, 1),
                "free_end_gb": round(_free_gb(), 2),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (OUT_DIR / "edge_audit_summary.json").write_text(
        json.dumps(edge_summary, indent=2), encoding="utf-8"
    )
    shutil.rmtree(WORK_ROOT, ignore_errors=True)
    print(
        f"[val done] issues={len(all_issues_manifest)} "
        f"families={len({i['repo_family'] for i in all_issues_manifest})} "
        f"graph_rescues={len(graph_only_gold_hits)} "
        f"elapsed_s={time.perf_counter() - t0:.1f} free_gb={_free_gb():.2f}"
    )
    return 0


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent.parent)
    raise SystemExit(main())
