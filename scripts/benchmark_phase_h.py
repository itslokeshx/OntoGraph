"""Reproducible Phase H live client verification and adapter overhead benchmark."""

from __future__ import annotations

import concurrent.futures
import http.server
import json
import math
import os
import platform
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ontograph.intelligence.adapters import (
    HOST_CAPABILITIES,
    classify_tool_eligibility,
    process_adapter_tool_result,
    render_opencode_plugin_js,
)
from ontograph.mcp.client_configs import ALL_CLIENTS, generate_client_config

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = REPO_ROOT / "reports" / "phase08" / "phase_h_benchmarks.json"
OG_BIN = str((REPO_ROOT / ".venv" / "bin" / "ontograph").resolve())


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil((p / 100.0) * len(s))) - 1))
    return round(s[idx], 3)


def _measure_hook_breakdown(tmp: Path) -> dict[str, Any]:
    ws = tmp / "hook_ws"
    ws.mkdir(parents=True, exist_ok=True)
    cache_root = tmp / "hook_cache"
    env = dict(os.environ)
    env["ONTOGRAPH_CACHE_DIR"] = str(cache_root)

    noisy_text = (
        "=== test session starts ===\n"
        + "".join(
            f"tests/test_ok_{i}.py::test_pass PASSED ONTOGRAPH_OMIT_8812\n" for i in range(340)
        )
        + "FAILED tests/test_bill.py::test_a - AssertionError: expected 8000, got 9980\n"
        + "FAILED tests/test_bill.py::test_a - AssertionError: expected 0, got 4\n"
        + "2026-01-01T10:01:00Z ERROR req_id=1 HTTP 500 failed\n"
        + "2026-01-01T10:01:01Z ERROR req_id=2 HTTP 503 unavailable\n"
        + "2 failed, 340 passed in 1.2s\n"
    )
    ordinary_text = "".join(
        f"record_{i:04d} processed alpha_{i} hash_{i * 19:06d}\n" for i in range(300)
    )
    short_ok = "src/app.py\nsrc/util.py\n"
    short_secret = "OPENAI_API_KEY=sk-proj-BENCHSHORT9988776655443322\n"

    # 1. Pure in-process classification latency
    cls_times: list[float] = []
    for _ in range(50):
        t0 = time.perf_counter()
        classify_tool_eligibility(
            tool_name="shell", command="pytest", output_bytes=noisy_text.encode()
        )
        cls_times.append((time.perf_counter() - t0) * 1000.0)

    # 2. Pure in-process compression + recovery storage latency
    inproc_times: list[float] = []
    os.environ["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
    try:
        for i in range(5):
            t0 = time.perf_counter()
            res_in = process_adapter_tool_result(
                client="opencode",
                tool_name="shell",
                command="pytest",
                output_text=noisy_text,
                exit_code=1,
                workspace_dir=str(ws),
                session_id=f"bench_inproc_{i}",
            )
            inproc_times.append((time.perf_counter() - t0) * 1000.0)
    finally:
        os.environ.pop("ONTOGRAPH_CACHE_DIR", None)

    # 3. Full subprocess `ontograph hook --client opencode` spawn + compression + recovery
    def _spawn_hook(label: str, text: str, sid: str) -> tuple[float, dict[str, Any]]:
        payload = json.dumps(
            {
                "tool": "shell",
                "command": "pytest",
                "output": text,
                "exit_code": 1,
                "workspace": str(ws),
                "session_id": sid,
                "metadata": {},
            }
        ).encode("utf-8")
        t0 = time.perf_counter()
        p = subprocess.run(
            [OG_BIN, "hook", "--client", "opencode", "--max-bytes", "4096"],
            input=payload,
            capture_output=True,
            env=env,
            timeout=15,
            check=True,
        )
        ms = (time.perf_counter() - t0) * 1000.0
        return ms, dict(json.loads(p.stdout.decode("utf-8")))

    spawn_noisy: list[float] = []
    spawn_ordinary: list[float] = []
    spawn_short_secret: list[float] = []
    spawn_short_ok: list[float] = []
    last_noisy: dict[str, Any] = {}
    last_ordinary: dict[str, Any] = {}
    for i in range(5):
        m1, last_noisy = _spawn_hook("noisy", noisy_text, f"s_n_{i}")
        spawn_noisy.append(m1)
        m2, last_ordinary = _spawn_hook("ord", ordinary_text, f"s_o_{i}")
        spawn_ordinary.append(m2)
        m3, _ = _spawn_hook("ssec", short_secret, f"s_sec_{i}")
        spawn_short_secret.append(m3)
        m4, _ = _spawn_hook("sok", short_ok, f"s_ok_{i}")
        spawn_short_ok.append(m4)

    # 4. Concurrent 4-way subprocess hook calls (SQLite WAL contention safety)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(_spawn_hook, f"c{i}", noisy_text, f"s_conc_{i}") for i in range(4)
        ]
        conc_res = [f.result() for f in futs]
    conc_ok = all(r[1].get("ok") is True and r[1].get("modified") is True for r in conc_res)

    return {
        "inprocess_classify_ms_p50": _pct(cls_times, 50),
        "inprocess_compress_and_recovery_ms_p50": _pct(inproc_times, 50),
        "inprocess_compress_and_recovery_ms_p95": _pct(inproc_times, 95),
        "subprocess_hook_noisy_ms_p50": _pct(spawn_noisy, 50),
        "subprocess_hook_noisy_ms_p95": _pct(spawn_noisy, 95),
        "subprocess_hook_ordinary_ms_p50": _pct(spawn_ordinary, 50),
        "subprocess_hook_short_secret_ms_p50": _pct(spawn_short_secret, 50),
        "subprocess_hook_short_benign_if_invoked_ms_p50": _pct(spawn_short_ok, 50),
        "estimated_python_startup_ms_p50": round(
            max(0.0, _pct(spawn_noisy, 50) - _pct(inproc_times, 50)), 3
        ),
        "concurrent_4_hooks_all_ok": conc_ok,
        "concurrent_4_hooks_ms_max": round(max(r[0] for r in conc_res), 3),
        "noisy_raw_bytes": len(noisy_text.encode()),
        "noisy_output_bytes": int(last_noisy.get("output_bytes", 0)),
        "noisy_reduction_pct": float(last_noisy.get("reduction_pct", 0.0)),
        "ordinary_raw_bytes": len(ordinary_text.encode()),
        "ordinary_output_bytes": int(last_ordinary.get("output_bytes", 0)),
        "ordinary_reduction_pct": float(last_ordinary.get("reduction_pct", 0.0)),
        "inproc_last_recovery_handle": bool(res_in.get("recovery_handle")),
    }


def _live_opencode_benchmark(tmp: Path) -> dict[str, Any]:
    if shutil.which("opencode") is None:
        return {"installed": False, "verified": False}
    ver = subprocess.run(
        ["opencode", "--version"], capture_output=True, text=True, timeout=10
    ).stdout.strip()

    ws = tmp / "oc_repo"
    ws.mkdir(parents=True, exist_ok=True)
    cache_root = tmp / "oc_cache"
    (ws / "calc.py").write_text("def mul(a: int, b: int) -> int:\n    return a * b\n")
    (ws / "large_src.py").write_text(
        "".join(f"def fn_{i}() -> int:\n    return {i}  # READ_KEEP_{i}\n" for i in range(110))
    )
    cnt_f = tmp / "oc_exec_count.txt"
    cnt_f.write_text("0")
    noisy_py = tmp / "oc_noisy.py"
    noisy_py.write_text(
        f"""from pathlib import Path
import sys
c = Path({str(cnt_f)!r})
c.write_text(str(int(c.read_text()) + 1))
print("=== test session starts ===")
for i in range(320):
    print(f"tests/test_ok_{{i}}.py::test_pass PASSED ONTOGRAPH_OMITTED_NOISE_9941")
print("FAILED tests/test_pay.py::test_sum - AssertionError: expected 8000, got 9980")
print("FAILED tests/test_pay.py::test_sum - AssertionError: expected 0, got 4")
print("2026-01-01T10:01:00Z ERROR req_id=1 HTTP 500 upstream error")
print("2026-01-01T10:01:01Z ERROR req_id=2 HTTP 502 bad gateway")
print("2026-01-01T10:01:02Z ERROR req_id=3 HTTP 503 unavailable")
print("2026-01-01T10:01:03Z ERROR req_id=4 HTTP 504 timeout")
for i in range(20):
    print(f"tests/test_post_{{i}}.py::test_pass PASSED")
print("2 failed, 340 passed in 0.98s")
sys.exit(2)
"""
    )

    env_base = dict(os.environ)
    env_base["ONTOGRAPH_CACHE_DIR"] = str(cache_root)
    subprocess.run([OG_BIN, "index", str(ws)], env=env_base, check=True, capture_output=True)

    def _run_session(
        *, with_plugin: bool, broken_plugin: bool, steps_list: list[tuple[str, dict[str, Any]]]
    ) -> dict[str, Any]:
        sub_td = tmp / f"oc_run_{with_plugin}_{broken_plugin}_{time.time_ns()}"
        xdg_cfg = sub_td / "xdg_cfg"
        (xdg_cfg / "opencode" / "plugins").mkdir(parents=True)
        if with_plugin:
            cmd_path = "/nonexistent/ontograph_broken_bin" if broken_plugin else OG_BIN
            (xdg_cfg / "opencode" / "plugins" / "ontograph.js").write_text(
                render_opencode_plugin_js(command=cmd_path, max_bytes=4096), encoding="utf-8"
            )

        idx = [0]
        reqs: list[dict[str, Any]] = []

        class MockLLM(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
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
                    if idx[0] < len(steps_list):
                        tname, targs = steps_list[idx[0]]
                        if tname == "read":
                            tdef = next(
                                (
                                    t
                                    for t in body["tools"]
                                    if t.get("function", {}).get("name") == "read"
                                ),
                                None,
                            )
                            props = tdef["function"]["parameters"]["properties"] if tdef else {}
                            pk = (
                                "filePath"
                                if "filePath" in props
                                else ("path" if "path" in props else next(iter(props)))
                            )
                            targs = {pk: targs["filePath"]}
                        cid = f"call_{idx[0]}"
                        idx[0] += 1
                        chunks = [
                            {
                                "id": f"c_{cid}",
                                "object": "chat.completion.chunk",
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {
                                            "role": "assistant",
                                            "tool_calls": [
                                                {
                                                    "index": 0,
                                                    "id": cid,
                                                    "type": "function",
                                                    "function": {
                                                        "name": tname,
                                                        "arguments": json.dumps(targs),
                                                    },
                                                }
                                            ],
                                        },
                                        "finish_reason": None,
                                    }
                                ],
                            },
                            {
                                "id": f"c_{cid}",
                                "object": "chat.completion.chunk",
                                "choices": [
                                    {"index": 0, "delta": {}, "finish_reason": "tool_calls"}
                                ],
                            },
                        ]
                    else:
                        chunks = [
                            {
                                "id": "c_end",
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
                                "id": "c_end",
                                "object": "chat.completion.chunk",
                                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                            },
                        ]
                else:
                    chunks = [
                        {
                            "id": "c_t",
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
                            "id": "c_t",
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

        httpd = socketserver.TCPServer(("127.0.0.1", 0), MockLLM)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        oc_mcp = json.loads(
            generate_client_config(
                "opencode", ws, command=OG_BIN, tool_profile="compact", wire_format="markdown"
            ).content
        )
        (xdg_cfg / "opencode" / "opencode.json").write_text(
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
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        env = dict(env_base)
        env["XDG_CONFIG_HOME"] = str(xdg_cfg)
        env["XDG_DATA_HOME"] = str(sub_td / "xdg_data")
        env["XDG_STATE_HOME"] = str(sub_td / "xdg_state")
        env["XDG_CACHE_HOME"] = str(sub_td / "xdg_cache")
        env["OPENCODE_PASSWORD"] = "og_bench_pw"

        mcp_connected = False
        srv = subprocess.Popen(
            ["opencode", "serve", "--port", "0"],
            cwd=str(ws),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        srv_url = None
        try:
            assert srv.stdout is not None
            for _ in range(30):
                ln = srv.stdout.readline()
                if not ln:
                    break
                m = re.search(r"http://[^\s]+", ln)
                if m:
                    srv_url = m.group(0).rstrip("/")
                    break
            assert srv_url
            for _ in range(14):
                time.sleep(0.4)
                pm = subprocess.run(
                    ["opencode", "mcp", "list", "--server", srv_url],
                    cwd=str(ws),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if "ontograph" in pm.stdout and "connected" in pm.stdout.lower():
                    mcp_connected = True
                    break
            t0 = time.perf_counter()
            proc = subprocess.run(
                [
                    "opencode",
                    "run",
                    "--server",
                    srv_url,
                    "--auto",
                    "--model",
                    "mocklocal/mock-model",
                    "Run checks",
                ],
                cwd=str(ws),
                env=env,
                capture_output=True,
                text=True,
                timeout=45,
            )
            wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        finally:
            srv.terminate()
            srv.wait(timeout=5)
            httpd.shutdown()
        tmsgs = {
            m["tool_call_id"]: str(m.get("content", ""))
            for m in (reqs[-1]["messages"] if reqs else [])
            if m.get("role") == "tool"
        }
        return {
            "rc": proc.returncode,
            "wall_ms": wall_ms,
            "mcp_connected": mcp_connected,
            "tool_msgs": tmsgs,
        }

    # Baseline (no OntoGraph plugin) vs Adapter (with OntoGraph plugin)
    steps_main: list[tuple[str, dict[str, Any]]] = [
        ("shell", {"command": f"{sys.executable} {noisy_py}"}),
        ("shell", {"command": "echo SMALL_OK_1"}),
        ("shell", {"command": "echo 'OPENAI_API_KEY=sk-proj-LIVEOCSECRET998877665544'"}),
        ("read", {"filePath": str(ws / "large_src.py")}),
    ]
    cnt_f.write_text("0")
    base = _run_session(with_plugin=False, broken_plugin=False, steps_list=steps_main)
    cnt_f.write_text("0")
    adap = _run_session(with_plugin=True, broken_plugin=False, steps_list=steps_main)
    exec_cnt = int(cnt_f.read_text().strip())

    # Recovery verification
    m0_base = base["tool_msgs"]["call_0"]
    m0_adap = adap["tool_msgs"]["call_0"]
    hm = re.search(
        r"`ontograph recover (trun_[A-Za-z0-9_-]+)(?: --session ([A-Za-z0-9_.-]+))?`", m0_adap
    )
    rec_ok = False
    rec_bytes = 0
    if hm:
        h_tok, sid = hm.group(1), hm.group(2) or ""
        pr = subprocess.run(
            [
                OG_BIN,
                "recover",
                h_tok,
                "--workspace",
                str(ws),
                "--session",
                sid,
                "--search",
                "ONTOGRAPH_OMITTED_NOISE_9941",
                "--json",
            ],
            env=env_base,
            capture_output=True,
            text=True,
            check=True,
        )
        robj = json.loads(pr.stdout)
        rec_ok = bool(
            robj.get("ok") and "ONTOGRAPH_OMITTED_NOISE_9941" in str(robj.get("markdown"))
        )
        rec_bytes = int(robj.get("recovered_bytes", 0))
    exec_cnt_post_rec = int(cnt_f.read_text().strip())

    # Broken adapter resilience
    brk = _run_session(
        with_plugin=True,
        broken_plugin=True,
        steps_list=[
            ("shell", {"command": "python3 -c \"print('BRK_OK ' + 'x'*2500)\""}),
            ("shell", {"command": "echo 'OPENAI_API_KEY=sk-proj-BRKSECRET998877665544'"}),
        ],
    )

    b0 = len(m0_base.encode("utf-8"))
    a0 = len(m0_adap.encode("utf-8"))
    return {
        "installed": True,
        "version": ver,
        "mcp_connected": adap["mcp_connected"],
        "exec_count_run": exec_cnt,
        "exec_count_after_recover": exec_cnt_post_rec,
        "exit_code_2_preserved": "Exit code: 2" in m0_adap,
        "baseline_noisy_model_bytes": b0,
        "adapter_noisy_model_bytes": a0,
        "noisy_model_reduction_pct": round((1.0 - a0 / max(1, b0)) * 100.0, 2),
        "omitted_noise_absent_on_wire": "ONTOGRAPH_OMITTED_NOISE_9941" not in m0_adap,
        "all_6_diagnostics_preserved": all(
            tok in m0_adap
            for tok in (
                "HTTP 500",
                "HTTP 502",
                "HTTP 503",
                "HTTP 504",
                "expected 8000, got 9980",
                "expected 0, got 4",
            )
        ),
        "recovery_ok": rec_ok,
        "recovery_bytes": rec_bytes,
        "cumulative_with_recovery_reduction_pct": round(
            (1.0 - (a0 + rec_bytes) / max(1, b0)) * 100.0, 2
        ),
        "small_benign_bypass_exact": "SMALL_OK_1" in adap["tool_msgs"]["call_1"]
        and "# Compressed Output" not in adap["tool_msgs"]["call_1"],
        "short_secret_redacted_on_wire": "sk-proj-LIVEOCSECRET998877665544"
        not in adap["tool_msgs"]["call_2"]
        and "[REDACTED" in adap["tool_msgs"]["call_2"],
        "native_read_uncompressed": "# Compressed Output" not in adap["tool_msgs"]["call_3"]
        and "READ_KEEP_0" in adap["tool_msgs"]["call_3"],
        "broken_adapter_session_ok": brk["rc"] == 0
        and "BRK_OK" in brk["tool_msgs"].get("call_0", "")
        and "sk-proj-BRKSECRET998877665544" not in brk["tool_msgs"].get("call_1", ""),
        "baseline_session_wall_ms": base["wall_ms"],
        "adapter_session_wall_ms": adap["wall_ms"],
        "added_session_wall_ms": round(adap["wall_ms"] - base["wall_ms"], 2),
    }


def _verify_other_local_clients(tmp: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    ws = tmp / "other_ws"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "a.py").write_text("x = 1\n")

    # Antigravity (agy)
    agy_bin = shutil.which("agy")
    if agy_bin:
        ver = subprocess.run([agy_bin, "--version"], capture_output=True, text=True).stdout.strip()
        cfg = generate_client_config("antigravity", ws, command=OG_BIN)
        parsed = json.loads(cfg.content)
        out["antigravity"] = {
            "installed": True,
            "version": ver,
            "mcp_schema_valid": "ontograph" in parsed.get("mcpServers", {}),
            "native_output_replacement": "unsupported:PostToolUse_omits_tool_output",
        }
    else:
        out["antigravity"] = {"installed": False}

    # VS Code (code)
    code_bin = shutil.which("code")
    if code_bin:
        ver = (
            subprocess.run([code_bin, "--version"], capture_output=True, text=True)
            .stdout.splitlines()[0]
            .strip()
        )
        cfg_p = json.loads(
            generate_client_config("vscode", ws, command=OG_BIN, scope="project").content
        )
        cfg_g = json.loads(
            generate_client_config("vscode", ws, command=OG_BIN, scope="global").content
        )
        out["vscode"] = {
            "installed": True,
            "version": ver,
            "project_schema_valid": "ontograph" in cfg_p.get("servers", {}),
            "global_copilot_schema_valid": "ontograph" in cfg_g.get("mcpServers", {}),
            "native_output_replacement": "unsupported:postToolUse_cannot_replace_output",
        }
    else:
        out["vscode"] = {"installed": False}

    # Bundled Codex CLI (`codex mcp list` in isolated CODEX_HOME)
    codex_bin = shutil.which("codex")
    if not codex_bin:
        ext_root = Path("~/.vscode/extensions").expanduser()
        if ext_root.is_dir():
            hits = list(ext_root.glob("openai.chatgpt-*/bin/*/codex"))
            if hits:
                codex_bin = str(hits[0])
    if codex_bin:
        ver = subprocess.run(
            [codex_bin, "--version"], capture_output=True, text=True
        ).stdout.strip()
        chome = tmp / "codex_home"
        chome.mkdir(parents=True, exist_ok=True)
        cfg_c = generate_client_config("codex", ws, command=OG_BIN)
        (chome / "config.toml").write_text(cfg_c.content + "\n", encoding="utf-8")
        cenv = dict(os.environ)
        cenv["CODEX_HOME"] = str(chome)
        p_ml = subprocess.run(
            [codex_bin, "mcp", "list"], env=cenv, capture_output=True, text=True, timeout=15
        )
        out["codex"] = {
            "installed": True,
            "version": ver,
            "cli_mcp_list_rc": p_ml.returncode,
            "cli_mcp_list_recognized_ontograph": "ontograph" in p_ml.stdout,
            "native_output_replacement": "unsupported:PostToolUse_omits_updatedToolOutput",
        }
    else:
        out["codex"] = {"installed": False}

    # Validate config generation for all 13 clients
    all_cfg_ok = True
    for cid in ALL_CLIENTS:
        c = generate_client_config(cid, ws, command=OG_BIN)
        if not c.content.strip():
            all_cfg_ok = False
    out["all_13_clients_config_generated"] = all_cfg_ok
    out["capability_matrix"] = {cid: HOST_CAPABILITIES[cid].to_dict() for cid in ALL_CLIENTS}
    return out


def main() -> int:
    head = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="og_bench_h_") as td:
        tmp = Path(td)
        hook_bd = _measure_hook_breakdown(tmp)
        oc_live = _live_opencode_benchmark(tmp)
        others = _verify_other_local_clients(tmp)

    report: dict[str, Any] = {
        "benchmark": "phase_h_universal_agent_integration",
        "git_head": head,
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
        },
        "hook_overhead_breakdown": hook_bd,
        "opencode_live_model_delivery": oc_live,
        "other_clients_verification": others,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"hook_overhead_breakdown": hook_bd, "opencode_live": oc_live}, indent=2))
    print(
        "OTHER LOCAL CLIENTS:",
        json.dumps(
            {k: v for k, v in others.items() if k != "capability_matrix"}, indent=2
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
