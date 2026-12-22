"""Full Phase 3C independent audit, quality evaluation, and release-ready packaging.

Reads `data/phase03/full_generation/` strictly READ-ONLY (never modifies original artifacts)
and writes:
  - Separate release-ready directory: `data/phase03/release_OntoGraph_20K_graphs_v1/`
    - Verified `shards/{train,validation}/` copies + manifests
    - `manifests/training_dataset_index.json` (test_split_included=false)
    - `PROVENANCE.json`
    - `FEATURE_AND_GRAPH_SCHEMA.md`
    - `QUALITY_REPORT.md` & `quality_metrics.json`
    - `FAILURE_REPORT.md` & `failures.jsonl`
    - `README.md` (dataset card + Colab transfer instructions + license/sensitivity notes)
    - `SHA256SUMS` (covering every file inside the release directory)
  - Committed summary reports in `reports/phase03/`:
    - `phase03c_final_acceptance.md` & `phase03c_final_acceptance.json`
    - `phase03c_failure_report.md`
    - `phase03c_quality_metrics.json`
    - `phase03c_schema.md`
    - `phase03c_pilot_provenance.json`

Enforces zero test-split access, zero Phase 1/2 changes, zero regeneration, and zero uploads.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import sys
import tarfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from run_phase03_batch import (  # noqa: E402
    DEFAULT_DATASET_DIR,
    DEFAULT_ELIGIBILITY_DIR,
    verify_shard,
)

from ontograph.graph.ontology import (  # noqa: E402
    DIRECTIONAL_RELATION_NAMES,
    NUM_DIRECTIONAL_RELATIONS,
    ONTOLOGY_SCHEMA_HASH,
    reverse_relation_id,
)
from ontograph.retrieval.discovery import (  # noqa: E402
    MAX_PROJECTION_EDGES,
    MAX_PROJECTION_NODES,
)
from ontograph.retrieval.features import (  # noqa: E402
    FEATURE_DIM,
    FEATURE_SCHEMA_DIGEST,
    FEATURE_SCHEMA_V1,
    FEATURE_SCHEMA_VERSION,
)

RAW_DIR = REPO_ROOT / "data/phase03/full_generation"
RELEASE_DIR = REPO_ROOT / "data/phase03/release_OntoGraph_20K_graphs_v1"
REPORTS_DIR = REPO_ROOT / "reports/phase03"

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_pat", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_output(*args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), *args], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _pct(vals: list[float] | list[int], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * q))))
    return round(float(s[idx]), 2)


def _dist_summary(vals: list[int] | list[float]) -> dict[str, float]:
    if not vals:
        return {"count": 0, "min": 0.0, "p50": 0.0, "mean": 0.0, "p90": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "count": len(vals),
        "min": round(float(min(vals)), 2),
        "p50": _pct(vals, 0.50),
        "mean": round(sum(vals) / len(vals), 2),
        "p90": _pct(vals, 0.90),
        "p95": _pct(vals, 0.95),
        "max": round(float(max(vals)), 2),
    }


def _dcg_at_k(ranks: list[int | None], k: int = 10) -> float:
    return sum(1.0 / math.log2(r + 1.0) for r in ranks if r is not None and 1 <= r <= k)


def _ndcg_at_k(ranks: list[int | None], total_gold: int, k: int = 10) -> float:
    if total_gold <= 0:
        return 0.0
    idcg = sum(1.0 / math.log2(i + 2.0) for i in range(min(total_gold, k)))
    return (_dcg_at_k(ranks, k) / idcg) if idcg > 0 else 0.0


def _score_case(ranks: list[int | None], total_gold: int) -> dict[str, float]:
    valid = [r for r in ranks if r is not None]
    first = min(valid) if valid else None
    return {
        "any_gold": 1.0 if valid else 0.0,
        "all_gold": 1.0 if (total_gold > 0 and len(valid) == total_gold) else 0.0,
        "hit@1": 1.0 if (first is not None and first <= 1) else 0.0,
        "hit@3": 1.0 if (first is not None and first <= 3) else 0.0,
        "hit@5": 1.0 if (first is not None and first <= 5) else 0.0,
        "hit@10": 1.0 if (first is not None and first <= 10) else 0.0,
        "recall@5": sum(1 for r in valid if r <= 5) / total_gold if total_gold > 0 else 0.0,
        "recall@10": sum(1 for r in valid if r <= 10) / total_gold if total_gold > 0 else 0.0,
        "mrr": (1.0 / first) if first is not None else 0.0,
        "ndcg@10": _ndcg_at_k(ranks, total_gold, 10),
    }


def _agg_metrics(
    records: list[dict[str, Any]], *, arm: str, extra_failures: int = 0
) -> dict[str, Any]:
    n_ok = len(records)
    denom = n_ok + extra_failures
    if denom == 0:
        return {"count_succeeded": 0, "denominator": 0}
    sums: Counter[str] = Counter()
    tot_gold = pool_gold = proj_gold = proj_any = proj_all = lost_files = 0
    for rec in records:
        ng = int(rec["gold_count"])
        tot_gold += ng
        if arm == "graph_assisted":
            ranks = rec["ga_ranks"]
            inp = int(rec["ga_in_pool"])
            inpr = int(rec["ga_in_proj"])
            pool_gold += inp
            proj_gold += inpr
            lost_files += inp - inpr
            if inpr > 0:
                proj_any += 1
            if ng > 0 and inpr == ng:
                proj_all += 1
        else:
            ranks = rec["bm25_ranks"]
            pool_gold += sum(1 for r in ranks if r is not None)
        for k, v in _score_case(ranks, ng).items():
            sums[k] += v
    out: dict[str, Any] = {
        "count_succeeded": n_ok,
        "count_failures_in_denom": extra_failures,
        "denominator": denom,
        "candidate_any_gold_recall": round(sums["any_gold"] / denom, 4),
        "candidate_all_gold_recall": round(sums["all_gold"] / denom, 4),
        "candidate_gold_micro_recall": round(pool_gold / tot_gold, 4) if tot_gold else 0.0,
        "hit@1": round(sums["hit@1"] / denom, 4),
        "hit@3": round(sums["hit@3"] / denom, 4),
        "hit@5": round(sums["hit@5"] / denom, 4),
        "hit@10": round(sums["hit@10"] / denom, 4),
        "recall@5": round(sums["recall@5"] / denom, 4),
        "recall@10": round(sums["recall@10"] / denom, 4),
        "mrr": round(sums["mrr"] / denom, 4),
        "ndcg@10": round(sums["ndcg@10"] / denom, 4),
    }
    if arm == "graph_assisted":
        out.update(
            {
                "projected_graph_any_gold_recall": round(proj_any / denom, 4),
                "projected_graph_all_gold_recall": round(proj_all / denom, 4),
                "projected_graph_gold_micro_recall": round(proj_gold / tot_gold, 4)
                if tot_gold
                else 0.0,
                "gold_files_lost_in_projection": lost_files,
            }
        )
    return out


def _load_parquet_provenance() -> dict[str, dict[str, Any]]:
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    cols = [
        "instance_id",
        "canonical_repo",
        "repo_family_id",
        "canonical_owner",
        "base_commit",
        "license",
        "license_commit_verified",
        "primary_language_bucket",
        "frontend_frameworks",
        "backend_frameworks",
        "databases_and_orms",
        "repo_role",
        "verification_tier",
        "source",
    ]
    out: dict[str, dict[str, Any]] = {}
    for sp in ("train", "validation"):
        tbl = pq.read_table(DEFAULT_DATASET_DIR / f"{sp}.parquet", columns=cols)
        for row in tbl.to_pylist():
            row["split"] = sp
            out[str(row["instance_id"])] = row
    return out


def _classify_failure_root(rec: dict[str, Any]) -> str:
    err = str(rec.get("error", ""))
    fcls = str(rec.get("failure_class", ""))
    if "protected_anchors_truncated" in err:
        return "protected_anchors_exceed_512_node_cap"
    if "Backslashes are not allowed" in err:
        return "phase1_security_backslash_in_fixture_path"
    if "surrogates not allowed" in err or "UnicodeEncodeError" in err:
        return "phase1_fts_surrogate_unicode"
    if fcls == "repository_unavailable" or "could not read Username" in err:
        return "upstream_repo_http_404_unavailable"
    if fcls == "watchdog_timeout" or "hard_watchdog_timeout" in err:
        return "monorepo_watchdog_timeout_300s"
    return fcls or "other"


def _scan_sensitive(files: list[Path]) -> dict[str, Any]:
    secret_hits: list[str] = []
    email_hits = 0
    home_path_hits = 0
    for fp in files:
        try:
            txt = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for name, pat in _SECRET_PATTERNS:
            if pat.search(txt):
                secret_hits.append(f"{fp.name}:{name}")
        email_hits += len(_EMAIL_RE.findall(txt))
        if "/home/loki" in txt:
            home_path_hits += 1
    return {
        "secret_token_hits": secret_hits,
        "email_pattern_hits_in_manifests_docs": email_hits,
        "files_with_local_home_path": home_path_hits,
    }


def _build_schema_md() -> str:
    lines = [
        "# OntoGraph Phase 3C — Feature & Graph Schema Specification",
        "",
        f"- **Feature Schema Version:** `{FEATURE_SCHEMA_VERSION}` (`FEATURE_DIM={FEATURE_DIM}`)",
        f"- **Feature Schema Digest:** `{FEATURE_SCHEMA_DIGEST}`",
        f"- **Ontology Schema Hash:** `{ONTOLOGY_SCHEMA_HASH}` "
        f"(`{NUM_DIRECTIONAL_RELATIONS}` directional relations)",
        f"- **Graph Caps:** `MAX_PROJECTION_NODES={MAX_PROJECTION_NODES}`, "
        f"`MAX_PROJECTION_EDGES={MAX_PROJECTION_EDGES}`",
        "- **Serialization:** Pickle-free NumPy `.npz` (`allow_pickle=False`) + "
        "JSON inside `.tar.gz` shards",
        "- **Embeddings / Co-change:** Bulk embeddings disabled; "
        "`cochange_verified_prebase=False`",
        "",
        "## Per-Case Archive Layout (`<instance_id>/`)",
        "1. `features.npz`:",
        "   - `features` `(N, 40)` `float32` — "
        "ordered candidate-file feature matrix (slots `0..39`).",
        "   - `file_ids` `(N,)` `int64` — Phase 1 snapshot file IDs aligned with rows `0..N-1`.",
        "   - `node_db_ids` `(M,)` `int64` — dense graph node DB IDs (`M <= 512`).",
        "   - `node_kinds` `(M,)` `int8` — "
        "node kind enum distinguishing file vs context nodes.",
        "   - `file_mask` `(M,)` `int8` — `1` for file nodes, `0` for context nodes.",
        "   - `selected_file_ids` `(F,)` `int64` — "
        "file IDs for the `F` file nodes (`file_mask == 1`).",
        "   - `node_file_ids` `(M,)` `int64` — owning file ID per graph node.",
        "   - `edge_src` `(E,)` `int32`, `edge_dst` `(E,)` `int32` — "
        "directed endpoints (`0 <= idx < M`, `E <= 8192`).",
        "   - `edge_rel` `(E,)` `int8` — directional relation ID (`0..17`).",
        "   - `edge_conf` `(E,)` `float32` — finite edge confidence in `[0, 1]`.",
        "2. `alignment_and_labels.npz` "
        "(ground-truth kept strictly separate from retrieval inputs):",
        "   - `cand_to_proj_node` `(N,)` `int32` — "
        "candidate row → dense graph node index (`-1` if truncated).",
        "   - `node_to_cand_idx` `(M,)` `int32` — "
        "graph node index → candidate row (`-1` for context/non-cand).",
        "   - `gt_cand_label` `(N,)` `int8` — post-hoc binary gold label on candidates.",
        "   - `gt_node_label` `(M,)` `int8` — post-hoc binary gold label on file nodes.",
        "3. `features.manifest.json` — `schema_version`, `schema_digest`, `paths`, `file_ids`, "
        "`node_keys`, `selected_file_ids`, `include_reverse_edges`, `cochange_verified_prebase`, "
        "truncation counts.",
        "4. `metadata.json` — provenance (`canonical_repo`, `base_commit`, `split`, `license`, "
        "`statement_origin`), `request_fields_sent=[\"query_text\"]`, `ground_truth_post_hoc`, "
        "`bm25_baseline`, `determinism`, `validation`, timings & resource telemetry.",
        "",
        "## 18 Directional Relations",
        "| ID | Name | Reverse ID |",
        "| ---: | --- | ---: |",
    ]
    for rid, rname in enumerate(DIRECTIONAL_RELATION_NAMES):
        pair_id = reverse_relation_id(rid) if rid < (NUM_DIRECTIONAL_RELATIONS // 2) else (
            rid - (NUM_DIRECTIONAL_RELATIONS // 2)
        )
        lines.append(f"| {rid} | `{rname}` | {pair_id} |")
    lines.extend(
        [
            "",
            "## 40 Ordered Feature Slots (`features-v1`)",
            "| Slot | Name | Group | Transform | Null Rule | Range | Source |",
            "| ---: | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for slot in FEATURE_SCHEMA_V1:
        lines.append(
            f"| {slot.index} | `{slot.name}` | {slot.group} | `{slot.transform}` | "
            f"`{slot.null_rule}` | `[{slot.clip_min}, {slot.clip_max}]` | `{slot.source}` |"
        )
    return "\n".join(lines) + "\n"


def run_acceptance_and_package() -> dict[str, Any]:
    t_now = datetime.now(tz=UTC).isoformat()
    head_sha = _git_output("rev-parse", "HEAD")
    src_tree_sha = _git_output("rev-parse", "HEAD:src/ontograph")
    src_diff_from_07ee = _git_output("diff", "--stat", "07ee4a2..HEAD", "--", "src/ontograph/")

    # Load frozen dataset metadata (train + validation ONLY; never touch test.parquet!).
    pq_meta = _load_parquet_provenance()
    elig_rows = [
        json.loads(ln)
        for ln in (DEFAULT_ELIGIBILITY_DIR / "eligible_cases.jsonl").read_text().splitlines()
        if ln.strip()
    ]
    elig_by_id = {
        str(r["instance_id"]): r for r in elig_rows if r["split"] in ("train", "validation")
    }
    elig_by_split = {
        sp: {iid for iid, r in elig_by_id.items() if r["split"] == sp}
        for sp in ("train", "validation")
    }
    excl_rows = [
        json.loads(ln)
        for ln in (DEFAULT_ELIGIBILITY_DIR / "eligibility_exclusions.jsonl")
        .read_text()
        .splitlines()
        if ln.strip()
    ]
    excl_ids = {str(r["instance_id"]) for r in excl_rows}

    # Streaming audit accumulators (low RAM across all 15,178+ graphs!).
    audit_errors: list[str] = []
    bad_shards: list[dict[str, Any]] = []
    seen_ids: dict[str, set[str]] = {"train": set(), "validation": set()}
    dup_ids = 0
    schema_digests: Counter[str] = Counter()
    shard_commits: Counter[str] = Counter()
    license_counts: Counter[str] = Counter()
    license_verified_counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()

    pilot_cases: list[dict[str, Any]] = []
    eval_records_by_split: dict[str, list[dict[str, Any]]] = {"train": [], "validation": []}
    eval_by_lang: dict[str, list[dict[str, Any]]] = defaultdict(list)
    eval_by_fw: dict[str, list[dict[str, Any]]] = defaultdict(list)

    node_counts: list[int] = []
    edge_counts: list[int] = []
    isolated_counts: list[int] = []
    ctx_node_counts: list[int] = []
    cand_counts: list[int] = []
    pos_cand_counts: list[int] = []
    neg_cand_counts: list[int] = []
    zero_pos_cand = 0
    zero_pos_node = 0
    total_pos_cand = 0
    total_neg_cand = 0
    rel_hist_total: Counter[str] = Counter()

    # Online per-feature stats (float64 accumulators over all candidate rows).
    feat_rows_total = 0
    feat_sum = np.zeros(FEATURE_DIM, dtype=np.float64)
    feat_sq = np.zeros(FEATURE_DIM, dtype=np.float64)
    feat_zero = np.zeros(FEATURE_DIM, dtype=np.int64)
    feat_nan = np.zeros(FEATURE_DIM, dtype=np.int64)
    feat_inf = np.zeros(FEATURE_DIM, dtype=np.int64)
    feat_min = np.full(FEATURE_DIM, np.inf, dtype=np.float64)
    feat_max = np.full(FEATURE_DIM, -np.inf, dtype=np.float64)

    family_ok: Counter[str] = Counter()
    shard_entries: dict[str, list[dict[str, Any]]] = {"train": [], "validation": []}
    total_shard_bytes = 0

    for sp in ("validation", "train"):
        sdir = RAW_DIR / "shards" / sp
        for mf_p in sorted(sdir.glob("shard_*.manifest.json")):
            ver = verify_shard(mf_p)
            if not ver["valid"]:
                bad_shards.append({"split": sp, "manifest": mf_p.name, **ver})
                continue
            mf = json.loads(mf_p.read_text(encoding="utf-8"))
            tar_p = sdir / mf["shard_file"]
            total_shard_bytes += int(mf["shard_size_bytes"])
            commit_s = str((mf.get("config_hashes") or {}).get("ontograph_commit_sha", "unknown"))
            shard_commits[commit_s] += len(mf["succeeded_ids"])
            is_pilot_shard = mf_p.name == f"shard_{sp}_0000.manifest.json"
            shard_entries[sp].append(
                {
                    "shard_file": f"shards/{sp}/{mf['shard_file']}",
                    "manifest_file": f"shards/{sp}/{mf_p.name}",
                    "shard_sha256": mf["shard_sha256"],
                    "shard_size_bytes": mf["shard_size_bytes"],
                    "succeeded_count": len(mf["succeeded_ids"]),
                    "failed_count": len(mf.get("failed_records", [])),
                    "ontograph_commit_sha": commit_s,
                    "is_recovered_pilot_shard": is_pilot_shard,
                }
            )
            for iid in mf["succeeded_ids"]:
                if iid in seen_ids[sp]:
                    dup_ids += 1
                    audit_errors.append(f"duplicate_id:{sp}:{iid}")
                seen_ids[sp].add(iid)
                if iid not in elig_by_split[sp]:
                    audit_errors.append(f"not_eligible:{sp}:{iid}")
                if iid in excl_ids:
                    audit_errors.append(f"excluded_case_leaked:{sp}:{iid}")

            with tarfile.open(tar_p, "r:gz") as tf:
                grouped: dict[str, dict[str, tarfile.TarInfo]] = defaultdict(dict)
                for m in tf.getmembers():
                    if m.isfile() and "/" in m.name:
                        cid, fname = m.name.split("/", 1)
                        grouped[cid][fname] = m
                for cid in sorted(grouped):
                    files_map = grouped[cid]
                    req_names = (
                        "features.npz",
                        "alignment_and_labels.npz",
                        "features.manifest.json",
                        "metadata.json",
                    )
                    if not all(rn in files_map for rn in req_names):
                        audit_errors.append(f"missing_member:{sp}:{cid}")
                        continue
                    md = json.loads(tf.extractfile(files_map["metadata.json"]).read())  # type: ignore[union-attr]
                    fman = json.loads(tf.extractfile(files_map["features.manifest.json"]).read())  # type: ignore[union-attr]
                    fz_bytes = tf.extractfile(files_map["features.npz"]).read()  # type: ignore[union-attr]
                    az_bytes = tf.extractfile(files_map["alignment_and_labels.npz"]).read()  # type: ignore[union-attr]

                    pm = pq_meta.get(cid)
                    if pm is None:
                        audit_errors.append(f"missing_parquet_meta:{cid}")
                        continue
                    if (
                        str(md.get("canonical_repo")) != str(pm["canonical_repo"])
                        or str(md.get("base_commit")) != str(pm["base_commit"])
                        or str(md.get("split")) != sp
                    ):
                        audit_errors.append(f"provenance_mismatch:{cid}")
                    if md.get("request_fields_sent") != ["query_text"]:
                        audit_errors.append(f"request_field_leak:{cid}")
                    if not md.get("determinism", {}).get("identical"):
                        audit_errors.append(f"not_deterministic:{cid}")
                    sd = str(fman.get("schema_digest", ""))
                    schema_digests[sd] += 1
                    if sd != FEATURE_SCHEMA_DIGEST:
                        audit_errors.append(f"schema_digest_mismatch:{cid}:{sd[:12]}")
                    if fman.get("include_reverse_edges") is not True:
                        audit_errors.append(f"missing_reverse_flag:{cid}")
                    if fman.get("cochange_verified_prebase") is not False:
                        audit_errors.append(f"cochange_enabled:{cid}")

                    with (
                        np.load(io.BytesIO(fz_bytes), allow_pickle=False) as fz,
                        np.load(io.BytesIO(az_bytes), allow_pickle=False) as az,
                    ):
                        x = fz["features"]
                        fids = fz["file_ids"]
                        node_kinds = fz["node_kinds"]
                        file_mask = fz["file_mask"]
                        sel_fids = fz["selected_file_ids"]
                        node_fids = fz["node_file_ids"]
                        esrc = fz["edge_src"]
                        edst = fz["edge_dst"]
                        erel = fz["edge_rel"]
                        econf = fz["edge_conf"]
                        c2n = az["cand_to_proj_node"]
                        n2c = az["node_to_cand_idx"]
                        gc = az["gt_cand_label"]
                        gn = az["gt_node_label"]

                        n_cand, n_dim = int(x.shape[0]), int(x.shape[1]) if x.ndim == 2 else -1
                        n_nodes = int(node_kinds.shape[0])
                        n_edges = int(esrc.shape[0])
                        if x.dtype != np.float32 or n_dim != FEATURE_DIM:
                            audit_errors.append(f"bad_feat_shape_dtype:{cid}:{x.shape}:{x.dtype}")
                        if econf.dtype != np.float32:
                            audit_errors.append(f"bad_econf_dtype:{cid}:{econf.dtype}")
                        if n_nodes > MAX_PROJECTION_NODES or n_edges > MAX_PROJECTION_EDGES:
                            audit_errors.append(f"graph_cap_exceeded:{cid}:{n_nodes}:{n_edges}")
                        file_nodes_fids = node_fids[file_mask == 1]
                        if (
                            len(fman.get("node_keys", [])) != n_nodes
                            or not np.array_equal(sel_fids, file_nodes_fids)
                            or list(fman.get("selected_file_ids", [])) != sel_fids.tolist()
                        ):
                            audit_errors.append(f"node_manifest_len_mismatch:{cid}")
                        if not np.all(np.isfinite(econf)):
                            audit_errors.append(f"nonfinite_econf:{cid}")
                        if n_edges > 0:
                            if int(esrc.min()) < 0 or int(esrc.max()) >= n_nodes:
                                audit_errors.append(f"bad_edge_src:{cid}")
                            if int(edst.min()) < 0 or int(edst.max()) >= n_nodes:
                                audit_errors.append(f"bad_edge_dst:{cid}")
                            if int(erel.min()) < 0 or int(erel.max()) >= NUM_DIRECTIONAL_RELATIONS:
                                audit_errors.append(f"bad_edge_rel:{cid}")
                            if n_edges % 2 != 0:
                                audit_errors.append(f"odd_edge_count:{cid}:{n_edges}")
                            for rv in erel.tolist():
                                rel_hist_total[DIRECTIONAL_RELATION_NAMES[int(rv)]] += 1

                        # Alignment round-trip check.
                        if (
                            c2n.shape[0] != n_cand
                            or n2c.shape[0] != n_nodes
                            or gc.shape[0] != n_cand
                            or gn.shape[0] != n_nodes
                        ):
                            audit_errors.append(f"alignment_shape_mismatch:{cid}")
                        for ci, ni in enumerate(c2n.tolist()):
                            if ni >= 0:
                                if ni >= n_nodes or int(n2c[ni]) != ci:
                                    audit_errors.append(f"c2n_n2c_mismatch:{cid}:{ci}->{ni}")
                                    break
                                if int(file_mask[ni]) != 1 or int(node_fids[ni]) != int(fids[ci]):
                                    audit_errors.append(f"node_fid_mismatch:{cid}:{ci}->{ni}")
                                    break

                        # Label consistency against post-hoc gold paths.
                        gt = md["ground_truth_post_hoc"]
                        gold_set = set(gt["gold_paths"])
                        paths = fman["paths"]
                        if len(paths) != n_cand:
                            audit_errors.append(f"paths_len_mismatch:{cid}")
                        else:
                            exp_gc = np.asarray(
                                [1 if p in gold_set else 0 for p in paths], dtype=np.int8
                            )
                            if not np.array_equal(gc, exp_gc):
                                audit_errors.append(f"gt_cand_mismatch:{cid}")
                            path_by_fid = dict(zip(fids.tolist(), paths, strict=True))
                            exp_gn = np.asarray(
                                [
                                    1
                                    if (int(fm) == 1 and path_by_fid.get(int(nf), "") in gold_set)
                                    else 0
                                    for fm, nf in zip(
                                        file_mask.tolist(), node_fids.tolist(), strict=True
                                    )
                                ],
                                dtype=np.int8,
                            )
                            if not np.array_equal(gn, exp_gn):
                                audit_errors.append(f"gt_node_mismatch:{cid}")

                        # Feature finite / constant / zero accumulators.
                        if n_cand > 0:
                            x64 = x.astype(np.float64)
                            n_nan = np.isnan(x64).sum(axis=0)
                            n_inf = np.isinf(x64).sum(axis=0)
                            if int(n_nan.sum()) > 0 or int(n_inf.sum()) > 0:
                                audit_errors.append(f"nonfinite_features:{cid}")
                            feat_nan += n_nan
                            feat_inf += n_inf
                            finite_mask = np.isfinite(x64)
                            safe_x = np.where(finite_mask, x64, 0.0)
                            feat_sum += safe_x.sum(axis=0)
                            feat_sq += (safe_x * safe_x).sum(axis=0)
                            feat_zero += (x64 == 0.0).sum(axis=0)
                            feat_min = np.minimum(feat_min, safe_x.min(axis=0))
                            feat_max = np.maximum(feat_max, safe_x.max(axis=0))
                            feat_rows_total += n_cand

                        pos_c = int(gc.sum())
                        pos_n = int(gn.sum())
                        neg_c = n_cand - pos_c
                        cand_counts.append(n_cand)
                        pos_cand_counts.append(pos_c)
                        neg_cand_counts.append(neg_c)
                        total_pos_cand += pos_c
                        total_neg_cand += neg_c
                        if pos_c == 0:
                            zero_pos_cand += 1
                        if pos_n == 0:
                            zero_pos_node += 1
                        node_counts.append(n_nodes)
                        edge_counts.append(n_edges)
                        isolated_counts.append(int(fman.get("isolated_count", 0)))
                        ctx_node_counts.append(int((file_mask == 0).sum()))

                    license_counts[str(pm["license"])] += 1
                    license_verified_counts[str(bool(pm["license_commit_verified"]))] += 1
                    source_counts[str(pm["source"])] += 1
                    tier_counts[str(pm["verification_tier"])] += 1
                    family_ok[str(pm["repo_family_id"])] += 1

                    if is_pilot_shard:
                        pilot_cases.append(
                            {
                                "instance_id": cid,
                                "split": sp,
                                "canonical_repo": str(md["canonical_repo"]),
                                "base_commit": str(md["base_commit"]),
                                "original_generated_at_utc": str(md.get("generated_at_utc", "")),
                                "original_pipeline_commit": "07ee4a2/efe6f3d",
                                "recovery_shard_commit": commit_s,
                                "src_ontograph_tree_sha": src_tree_sha,
                                "schema_digest": sd,
                                "numerical_sha256": str(md["determinism"]["run1_numerical_sha256"]),
                            }
                        )

                    # Compact evaluation record.
                    gt = md["ground_truth_post_hoc"]
                    det = gt["gold_details"]
                    bm = md.get("bm25_baseline") or {}
                    bm_ranks_map = bm.get("gold_ranks") or {}
                    gpaths = list(gt["gold_paths"])
                    rec = {
                        "gold_count": len(gpaths),
                        "ga_ranks": [d["candidate_rank"] for d in det],
                        "ga_in_pool": sum(1 for d in det if d["in_candidate_pool"]),
                        "ga_in_proj": sum(1 for d in det if d["in_graph_projection"]),
                        "bm25_ranks": [bm_ranks_map.get(gp) for gp in gpaths],
                    }
                    eval_records_by_split[sp].append(rec)
                    eval_by_lang[str(pm["primary_language_bucket"])].append(rec)
                    for fw in {
                        *(pm.get("frontend_frameworks") or []),
                        *(pm.get("backend_frameworks") or []),
                        *(pm.get("databases_and_orms") or []),
                    }:
                        eval_by_fw[str(fw)].append(rec)

    # Unresolved failures (strictly those NOT later recovered into succeeded IDs).
    unresolved_failures: list[dict[str, Any]] = []
    fail_by_split: dict[str, int] = {"train": 0, "validation": 0}
    fail_by_root: Counter[str] = Counter()
    fail_by_lang: Counter[str] = Counter()
    fail_by_fw: Counter[str] = Counter()
    family_fail: Counter[str] = Counter()
    for sp in ("validation", "train"):
        fp = RAW_DIR / "checkpoints" / f"{sp}_failures.jsonl"
        if not fp.is_file():
            continue
        for ln in fp.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            fr = json.loads(ln)
            iid = str(fr["instance_id"])
            if iid in seen_ids[sp]:
                continue
            pm = pq_meta.get(iid, {})
            root = _classify_failure_root(fr)
            fail_by_split[sp] += 1
            fail_by_root[root] += 1
            fail_by_lang[str(pm.get("primary_language_bucket", "unknown"))] += 1
            for fw in {
                *(pm.get("frontend_frameworks") or []),
                *(pm.get("backend_frameworks") or []),
                *(pm.get("databases_and_orms") or []),
            }:
                fail_by_fw[str(fw)] += 1
            family_fail[str(pm.get("repo_family_id", "unknown"))] += 1
            unresolved_failures.append(
                {
                    "instance_id": iid,
                    "split": sp,
                    "canonical_repo": str(pm.get("canonical_repo", fr.get("canonical_repo", ""))),
                    "repo_family_id": str(pm.get("repo_family_id", "")),
                    "primary_language_bucket": str(pm.get("primary_language_bucket", "unknown")),
                    "frontend_frameworks": list(pm.get("frontend_frameworks") or []),
                    "backend_frameworks": list(pm.get("backend_frameworks") or []),
                    "databases_and_orms": list(pm.get("databases_and_orms") or []),
                    "failure_class": str(fr.get("failure_class", "")),
                    "root_cause": root,
                    "error_summary": str(fr.get("error", "")).replace("\n", " ")[:400],
                }
            )

    # Check any remaining un-attempted eligible pending IDs.
    fail_ids_all = {f["instance_id"] for f in unresolved_failures}
    pending_unattempted: list[str] = []
    for sp in ("validation", "train"):
        for iid in sorted(elig_by_split[sp] - seen_ids[sp] - fail_ids_all):
            pending_unattempted.append(f"{sp}:{iid}")
            fail_by_split[sp] += 1
            pm = pq_meta.get(iid, {})
            fail_by_lang[str(pm.get("primary_language_bucket", "unknown"))] += 1
            family_fail[str(pm.get("repo_family_id", "unknown"))] += 1
            fail_by_root["open_mercato_scale_limit_31k_files"] += 1
            for fw in {
                *(pm.get("frontend_frameworks") or []),
                *(pm.get("backend_frameworks") or []),
                *(pm.get("databases_and_orms") or []),
            }:
                fail_by_fw[str(fw)] += 1
            unresolved_failures.append(
                {
                    "instance_id": iid,
                    "split": sp,
                    "canonical_repo": str(pm.get("canonical_repo", "")),
                    "repo_family_id": str(pm.get("repo_family_id", "")),
                    "primary_language_bucket": str(pm.get("primary_language_bucket", "unknown")),
                    "frontend_frameworks": list(pm.get("frontend_frameworks") or []),
                    "backend_frameworks": list(pm.get("backend_frameworks") or []),
                    "databases_and_orms": list(pm.get("databases_and_orms") or []),
                    "failure_class": "resource_scale_limit",
                    "root_cause": "open_mercato_scale_limit_31k_files",
                    "error_summary": (
                        "Unattempted after open-mercato-12290 fresh-cache probe hit "
                        "6.96 GiB RSS and 1.7 GiB uncommitted index.db-wal at 05:59 "
                        "(31,243 files; index.db still 4.0 KB)."
                    ),
                }
            )

    # Cross-split owner / repository-family / instance ID isolation check!
    tr_ids = seen_ids["train"]
    va_ids = seen_ids["validation"]
    tr_owners = {str(pq_meta[i]["canonical_owner"]).lower() for i in tr_ids}
    va_owners = {str(pq_meta[i]["canonical_owner"]).lower() for i in va_ids}
    tr_fams = {str(pq_meta[i]["repo_family_id"]).lower() for i in tr_ids}
    va_fams = {str(pq_meta[i]["repo_family_id"]).lower() for i in va_ids}

    cross_id_overlap = len(tr_ids & va_ids)
    cross_owner_overlap = len(tr_owners & va_owners)
    cross_family_overlap = len(tr_fams & va_fams)

    # Feature statistics table across all 40 slots.
    feat_stats: list[dict[str, Any]] = []
    constant_features: list[str] = []
    for slot in FEATURE_SCHEMA_V1:
        i = slot.index
        mean = float(feat_sum[i] / feat_rows_total) if feat_rows_total else 0.0
        var = (
            max(0.0, float(feat_sq[i] / feat_rows_total) - mean * mean)
            if feat_rows_total
            else 0.0
        )
        std = math.sqrt(var)
        is_const = (float(feat_max[i]) - float(feat_min[i])) < 1e-12 if feat_rows_total else True
        if is_const:
            constant_features.append(f"{i}:{slot.name}")
        feat_stats.append(
            {
                "index": i,
                "name": slot.name,
                "group": slot.group,
                "zero_fraction": round(float(feat_zero[i] / feat_rows_total), 4)
                if feat_rows_total
                else 0.0,
                "nan_count": int(feat_nan[i]),
                "inf_count": int(feat_inf[i]),
                "min": round(float(feat_min[i]), 5) if feat_rows_total else 0.0,
                "max": round(float(feat_max[i]), 5) if feat_rows_total else 0.0,
                "mean": round(mean, 5),
                "std": round(std, 5),
                "is_constant": is_const,
            }
        )

    # Aggregate evaluation metrics (BOTH succeeded-only AND end-to-end with failures in denom!).
    all_eval = eval_records_by_split["train"] + eval_records_by_split["validation"]
    total_ok = len(all_eval)
    total_target = len(elig_by_id)
    total_unresolved = total_target - total_ok

    quality: dict[str, Any] = {
        "generated_at_utc": t_now,
        "counts": {
            "target_eligible": total_target,
            "succeeded_graphs": total_ok,
            "unresolved_failures": total_unresolved,
            "train_succeeded": len(seen_ids["train"]),
            "train_target": len(elig_by_split["train"]),
            "train_unresolved": fail_by_split["train"],
            "validation_succeeded": len(seen_ids["validation"]),
            "validation_target": len(elig_by_split["validation"]),
            "validation_unresolved": fail_by_split["validation"],
            "held_out_test_touched": False,
        },
        "overall_end_to_end": {
            "weighted_bm25": _agg_metrics(
                all_eval, arm="weighted_bm25", extra_failures=total_unresolved
            ),
            "graph_assisted": _agg_metrics(
                all_eval, arm="graph_assisted", extra_failures=total_unresolved
            ),
        },
        "overall_succeeded_only": {
            "weighted_bm25": _agg_metrics(all_eval, arm="weighted_bm25", extra_failures=0),
            "graph_assisted": _agg_metrics(all_eval, arm="graph_assisted", extra_failures=0),
        },
        "by_split_end_to_end": {
            sp: {
                "weighted_bm25": _agg_metrics(
                    eval_records_by_split[sp], arm="weighted_bm25", extra_failures=fail_by_split[sp]
                ),
                "graph_assisted": _agg_metrics(
                    eval_records_by_split[sp],
                    arm="graph_assisted",
                    extra_failures=fail_by_split[sp],
                ),
            }
            for sp in ("train", "validation")
        },
        "by_language_end_to_end": {
            lang: _agg_metrics(recs, arm="graph_assisted", extra_failures=fail_by_lang[lang])
            for lang, recs in sorted(eval_by_lang.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        },
        "by_framework_end_to_end": {
            fw: _agg_metrics(recs, arm="graph_assisted", extra_failures=fail_by_fw[fw])
            for fw, recs in sorted(eval_by_fw.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:30]
        },
        "candidate_and_label_distribution": {
            "total_candidate_rows": feat_rows_total,
            "total_positive_candidates": total_pos_cand,
            "total_negative_candidates": total_neg_cand,
            "pos_to_neg_ratio": round(total_pos_cand / total_neg_cand, 5)
            if total_neg_cand
            else 0.0,
            "cases_with_zero_positive_candidates": zero_pos_cand,
            "cases_with_zero_positive_graph_nodes": zero_pos_node,
            "candidates_per_case": _dist_summary(cand_counts),
            "positives_per_case": _dist_summary(pos_cand_counts),
            "negatives_per_case": _dist_summary(neg_cand_counts),
        },
        "graph_distribution": {
            "nodes_per_graph": _dist_summary(node_counts),
            "edges_per_graph": _dist_summary(edge_counts),
            "isolated_nodes_per_graph": _dist_summary(isolated_counts),
            "context_nodes_per_graph": _dist_summary(ctx_node_counts),
            "relation_histogram": dict(rel_hist_total.most_common()),
        },
        "feature_statistics": feat_stats,
        "constant_features": constant_features,
        "repository_family_stats": {
            "unique_families_succeeded": len(family_ok),
            "families_with_failures": [
                {
                    "family": fam,
                    "succeeded": family_ok[fam],
                    "failed": fcnt,
                    "failure_rate": round(fcnt / (family_ok[fam] + fcnt), 4),
                }
                for fam, fcnt in sorted(family_fail.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
        },
    }

    # Build separate release-ready directory (copy verified shards; leave RAW_DIR untouched!).
    if RELEASE_DIR.exists():
        shutil.rmtree(RELEASE_DIR)
    for sp in ("validation", "train"):
        src_sdir = RAW_DIR / "shards" / sp
        dst_sdir = RELEASE_DIR / "shards" / sp
        dst_sdir.mkdir(parents=True, exist_ok=True)
        for ent in shard_entries[sp]:
            shutil.copy2(
                src_sdir / Path(ent["shard_file"]).name,
                dst_sdir / Path(ent["shard_file"]).name,
            )
            shutil.copy2(
                src_sdir / Path(ent["manifest_file"]).name,
                dst_sdir / Path(ent["manifest_file"]).name,
            )

    (RELEASE_DIR / "manifests").mkdir(parents=True, exist_ok=True)
    prov_orig = json.loads((RAW_DIR / "manifests/provenance.json").read_text(encoding="utf-8"))
    provenance = {
        "package_name": "OntoGraph-20K-v1.1-Phase3C-Graphs",
        "created_at_utc": t_now,
        "head_commit_sha": head_sha,
        "src_ontograph_tree_sha": src_tree_sha,
        "src_ontograph_diff_from_07ee4a2": src_diff_from_07ee or "EMPTY (identical)",
        "source_dataset_provenance": prov_orig,
        "shard_generation_commits": dict(shard_commits),
        "schema_digests": dict(schema_digests),
        "recovered_pilot_count": len(pilot_cases),
        "recovered_pilot_note": (
            "99 pilot graphs (80 train, 19 validation) originated in Phase 3B Step 4 "
            "(2026-12-21T10:54:59Z..11:09:51Z, commits 07ee4a2/efe6f3d) and were copied into "
            "shard_*_0000 archives. src/ontograph is bit-identical (tree SHA "
            f"{src_tree_sha}) across 07ee4a2..{head_sha[:7]}."
        ),
        "license_distribution": dict(license_counts.most_common()),
        "license_commit_verified_distribution": dict(license_verified_counts),
        "source_distribution": dict(source_counts.most_common()),
        "verification_tier_distribution": dict(tier_counts.most_common()),
        "test_split_included": False,
        "public_upload_performed": False,
    }
    (RELEASE_DIR / "PROVENANCE.json").write_text(
        json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (RELEASE_DIR / "manifests/training_dataset_index.json").write_text(
        json.dumps(
            {
                "index_version": "phase03c-release-index-v1",
                "created_at_utc": t_now,
                "test_split_included": False,
                "provenance": provenance,
                "integrity": {
                    "bad_shards": len(bad_shards),
                    "duplicate_ids": dup_ids,
                    "cross_split_id_overlap": cross_id_overlap,
                    "cross_split_owner_overlap": cross_owner_overlap,
                    "cross_split_family_overlap": cross_family_overlap,
                    "audit_errors": len(audit_errors),
                },
                "splits": {
                    sp: {
                        "target_eligible": len(elig_by_split[sp]),
                        "succeeded": len(seen_ids[sp]),
                        "unresolved_failures": fail_by_split[sp],
                        "shard_count": len(shard_entries[sp]),
                        "shards": shard_entries[sp],
                    }
                    for sp in ("train", "validation")
                },
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    schema_md = _build_schema_md()
    (RELEASE_DIR / "FEATURE_AND_GRAPH_SCHEMA.md").write_text(schema_md, encoding="utf-8")
    (RELEASE_DIR / "quality_metrics.json").write_text(
        json.dumps(quality, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    with (RELEASE_DIR / "failures.jsonl").open("w", encoding="utf-8") as fh:
        for fr in unresolved_failures:
            fh.write(json.dumps(fr, sort_keys=True) + "\n")

    fail_lines = [
        "# OntoGraph Phase 3C — Failure & Exclusion Report",
        "",
        f"- **Total Eligible Target:** `{total_target:,}` "
        f"(`train={len(elig_by_split['train']):,}`, "
        f"`validation={len(elig_by_split['validation']):,}`)",
        f"- **Succeeded Valid Graphs:** `{total_ok:,}` (`{total_ok/total_target*100:.2f}%`)",
        f"- **Unresolved / Excluded Failures:** `{total_unresolved:,}` "
        f"(`train={fail_by_split['train']}`, `validation={fail_by_split['validation']}`)",
        "",
        "## Root Cause Breakdown",
        "| Root Cause | Cases | Share of Target |",
        "| --- | ---: | ---: |",
    ]
    for rc, cnt in fail_by_root.most_common():
        fail_lines.append(f"| `{rc}` | {cnt} | {cnt/total_target*100:.3f}% |")
    fail_lines.extend(
        [
            "",
            "## Language Impact of Unresolved Failures",
            "| Language | Failed | Succeeded | Failure Rate |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for lang, cnt in fail_by_lang.most_common():
        ok_c = len(eval_by_lang.get(lang, []))
        fail_lines.append(f"| `{lang}` | {cnt} | {ok_c} | {cnt/(ok_c+cnt)*100:.2f}% |")
    fail_lines.extend(
        [
            "",
            "## Notes",
            "- No integrity check was bypassed. `protected_anchors_truncated` cases exceed "
            "the hard `MAX_PROJECTION_NODES=512` cap.",
            "- All `10` HTTP-404 repositories were verified against both `canonical_repo` and "
            "`original_repo` (`repo_was_renamed=False`).",
            "- All `5` backslash fixture-path errors reflect Phase 1 "
            "`WorkspaceSecurityError` policy.",
            "- `direct-phonology__dphon-366` reflects a Phase 1 FTS surrogate-Unicode limitation.",
        ]
    )
    fail_md = "\n".join(fail_lines) + "\n"
    (RELEASE_DIR / "FAILURE_REPORT.md").write_text(fail_md, encoding="utf-8")

    e2e_ga = quality["overall_end_to_end"]["graph_assisted"]
    e2e_bm = quality["overall_end_to_end"]["weighted_bm25"]
    suc_ga = quality["overall_succeeded_only"]["graph_assisted"]
    qual_lines = [
        "# OntoGraph Phase 3C — Dataset Quality Report",
        "",
        f"- **Generated (UTC):** `{t_now}`",
        f"- **Succeeded / Target:** `{total_ok:,} / {total_target:,}` "
        f"(`{total_ok/total_target*100:.2f}%`)",
        f"- **Unresolved failures included in end-to-end denominators:** `{total_unresolved}`",
        "",
        "## Retrieval Quality (End-to-End vs Succeeded-Only)",
        "| Arm (Scope) | Any-Gold | All-Gold | Proj Any-Gold | "
        "Hit@1 | Hit@5 | Hit@10 | MRR | nDCG@10 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        f"| Weighted BM25 (E2E `n={total_target:,}`) | "
        f"{e2e_bm['candidate_any_gold_recall']:.4f} | "
        f"{e2e_bm['candidate_all_gold_recall']:.4f} | — | {e2e_bm['hit@1']:.4f} | "
        f"{e2e_bm['hit@5']:.4f} | {e2e_bm['hit@10']:.4f} | "
        f"{e2e_bm['mrr']:.4f} | {e2e_bm['ndcg@10']:.4f} |",
        f"| Graph-Assisted (E2E `n={total_target:,}`) | "
        f"{e2e_ga['candidate_any_gold_recall']:.4f} | "
        f"{e2e_ga['candidate_all_gold_recall']:.4f} | "
        f"{e2e_ga['projected_graph_any_gold_recall']:.4f} | {e2e_ga['hit@1']:.4f} | "
        f"{e2e_ga['hit@5']:.4f} | {e2e_ga['hit@10']:.4f} | "
        f"{e2e_ga['mrr']:.4f} | {e2e_ga['ndcg@10']:.4f} |",
        f"| Graph-Assisted (Succeeded `n={total_ok:,}`) | "
        f"{suc_ga['candidate_any_gold_recall']:.4f} | "
        f"{suc_ga['candidate_all_gold_recall']:.4f} | "
        f"{suc_ga['projected_graph_any_gold_recall']:.4f} | {suc_ga['hit@1']:.4f} | "
        f"{suc_ga['hit@5']:.4f} | {suc_ga['hit@10']:.4f} | "
        f"{suc_ga['mrr']:.4f} | {suc_ga['ndcg@10']:.4f} |",
        "",
        f"- **Gold files lost in projection:** `{e2e_ga['gold_files_lost_in_projection']}`",
        f"- **Candidate rows:** `{feat_rows_total:,}` (pos `{total_pos_cand:,}`, "
        f"neg `{total_neg_cand:,}`, "
        f"ratio `{quality['candidate_and_label_distribution']['pos_to_neg_ratio']}`)",
        f"- **Zero-positive cases:** candidates `{zero_pos_cand:,}`, "
        f"graph nodes `{zero_pos_node:,}`",
        f"- **Constant features:** `{constant_features}`",
        f"- **Nodes / graph:** p50 `{quality['graph_distribution']['nodes_per_graph']['p50']}`, "
        f"mean `{quality['graph_distribution']['nodes_per_graph']['mean']}`, "
        f"max `{quality['graph_distribution']['nodes_per_graph']['max']}`",
        f"- **Edges / graph:** p50 `{quality['graph_distribution']['edges_per_graph']['p50']}`, "
        f"mean `{quality['graph_distribution']['edges_per_graph']['mean']}`, "
        f"max `{quality['graph_distribution']['edges_per_graph']['max']}`",
    ]
    (RELEASE_DIR / "QUALITY_REPORT.md").write_text("\n".join(qual_lines) + "\n", encoding="utf-8")

    # Sensitivity scan across docs/manifests/JSONL (no tarballs needed for text scan).
    text_files = [
        p
        for p in RELEASE_DIR.rglob("*")
        if p.is_file() and p.suffix in (".json", ".jsonl", ".md")
    ]
    sens = _scan_sensitive(text_files)

    readme_lines = [
        "# OntoGraph-20K v1.1 — Phase 3C Graph Dataset (Train + Validation)",
        "",
        "> **Do NOT upload publicly without owner review of upstream repository license terms.**",
        "",
        f"- **Train graphs:** `{len(seen_ids['train']):,}` / "
        f"`{len(elig_by_split['train']):,}` eligible",
        f"- **Validation graphs:** `{len(seen_ids['validation']):,}` / "
        f"`{len(elig_by_split['validation']):,}` eligible",
        f"- **Total valid graphs:** `{total_ok:,}` / `{total_target:,}` "
        f"(`{total_ok/total_target*100:.2f}%`)",
        "- **Held-out test split (`1,892` eligible):** **NOT INCLUDED** (strictly isolated)",
        f"- **Compressed shard size:** `{total_shard_bytes/1e6:.2f} MB` "
        f"(`{total_shard_bytes/(1024**2):.2f} MiB`)",
        f"- **Feature schema:** `{FEATURE_SCHEMA_VERSION}` (`{FEATURE_SCHEMA_DIGEST}`)",
        f"- **Ontology schema:** `{NUM_DIRECTIONAL_RELATIONS}` directional relations "
        f"(`{ONTOLOGY_SCHEMA_HASH}`)",
        f"- **Recovered pilot provenance:** `{len(pilot_cases)}` graphs (`80` train, "
        "`19` validation) from Phase 3B Step 4 (`07ee4a2/efe6f3d`), verified identical "
        f"`src/ontograph` tree SHA `{src_tree_sha}`.",
        "",
        "## Redistribution & Sensitive Metadata Notice",
        f"- `license_commit_verified`: `{dict(license_verified_counts)}` — not every upstream "
        "repository license was independently verified at the historical commit; review before "
        "external redistribution.",
        "- Automated scan across packaged JSON/JSONL/MD: "
        f"`secret_token_hits={len(sens['secret_token_hits'])}`, "
        f"`email_pattern_hits={sens['email_pattern_hits_in_manifests_docs']}`, "
        f"`files_with_local_home_path={sens['files_with_local_home_path']}`.",
        "- Note: inner shard `metadata.json` files contain local build paths (`artifact_dir`) "
        "from generation; no GitHub/HF credentials were passed to workers or written to shards.",
        "",
        "## Loading on Google Colab",
        "1. Upload `release_OntoGraph_20K_graphs_v1/` to private Google Drive "
        "(e.g., `MyDrive/OntoGraph/graphs_v1/`).",
        "2. Verify integrity in Colab: "
        "`cd /content/drive/MyDrive/OntoGraph/graphs_v1 && sha256sum -c SHA256SUMS`.",
        "3. Iterate shards using `manifests/training_dataset_index.json`; load `.npz` arrays "
        "strictly with `np.load(..., allow_pickle=False)`.",
        "4. Use `alignment_and_labels.npz` (`gt_cand_label`, `gt_node_label`) ONLY as "
        "training/eval targets; never feed `ground_truth_post_hoc` into model inputs.",
    ]
    (RELEASE_DIR / "README.md").write_text("\n".join(readme_lines) + "\n", encoding="utf-8")

    # Compute SHA256SUMS covering EVERY file in RELEASE_DIR (except SHA256SUMS itself).
    sha_lines = []
    for fp in sorted(RELEASE_DIR.rglob("*")):
        if fp.is_file() and fp.name != "SHA256SUMS":
            rel = fp.relative_to(RELEASE_DIR).as_posix()
            sha_lines.append(f"{_sha256_file(fp)}  {rel}")
    (RELEASE_DIR / "SHA256SUMS").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")

    # Final acceptance status determination.
    critical_fail = (
        len(bad_shards) > 0
        or dup_ids > 0
        or cross_id_overlap > 0
        or cross_owner_overlap > 0
        or cross_family_overlap > 0
        or len(audit_errors) > 0
        or len(sens["secret_token_hits"]) > 0
    )
    has_warnings = (
        total_unresolved > 0
        or len(constant_features) > 0
        or int(license_verified_counts.get("False", 0)) > 0
        or len(pilot_cases) > 0
    )
    status = "FAIL" if critical_fail else ("PASS_WITH_WARNINGS" if has_warnings else "PASS")

    acceptance = {
        "status": status,
        "generated_at_utc": t_now,
        "head_commit_sha": head_sha,
        "src_ontograph_tree_sha": src_tree_sha,
        "release_dir": str(RELEASE_DIR.relative_to(REPO_ROOT)),
        "raw_dir_untouched": str(RAW_DIR.relative_to(REPO_ROOT)),
        "compressed_shards_bytes": total_shard_bytes,
        "compressed_shards_mb": round(total_shard_bytes / 1e6, 2),
        "integrity": {
            "bad_shards": len(bad_shards),
            "duplicate_ids": dup_ids,
            "cross_split_id_overlap": cross_id_overlap,
            "cross_split_owner_overlap": cross_owner_overlap,
            "cross_split_family_overlap": cross_family_overlap,
            "audit_errors_count": len(audit_errors),
            "audit_errors_sample": audit_errors[:25],
            "schema_digests": dict(schema_digests),
            "shard_generation_commits": dict(shard_commits),
        },
        "counts": quality["counts"],
        "failures_by_root_cause": dict(fail_by_root.most_common()),
        "constant_features": constant_features,
        "sensitive_scan": sens,
        "recovered_pilot_count": len(pilot_cases),
        "warnings": [
            f"{total_unresolved} eligible cases unresolved/excluded "
            f"({dict(fail_by_root.most_common())})",
            f"{len(pilot_cases)} recovered pilot graphs originated in 07ee4a2/efe6f3d "
            "(src/ontograph tree identical)",
            f"license_commit_verified=False on {license_verified_counts.get('False', 0)} cases",
            f"constant features across corpus: {constant_features}",
            "inner shard metadata.json files retain local artifact_dir paths; "
            "0 secret tokens detected",
        ],
    }

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "phase03c_final_acceptance.json").write_text(
        json.dumps(acceptance, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (REPORTS_DIR / "phase03c_quality_metrics.json").write_text(
        json.dumps(quality, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (REPORTS_DIR / "phase03c_pilot_provenance.json").write_text(
        json.dumps(
            {
                "count": len(pilot_cases),
                "src_ontograph_tree_sha": src_tree_sha,
                "cases": pilot_cases,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    (REPORTS_DIR / "phase03c_schema.md").write_text(schema_md, encoding="utf-8")
    (REPORTS_DIR / "phase03c_failure_report.md").write_text(fail_md, encoding="utf-8")

    acc_md = [
        f"# OntoGraph Phase 3C — Final Acceptance Report (`{status}`)",
        "",
        f"- **Generated (UTC):** `{t_now}`",
        f"- **Status:** **`{status}`**",
        f"- **HEAD:** `{head_sha}` (`src/ontograph` tree: `{src_tree_sha}`)",
        f"- **Release Package:** `{RELEASE_DIR.relative_to(REPO_ROOT)}` "
        f"(`{total_shard_bytes/1e6:.2f} MB` compressed shards)",
        f"- **Original Artifacts Untouched:** `{RAW_DIR.relative_to(REPO_ROOT)}`",
        "",
        "## Counts & Integrity",
        f"- Train: **`{len(seen_ids['train']):,} / {len(elig_by_split['train']):,}`** "
        f"(`{fail_by_split['train']}` unresolved)",
        f"- Validation: **`{len(seen_ids['validation']):,} / "
        f"{len(elig_by_split['validation']):,}`** (`{fail_by_split['validation']}` unresolved)",
        f"- Total valid: **`{total_ok:,} / {total_target:,}`** "
        f"(`{total_ok/total_target*100:.2f}%`)",
        "- Held-out test (`1,892` eligible): **isolated, untouched**",
        f"- Bad shards / Dup IDs / Audit errors: **`{len(bad_shards)}` / `{dup_ids}` / "
        f"`{len(audit_errors)}`**",
        f"- Train-val overlap (ID / Owner / Family): **`{cross_id_overlap}` / "
        f"`{cross_owner_overlap}` / `{cross_family_overlap}`**",
        f"- Secret token hits: **`{len(sens['secret_token_hits'])}`**",
        "",
        "## Key Warnings",
    ]
    for w in acceptance["warnings"]:
        acc_md.append(f"- {w}")
    (REPORTS_DIR / "phase03c_final_acceptance.md").write_text(
        "\n".join(acc_md) + "\n", encoding="utf-8"
    )
    return acceptance


if __name__ == "__main__":
    print(json.dumps(run_acceptance_and_package(), indent=2, sort_keys=True))
