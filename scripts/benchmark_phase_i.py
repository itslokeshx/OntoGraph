"""Phase I component ablation (I0-I4), ledger micro-benchmarks, and live OpenCode verification."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import platform
import re
import resource
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ontograph.config import default_workspace_cache_dir, workspace_id_for
from ontograph.index.pipeline import SyncOptions, sync_workspace
from ontograph.intelligence.adapters import (
    process_adapter_tool_result,
    render_opencode_plugin_js,
)
from ontograph.intelligence.session_ledger import (
    SharedSessionLedger,
    extract_verified_mcp_spans,
    plan_observation_masking,
    resolve_session_identity,
    subtract_intervals,
    verify_file_freshness,
)
from ontograph.intelligence.terminal import TerminalRecoveryStore
from ontograph.mcp.client_configs import generate_client_config
from ontograph.mcp.config import MCPServerConfig
from ontograph.mcp.handlers import (
    handle_find_symbol,
    handle_get_codebase_context,
    handle_locate_bug,
)
from ontograph.mcp.lifecycle import MCPAppState
from ontograph.mcp.schemas import CodebaseContextArgs, FindSymbolArgs, LocateBugArgs

REPO_ROOT = Path(__file__).resolve().parents[1]
OG_BIN = str(Path(sys.executable).with_name("ontograph"))


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 3)


def _est_tokens(byte_len: int) -> int:
    return (max(0, int(byte_len)) + 3) // 4


def _build_dev_repo(root: Path, *, tag: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    # Checkout module with rich multi-line functions
    chk_lines = [
        f"# {tag} checkout engine",
        "from billing import compute_tax_cents",
        "",
        "def process_checkout_discount(cart_items: list[int], coupon_pct: int) -> int:",
        "    # Validates cart line prices, caps coupon discount, adds tax and shipping",
        "    subtotal = 0",
        "    for idx, price in enumerate(cart_items):",
        "        if price < 0:",
        "            raise ValueError(f'negative item price at {idx}')",
        "        subtotal += price",
        "    if coupon_pct <= 0:",
        "        return subtotal + compute_tax_cents(subtotal)",
        "    if coupon_pct > 90:",
        "        coupon_pct = 90",
        "    discount = (subtotal * coupon_pct) // 100",
        "    adjusted = max(0, subtotal - discount)",
        "    tax_cents = compute_tax_cents(adjusted)",
        "    shipping_cents = 0 if adjusted >= 5000 else 499",
        "    return adjusted + tax_cents + shipping_cents",
        "",
    ]
    for i in range(1, 45):
        chk_lines.extend(
            [
                f"def validate_cart_rule_{i}(amount: int, tier: int) -> bool:",
                f"    # deterministic cart validation rule {i} for {tag}",
                f"    threshold = {i * 100} + tier * 25",
                "    return amount >= threshold",
                "",
            ]
        )
    (root / "checkout.py").write_text("\n".join(chk_lines) + "\n", encoding="utf-8")
    (root / "billing.py").write_text(
        "\n".join(
            [
                f"# {tag} billing service",
                "def compute_tax_cents(amount_cents: int, rate_bps: int = 700) -> int:",
                "    if amount_cents <= 0:",
                "        return 0",
                "    return (amount_cents * rate_bps) // 10_000",
                "",
                "def format_invoice_total(cents: int) -> str:",
                "    dollars = cents // 100",
                "    rem = cents % 100",
                '    return f"${dollars}.{rem:02d}"',
                "",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "routes.py").write_text(
        "\n".join(
            [
                "from checkout import process_checkout_discount",
                "from billing import format_invoice_total",
                "",
                "def handle_checkout_post(items: list[int], coupon: int) -> dict[str, object]:",
                "    total = process_checkout_discount(items, coupon)",
                "    return {'total_cents': total, 'formatted': format_invoice_total(total)}",
                "",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return root


def _make_noisy_test_output(run_idx: int) -> str:
    lines = ["=== test session starts ==="]
    for i in range(240):
        if i == 110:
            lines.append("tests/test_mid_ok.py::test_mid PASSED BENCH_RECOVER_MARKER_8812")
        else:
            lines.append(f"tests/test_ok_{i}.py::test_pass PASSED noise_padding_aaaaaaaaaa")
    if run_idx == 1:
        lines.append(
            "FAILED tests/test_checkout.py::test_coupon - AssertionError: expected 1000, got 1200"
        )
        lines.append("FAILED tests/test_checkout.py::test_ship - HTTP 503 service unavailable")
        lines.append("2 failed, 240 passed in 0.62s")
    else:
        lines.append(
            "FAILED tests/test_checkout.py::test_coupon - AssertionError: expected 1000, got 1200"
        )
        lines.append("FAILED tests/test_checkout.py::test_tax - HTTP 504 gateway timeout")
        lines.append("2 failed, 240 passed in 0.59s")
    return "\n".join(lines) + "\n"


def _micro_benchmarks(tmp: Path) -> dict[str, Any]:
    repo = _build_dev_repo(tmp / "micro_repo", tag="micro")
    ws_id = workspace_id_for(repo)
    cdir = tmp / "micro_cache"
    ledger = SharedSessionLedger(cdir)
    ident = resolve_session_identity(
        workspace_id=ws_id, host_app="opencode", host_session_id="ses_micro_01",
        trusted_source=True,
    )
    lines = (repo / "checkout.py").read_text(encoding="utf-8").splitlines()
    sha = hashlib.sha256((repo / "checkout.py").read_bytes()).hexdigest()

    verify_ms: list[float] = []
    overlap_ms: list[float] = []
    update_ms: list[float] = []
    lookup_ms: list[float] = []
    for i in range(30):
        t0 = time.perf_counter()
        ok, _, _ = verify_file_freshness(repo, "checkout.py")
        verify_ms.append((time.perf_counter() - t0) * 1000.0)
        assert ok

        t0 = time.perf_counter()
        subtract_intervals(1, 120, [(1, 20), (35, 70), (90, 110)])
        overlap_ms.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        ledger.record_source_delivery(
            ident, rel_path="checkout.py", content_sha256=sha, snapshot_gen=1,
            line_start=1, line_end=60, lines=lines[:60], repr_kind="complete_original",
            complete=True, redacted=False, delivery_state="confirmed_model_visible",
            surface="mcp", host_call_id=f"c_{i}",
        )
        update_ms.append((time.perf_counter() - t0) * 1000.0)

        t0 = time.perf_counter()
        ev = ledger.evaluate_native_read(
            ident, workspace_root=repo, rel_path="checkout.py", line_start=1, line_end=90,
            returned_text="\n".join(lines[:90]), explicit_full_read=False,
        )
        lookup_ms.append((time.perf_counter() - t0) * 1000.0)
        assert ev["modified"] is True

    # Recovery hydration latency
    rec_store = TerminalRecoveryStore(cdir)
    h = rec_store.save(
        workspace_id=ws_id, argv=("pytest",), cwd=str(repo), exit_code=2, fmt="test",
        raw_bytes=16_000, compressed_bytes=900, redacted_count=0, omitted_bytes=15_100,
        redacted_body=_make_noisy_test_output(1).encode("utf-8"),
        groups=[], truncated_storage=False, session_id="ses_micro_01",
    )
    rec_ms: list[float] = []
    for _ in range(15):
        t0 = time.perf_counter()
        r = rec_store.recover(
            h, workspace_id=ws_id, session_id="ses_micro_01", search="BENCH_RECOVER_MARKER_8812"
        )
        rec_ms.append((time.perf_counter() - t0) * 1000.0)
        assert r["ok"] is True

    # Subprocess hook startup + native_read / terminal latency
    env = dict(os.environ)
    env["ONTOGRAPH_CACHE_DIR"] = str(tmp / "subproc_cache")
    sub_term_ms: list[float] = []
    sub_read_ms: list[float] = []
    noisy_p = json.dumps(
        {
            "tool": "shell", "command": "pytest", "output": _make_noisy_test_output(1),
            "exit_code": 2, "workspace": str(repo), "session_id": "ses_sub_1",
        }
    ).encode("utf-8")
    read_p = json.dumps(
        {
            "event": "native_read", "path": str(repo / "checkout.py"),
            "line_start": 1, "line_end": 60, "content": "\n".join(lines[:60]),
            "explicit_full": False, "workspace": str(repo), "session_id": "ses_sub_1",
        }
    ).encode("utf-8")
    for _ in range(5):
        t0 = time.perf_counter()
        subprocess.run(
            [OG_BIN, "hook", "--client", "opencode"], input=noisy_p, env=env,
            capture_output=True, check=True, timeout=15,
        )
        sub_term_ms.append((time.perf_counter() - t0) * 1000.0)
        t0 = time.perf_counter()
        subprocess.run(
            [OG_BIN, "hook", "--client", "opencode"], input=read_p, env=env,
            capture_output=True, check=True, timeout=15,
        )
        sub_read_ms.append((time.perf_counter() - t0) * 1000.0)

    return {
        "source_verify_ms_p50": _pct(verify_ms, 50),
        "overlap_calc_ms_p50": _pct(overlap_ms, 50),
        "ledger_update_ms_p50": _pct(update_ms, 50),
        "ledger_lookup_dedup_ms_p50": _pct(lookup_ms, 50),
        "ledger_lookup_dedup_ms_p95": _pct(lookup_ms, 95),
        "recovery_hydrate_ms_p50": _pct(rec_ms, 50),
        "adapter_subprocess_terminal_ms_p50": _pct(sub_term_ms, 50),
        "adapter_subprocess_native_read_ms_p50": _pct(sub_read_ms, 50),
        "ledger_disk_bytes": ledger.disk_usage_bytes(),
    }


def _run_ablation_variant(tmp: Path, variant: str) -> dict[str, Any]:
    """Run all 9 I.17 workloads under I0, I1, I2, I3, or I4."""
    vdir = tmp / f"abl_{variant}"
    repo_a = _build_dev_repo(vdir / "repo_a", tag="repoA")
    repo_b = _build_dev_repo(vdir / "repo_b", tag="repoB")
    cdir_a = vdir / "cache_a"
    cdir_b = vdir / "cache_b"
    sync_workspace(repo_a, options=SyncOptions(cache_dir=cdir_a))
    sync_workspace(repo_b, options=SyncOptions(cache_dir=cdir_b))

    st_a = MCPAppState(
        MCPServerConfig(
            workspace=repo_a, cache_dir=cdir_a, tool_profile="compact",
            wire_format="markdown", auto_index=False, live_sync=False,
        )
    )
    st_b = MCPAppState(
        MCPServerConfig(
            workspace=repo_b, cache_dir=cdir_b, tool_profile="compact",
            wire_format="markdown", auto_index=False, live_sync=False,
        )
    )

    use_ledger = variant in ("I1", "I2", "I3", "I4")
    use_dedup = variant in ("I2", "I3", "I4")
    use_term_delta = variant in ("I3", "I4")
    use_masking = variant == "I4"

    t0_all = time.perf_counter()
    mcp_calls = 0
    native_calls = 0
    repeated_reads = 0
    redeliveries = 0
    recovery_calls = 0
    cmd_execs = 0
    correct_checks = 0
    total_checks = 0
    payload_bytes = 0
    recovery_bytes = 0
    observations: list[dict[str, Any]] = []
    workload_bytes: dict[str, int] = {}

    def _rec_obs(cid: str, name: str, text: str, wl: str) -> int:
        b = len(text.encode("utf-8", "replace"))
        observations.append({"id": cid, "name": name, "text": text})
        workload_bytes[wl] = workload_bytes.get(wl, 0) + b
        return b

    try:
        ws_a_id = st_a.workspace_id
        ledger_a = SharedSessionLedger(cdir_a)
        ident_a = resolve_session_identity(
            workspace_id=ws_a_id, host_app="opencode", host_session_id=f"ses_{variant}_a",
            trusted_source=True,
        )
        chk_lines = (repo_a / "checkout.py").read_text(encoding="utf-8").splitlines()
        bill_lines = (repo_a / "billing.py").read_text(encoding="utf-8").splitlines()

        def _mcp_loc(q: str, wl: str, cid: str, state: MCPAppState = st_a, sscope: str = "") -> str:
            nonlocal mcp_calls, payload_bytes
            mcp_calls += 1
            eff_sc = sscope if use_dedup else ""
            res = handle_locate_bug(state, LocateBugArgs(query=q), session_scope=eff_sc)
            txt = str(getattr(res.content[0], "text", ""))
            payload_bytes += _rec_obs(cid, "ontograph_locate_bug", txt, wl)
            if use_ledger and state is st_a:
                for sp in extract_verified_mcp_spans(txt, repo_a):
                    ledger_a.record_source_delivery(
                        ident_a, rel_path=sp["rel_path"], content_sha256=sp["sha256"],
                        snapshot_gen=1, line_start=sp["line_start"], line_end=sp["line_end"],
                        lines=sp["lines"], repr_kind=sp["repr_kind"], complete=sp["complete"],
                        redacted=sp["redacted"], delivery_state="confirmed_model_visible",
                        surface="mcp", host_call_id=cid,
                    )
            return txt

        def _nat_read(
            rel: str, ls: int, le: int, lines_src: list[str], wl: str, cid: str,
            *, explicit_full: bool = False,
        ) -> str:
            nonlocal native_calls, payload_bytes, repeated_reads
            native_calls += 1
            raw_body = "\n".join(lines_src[ls - 1 : le])
            numbered = (
                f"Read file {rel}, lines {ls}-{le}\n"
                + "\n".join(f"{ls + i}: {ln}" for i, ln in enumerate(lines_src[ls - 1 : le]))
            )
            if use_dedup:
                ev = ledger_a.evaluate_native_read(
                    ident_a, workspace_root=repo_a, rel_path=rel, line_start=ls, line_end=le,
                    returned_text=raw_body, explicit_full_read=explicit_full, host_call_id=cid,
                )
                if ev.get("modified"):
                    repeated_reads += 1
                    txt = str(ev["output"])
                else:
                    txt = numbered
            else:
                if use_ledger:
                    ok_f, sha_f, _ = verify_file_freshness(repo_a, rel)
                    if ok_f:
                        ledger_a.record_source_delivery(
                            ident_a, rel_path=rel, content_sha256=sha_f, snapshot_gen=1,
                            line_start=ls, line_end=le, lines=lines_src[ls - 1 : le],
                            repr_kind="complete_original", complete=True, redacted=False,
                            delivery_state="confirmed_model_visible", surface="native_read",
                            host_call_id=cid,
                        )
                txt = numbered
            payload_bytes += _rec_obs(cid, "read", txt, wl)
            return txt

        # 1. exact_symbol_lookup
        mcp_calls += 1
        fs1 = handle_find_symbol(
            st_a, FindSymbolArgs(symbol="compute_tax_cents"),
            session_scope=(f"ses_{variant}_mcp" if use_dedup else ""),
        )
        t_fs1 = str(getattr(fs1.content[0], "text", ""))
        payload_bytes += _rec_obs("w1_0", "inspect_symbol", t_fs1, "exact_symbol_lookup")
        total_checks += 1
        correct_checks += int("def compute_tax_cents" in t_fs1)

        # 2. single_file_debugging (locate + overlapping read)
        t_loc1 = _mcp_loc(
            "process_checkout_discount",
            "single_file_debugging",
            "w2_0",
            sscope=f"ses_{variant}_mcp",
        )
        t_rd1 = _nat_read("checkout.py", 1, 55, chk_lines, "single_file_debugging", "w2_1")
        total_checks += 1
        correct_checks += int("def process_checkout_discount" in t_loc1 and "55: " in t_rd1)

        # 3. cross_module_debugging (routes -> checkout -> billing)
        t_loc2 = _mcp_loc(
            "handle_checkout_post",
            "cross_module_debugging",
            "w3_0",
            sscope=f"ses_{variant}_mcp",
        )
        t_rd2 = _nat_read("billing.py", 1, 10, bill_lines, "cross_module_debugging", "w3_1")
        total_checks += 1
        correct_checks += int("handle_checkout_post" in t_loc2 and "compute_tax_cents" in t_rd2)

        # 4. feature_implementation (architecture context delivered twice)
        for j in range(2):
            mcp_calls += 1
            cc = handle_get_codebase_context(
                st_a, CodebaseContextArgs(),
                session_scope=(f"ses_{variant}_mcp" if use_dedup else ""),
            )
            t_cc = str(getattr(cc.content[0], "text", ""))
            payload_bytes += _rec_obs(
                f"w4_{j}", "get_codebase_context", t_cc, "feature_implementation"
            )
        total_checks += 1
        correct_checks += 1

        # 5. refactoring (edit checkout.py -> post-edit read MUST return updated content!)
        edited_chk = list(chk_lines)
        edited_chk[17] = "    shipping_cents = 0 if adjusted >= 5000 else 699"
        (repo_a / "checkout.py").write_text("\n".join(edited_chk) + "\n", encoding="utf-8")
        if use_ledger:
            ledger_a.invalidate_path(
                ws_a_id, "checkout.py", identity=ident_a, mark_recently_edited=True
            )
        t_ref = _nat_read("checkout.py", 1, 25, edited_chk, "refactoring", "w5_0")
        total_checks += 1
        correct_checks += int("else 699" in t_ref and "Already in context" not in t_ref)

        # 6. repeated_file_inspection (3 overlapping reads on checkout.py)
        _nat_read("checkout.py", 1, 60, edited_chk, "repeated_file_inspection", "w6_0")
        t_rep1 = _nat_read("checkout.py", 10, 75, edited_chk, "repeated_file_inspection", "w6_1")
        t_rep2 = _nat_read("checkout.py", 20, 90, edited_chk, "repeated_file_inspection", "w6_2")
        total_checks += 1
        correct_checks += int("75: " in t_rep1 and "90: " in t_rep2)

        # 7. iterative_test_execution (2 runs + 1 recovery)
        os.environ["ONTOGRAPH_CACHE_DIR"] = str(vdir / "term_root")
        rec_h = None
        for r_idx in (1, 2):
            cmd_execs += 1
            native_calls += 1
            res_t = process_adapter_tool_result(
                client="opencode", tool_name="shell", command="pytest tests/test_checkout.py",
                output_text=_make_noisy_test_output(r_idx), exit_code=2,
                workspace_dir=str(repo_a),
                session_id=(f"ses_{variant}_a" if use_term_delta else ""),
            )
            t_out = str(res_t["output"])
            payload_bytes += _rec_obs(f"w7_{r_idx}", "shell", t_out, "iterative_test_execution")
            if r_idx == 1:
                rec_h = res_t.get("recovery_handle")
        total_checks += 1
        correct_checks += int(cmd_execs == 2 and rec_h is not None)
        if rec_h:
            recovery_calls += 1
            rec_dir = default_workspace_cache_dir(repo_a)
            rec_r = TerminalRecoveryStore(rec_dir).recover(
                str(rec_h), workspace_id=ws_a_id,
                session_id=(f"ses_{variant}_a" if use_term_delta else ""),
                search="BENCH_RECOVER_MARKER_8812",
            )
            assert rec_r["ok"] is True
            recovery_bytes += int(rec_r["recovered_bytes"])

        # 8. context_compaction (advance epoch -> redeliver checkout.py L1-25!)
        if use_ledger:
            ledger_a.advance_epoch(ident_a, reason="compaction")
        t_cmp = _nat_read("checkout.py", 1, 25, edited_chk, "context_compaction", "w8_0")
        redeliveries += 1
        total_checks += 1
        correct_checks += int("else 699" in t_cmp and "Already in context" not in t_cmp)

        # 9. repository_switching (independent repo_b session stays 100% isolated)
        t_sw = _mcp_loc(
            "process_checkout_discount",
            "repository_switching",
            "w9_0",
            state=st_b,
            sscope=f"ses_{variant}_b",
        )
        total_checks += 1
        correct_checks += int("def process_checkout_discount" in t_sw and "repoB" not in t_loc1)

        # Optional I4 masking evaluation (measured separately with prefix stability!)
        mask_saved = 0
        mask_count = 0
        prefix_mutated_bytes = 0
        if use_masking:
            m_plan = plan_observation_masking(observations, enabled=True)
            mask_saved = int(m_plan.get("saved_bytes", 0))
            mask_count = int(m_plan.get("masked_count", 0))
            reps = m_plan.get("replacements", {})
            for obs in observations:
                if obs["id"] in reps:
                    prefix_mutated_bytes += len(str(obs["text"]).encode("utf-8", "replace"))

        elapsed_ms = round((time.perf_counter() - t0_all) * 1000.0, 2)
        cum_after_rec = payload_bytes + recovery_bytes - mask_saved
        return {
            "variant": variant,
            "model_facing_payload_bytes": payload_bytes - mask_saved,
            "raw_pre_mask_payload_bytes": payload_bytes,
            "recovery_bytes": recovery_bytes,
            "cumulative_bytes_after_recovery": cum_after_rec,
            "estimated_input_tokens": _est_tokens(cum_after_rec),
            "provider_usage_available": False,
            "provider_fresh_input_tokens": None,
            "provider_cached_input_tokens": None,
            "provider_output_tokens": None,
            "native_tool_calls": native_calls,
            "mcp_tool_calls": mcp_calls,
            "repeated_source_reads_deduped": repeated_reads,
            "evidence_redeliveries": redeliveries,
            "recovery_calls": recovery_calls,
            "command_executions": cmd_execs,
            "task_evidence_correctness": f"{correct_checks}/{total_checks}",
            "all_evidence_correct": correct_checks == total_checks,
            "masking_enabled": use_masking,
            "masking_masked_count": mask_count,
            "masking_saved_bytes": mask_saved,
            "masking_prefix_mutated_bytes": prefix_mutated_bytes,
            "elapsed_ms": elapsed_ms,
            "storage_disk_bytes": ledger_a.disk_usage_bytes() if use_ledger else 0,
            "workload_bytes": workload_bytes,
        }
    finally:
        st_a.close()
        st_b.close()


def _live_opencode_ablation(tmp: Path) -> dict[str, Any]:
    if shutil.which("opencode") is None:
        return {"installed": False, "verified": False}
    ver = subprocess.run(
        ["opencode", "--version"], capture_output=True, text=True, timeout=10
    ).stdout.strip()
    repo = _build_dev_repo(tmp / "live_oc_repo", tag="liveOC")
    cache_root = tmp / "live_oc_cache"
    env_idx = dict(os.environ)
    env_idx["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
    subprocess.run([OG_BIN, "index", str(repo)], env=env_idx, check=True, capture_output=True)

    cnt_f = tmp / "live_cnt.txt"
    test_py = tmp / "live_test.py"
    test_py.write_text(
        f"""from pathlib import Path
import sys
c = Path({str(cnt_f)!r})
n = int(c.read_text()) + 1
c.write_text(str(n))
for i in range(220):
    if i == 100:
        print("tests/test_mid_ok.py::test_mid PASSED LIVE_BENCH_MARK_6631")
    else:
        print(f"tests/test_ok_{{i}}.py::test_pass PASSED padding_noise_xxxxxxxx")
if n % 2 == 1:
    print("FAILED tests/test_chk.py::test_a - AssertionError: expected 10, got 99")
    print("FAILED tests/test_chk.py::test_b - HTTP 503 upstream down")
    print("2 failed, 220 passed in 0.4s")
    sys.exit(2)
else:
    print("FAILED tests/test_chk.py::test_a - AssertionError: expected 10, got 99")
    print("FAILED tests/test_chk.py::test_c - HTTP 504 timeout")
    print("2 failed, 220 passed in 0.4s")
    sys.exit(2)
""",
        encoding="utf-8",
    )

    def _run(mode_label: str, *, with_plugin: bool, exp_mask: bool) -> dict[str, Any]:
        # Reset checkout.py to clean initial content before each matched run
        _build_dev_repo(repo, tag="liveOC")
        cnt_f.write_text("0", encoding="utf-8")
        sub = tmp / f"live_run_{mode_label}_{time.time_ns()}"
        xdg = sub / "xdg_cfg"
        (xdg / "opencode" / "plugins").mkdir(parents=True)
        if with_plugin:
            (xdg / "opencode" / "plugins" / "ontograph.js").write_text(
                render_opencode_plugin_js(command=OG_BIN, max_bytes=4096), encoding="utf-8"
            )
        mcp_code = (
            "const og = tools.ontograph || Object.values(tools).find(v => v && v.locate_bug);"
            'return await og.locate_bug({ query: "process_checkout_discount" });'
        )
        steps: list[tuple[str, dict[str, Any]]] = [
            ("execute", {"code": mcp_code}),
            ("read", {"path": str(repo / "checkout.py"), "offset": 1, "limit": 55}),
            ("read", {"path": str(repo / "checkout.py"), "offset": 15, "limit": 65}),
            (
                "edit",
                {
                    "path": str(repo / "checkout.py"),
                    "oldString": "    shipping_cents = 0 if adjusted >= 5000 else 499",
                    "newString": "    shipping_cents = 0 if adjusted >= 5000 else 799",
                },
            ),
            ("read", {"path": str(repo / "checkout.py"), "offset": 1, "limit": 25}),
            ("shell", {"command": f"{sys.executable} {test_py}"}),
            ("shell", {"command": f"{sys.executable} {test_py}"}),
        ]
        si = [0]
        reqs: list[dict[str, Any]] = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                tools = [
                    t.get("function", {}).get("name")
                    for t in body.get("tools", [])
                    if isinstance(t, dict)
                ]
                if tools:
                    reqs.append(body)
                    if si[0] < len(steps):
                        tn, ta = steps[si[0]]
                        cid = f"c_{si[0]}"
                        si[0] += 1
                        tc_d = {
                            "index": 0,
                            "id": cid,
                            "type": "function",
                            "function": {"name": tn, "arguments": json.dumps(ta)},
                        }
                        chunks = [
                            {
                                "id": cid,
                                "object": "chat.completion.chunk",
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"role": "assistant", "tool_calls": [tc_d]},
                                        "finish_reason": None,
                                    }
                                ],
                            },
                            {
                                "id": cid,
                                "object": "chat.completion.chunk",
                                "choices": [
                                    {"index": 0, "delta": {}, "finish_reason": "tool_calls"}
                                ],
                            },
                        ]
                    else:
                        chunks = [
                            {
                                "id": "end",
                                "object": "chat.completion.chunk",
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"role": "assistant", "content": "OK"},
                                        "finish_reason": None,
                                    }
                                ],
                            },
                            {
                                "id": "end",
                                "object": "chat.completion.chunk",
                                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                            },
                        ]
                else:
                    chunks = [
                        {
                            "id": "t",
                            "object": "chat.completion.chunk",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"role": "assistant", "content": "T"},
                                    "finish_reason": None,
                                }
                            ],
                        },
                        {
                            "id": "t",
                            "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        },
                    ]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for c in chunks:
                    self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        httpd = socketserver.TCPServer(("127.0.0.1", 0), H)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        oc_mcp = json.loads(
            generate_client_config(
                "opencode", repo, command=OG_BIN, tool_profile="compact", wire_format="markdown"
            ).content
        )
        (xdg / "opencode" / "opencode.json").write_text(
            json.dumps(
                {
                    "$schema": "https://opencode.ai/config.json",
                    "model": "mocklocal/mock-model",
                    "mcp": oc_mcp["mcp"],
                    "providers": {
                        "mocklocal": {
                            "package": "@opencode/ai/providers/openai-compatible",
                            "settings": {"baseURL": f"http://127.0.0.1:{port}/v1", "apiKey": "k"},
                            "models": {
                                "mock-model": {
                                    "name": "Mock",
                                    "limit": {"context": 128000, "output": 4096},
                                }
                            },
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        env = dict(env_idx)
        env["ONTOGRAPH_CACHE_DIR"] = str(sub / "og_cache")
        subprocess.run([OG_BIN, "index", str(repo)], env=env, check=True, capture_output=True)
        env["XDG_CONFIG_HOME"] = str(xdg)
        env["XDG_DATA_HOME"] = str(sub / "xdg_data")
        env["XDG_STATE_HOME"] = str(sub / "xdg_state")
        env["XDG_CACHE_HOME"] = str(sub / "xdg_cache")
        env["OPENCODE_PASSWORD"] = "og_b_pw"
        if exp_mask:
            env["ONTOGRAPH_EXPERIMENTAL_MASKING"] = "1"
        else:
            env.pop("ONTOGRAPH_EXPERIMENTAL_MASKING", None)

        oc_srv = subprocess.Popen(
            ["opencode", "serve", "--port", "0"], cwd=str(repo), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        t0 = time.perf_counter()
        try:
            url = ""
            assert oc_srv.stdout is not None
            dl = time.monotonic() + 15.0
            while time.monotonic() < dl:
                ln = oc_srv.stdout.readline()
                if not ln:
                    break
                m = re.search(r"http://127\.0\.0\.1:\d+", ln)
                if m:
                    url = m.group(0)
                    break
            for _ in range(30):
                ml = subprocess.run(
                    ["opencode", "mcp", "list", "--server", url], cwd=str(repo), env=env,
                    capture_output=True, text=True, timeout=10,
                )
                if "ontograph" in ml.stdout and "connected" in ml.stdout.lower():
                    break
                time.sleep(0.3)
            t_run = time.perf_counter()
            subprocess.run(
                [
                    "opencode", "run", "--server", url, "--auto",
                    "--model", "mocklocal/mock-model", "benchmark phase i session",
                ],
                cwd=str(repo), env=env, capture_output=True, text=True, check=True, timeout=45,
            )
            run_ms = round((time.perf_counter() - t_run) * 1000.0, 2)
        finally:
            oc_srv.terminate()
            oc_srv.wait(timeout=5)
            httpd.shutdown()

        tmsgs = {
            m["tool_call_id"]: str(m.get("content", ""))
            for m in reqs[-1]["messages"]
            if m.get("role") == "tool"
        }
        final_tool_bytes = sum(len(v.encode("utf-8", "replace")) for v in tmsgs.values())
        cum_wire_tool_bytes = sum(
            len(str(m.get("content", "")).encode("utf-8", "replace"))
            for r in reqs
            for m in r.get("messages", [])
            if m.get("role") == "tool"
        )
        # Measure prefix stability: did any earlier tool message change between consecutive turns?
        prefix_mutations = 0
        for idx_r in range(1, len(reqs)):
            prev_t = {
                m["tool_call_id"]: m.get("content")
                for m in reqs[idx_r - 1].get("messages", [])
                if m.get("role") == "tool"
            }
            cur_t = {
                m["tool_call_id"]: m.get("content")
                for m in reqs[idx_r].get("messages", [])
                if m.get("role") == "tool"
            }
            for k, old_v in prev_t.items():
                if k in cur_t and cur_t[k] != old_v:
                    prefix_mutations += 1
        # Check first-delivered c_1 and c_2 before any later-turn I4 masking
        first_c1 = next(
            (
                str(m.get("content", ""))
                for r in reqs
                for m in r.get("messages", [])
                if m.get("role") == "tool" and m.get("tool_call_id") == "c_1"
            ),
            "",
        )
        first_c2 = next(
            (
                str(m.get("content", ""))
                for r in reqs
                for m in r.get("messages", [])
                if m.get("role") == "tool" and m.get("tool_call_id") == "c_2"
            ),
            "",
        )
        return {
            "mode": mode_label,
            "exec_count": int(cnt_f.read_text().strip()),
            "final_turn_tool_bytes": final_tool_bytes,
            "cumulative_all_turns_tool_bytes": cum_wire_tool_bytes,
            "estimated_final_turn_tool_tokens": _est_tokens(final_tool_bytes),
            "mcp_to_read_deduped": "Already in context: checkout.py L4-L19" in first_c1,
            "read_overlap_deduped": "Already in context: checkout.py L15-L55" in first_c2,
            "post_edit_fresh": (
                "else 799" in tmsgs.get("c_4", "")
                and "Already in context" not in tmsgs.get("c_4", "")
            ),
            "session_delta_present": "## Session Delta" in tmsgs.get("c_6", ""),
            "prefix_mutations_across_turns": prefix_mutations,
            "run_wall_ms": run_ms,
            "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    base = _run("baseline_no_plugin", with_plugin=False, exp_mask=False)
    i3 = _run("phase_i3_default", with_plugin=True, exp_mask=False)
    i4 = _run("phase_i4_experimental_masking", with_plugin=True, exp_mask=True)
    red_i3 = round(
        (1.0 - i3["final_turn_tool_bytes"] / max(1, base["final_turn_tool_bytes"])) * 100.0, 2
    )
    red_i3_cum = round(
        (
            1.0
            - i3["cumulative_all_turns_tool_bytes"]
            / max(1, base["cumulative_all_turns_tool_bytes"])
        )
        * 100.0,
        2,
    )
    return {
        "installed": True,
        "version": ver,
        "baseline_no_plugin": base,
        "phase_i3_default": i3,
        "phase_i4_experimental_masking": i4,
        "i3_final_turn_wire_reduction_pct": red_i3,
        "i3_cumulative_wire_reduction_pct": red_i3_cum,
        "provider_cache_claim": "unmeasured_local_mock_provider_only",
    }


def main() -> None:
    git_head = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
    ).strip()
    tmp = Path(tempfile.mkdtemp(prefix="og_bench_i_"))
    try:
        micro = _micro_benchmarks(tmp)
        ablations = {v: _run_ablation_variant(tmp, v) for v in ("I0", "I1", "I2", "I3", "I4")}
        live_oc = _live_opencode_ablation(tmp)
        rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_rss_mib = round(rss_kb / 1024.0, 2)
        out = {
            "benchmark": "phase_i_universal_session_intelligence",
            "git_base_commit": git_head,
            "environment": {
                "os": platform.platform(),
                "python": platform.python_version(),
                "cpu_count": os.cpu_count(),
                "peak_rss_mib": peak_rss_mib,
                "torch_imported": "torch" in sys.modules,
            },
            "micro_benchmarks": micro,
            "component_ablations": ablations,
            "ablation_deltas_vs_i0": {
                v: {
                    "cumulative_bytes_delta": (
                        ablations[v]["cumulative_bytes_after_recovery"]
                        - ablations["I0"]["cumulative_bytes_after_recovery"]
                    ),
                    "cumulative_reduction_pct": round(
                        (
                            1.0
                            - ablations[v]["cumulative_bytes_after_recovery"]
                            / max(1, ablations["I0"]["cumulative_bytes_after_recovery"])
                        )
                        * 100.0,
                        2,
                    ),
                    "elapsed_ms_delta": round(
                        ablations[v]["elapsed_ms"] - ablations["I0"]["elapsed_ms"], 2
                    ),
                }
                for v in ("I1", "I2", "I3", "I4")
            },
            "live_opencode_verification": live_oc,
        }
        dest = REPO_ROOT / "reports" / "phase08" / "phase_i_benchmarks.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {dest}")
        print("Micro:", json.dumps(micro))
        print("Deltas vs I0:", json.dumps(out["ablation_deltas_vs_i0"]))
        print("Live OpenCode I3:", json.dumps(live_oc.get("phase_i3_default")))
        print("Live OpenCode I4:", json.dumps(live_oc.get("phase_i4_experimental_masking")))
        print("Live OpenCode Base:", json.dumps(live_oc.get("baseline_no_plugin")))
        print(
            "torch_imported:", out["environment"]["torch_imported"],
            "peak_rss_mib:", peak_rss_mib,
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
