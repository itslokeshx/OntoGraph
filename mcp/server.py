"""
BugPilot Dual-Protocol Server: HTTP REST + MCP JSON-RPC + SSE Streaming.
Enhanced with Fine-Grained AST Statement & Expression Pinpointing (using dedented AST traversal).
"""

import time
import os
import json
import ast
import textwrap
import asyncio
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import Any, Dict

from graph_engine import RepositoryGraphExtractor
from gnn_model import HetFLNeuralEngine
from pruner import ContextPruner

app = FastAPI(title="BugPilot Universal MCP Daemon", version="1.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

neural_engine = HetFLNeuralEngine()

def find_exact_faulty_expression(file_path: str, start_line: int, end_line: int, error_trace: str) -> dict:
    """Uses AST walking to pinpoint the exact suspicious statement/line within a method."""
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
        method_lines = lines[start_line - 1 : end_line]
        method_code = textwrap.dedent("".join(method_lines))
        tree = ast.parse(method_code)
    except Exception:
        return {}

    err_lower = error_trace.lower()
    for node in ast.walk(tree):
        # 1. ZeroDivisionError -> pinpoint division BinOp
        if "zerodivision" in err_lower or "division by zero" in err_lower or "divide" in err_lower or "division" in err_lower:
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                actual_line = start_line + node.lineno - 1
                expr_text = lines[actual_line - 1].strip() if actual_line <= len(lines) else ""
                return {
                    "exact_suspicious_line": actual_line,
                    "fault_type": "ZeroDivisionError (Division Expression)",
                    "faulty_expression": expr_text
                }
        # 2. AttributeError -> pinpoint attribute access
        elif "attributeerror" in err_lower:
            if isinstance(node, ast.Attribute):
                actual_line = start_line + node.lineno - 1
                expr_text = lines[actual_line - 1].strip() if actual_line <= len(lines) else ""
                return {
                    "exact_suspicious_line": actual_line,
                    "fault_type": "AttributeError (Attribute Access)",
                    "faulty_expression": expr_text
                }
        # 3. KeyError / IndexError -> pinpoint subscript access
        elif "keyerror" in err_lower or "indexerror" in err_lower:
            if isinstance(node, ast.Subscript):
                actual_line = start_line + node.lineno - 1
                expr_text = lines[actual_line - 1].strip() if actual_line <= len(lines) else ""
                return {
                    "exact_suspicious_line": actual_line,
                    "fault_type": "Key/Index Subscript Access",
                    "faulty_expression": expr_text
                }

    return {}

def run_bugpilot_pipeline(repo_path: str, error_trace: str, top_k: int = 2):
    start_time = time.time()
    repo_path = os.path.abspath(repo_path)
    extractor = RepositoryGraphExtractor(repo_path)
    methods = extractor.extract()

    if not methods:
        return {
            "status": "ERROR",
            "message": f"No python functions found in {repo_path}"
        }

    ranked = neural_engine.rank_suspicious_methods(methods, extractor.call_edges, error_trace)
    pruner = ContextPruner(repo_path)
    pruned_context, telemetry = pruner.prune_repository(ranked, top_k=top_k)

    elapsed_ms = round((time.time() - start_time) * 1000, 2)
    telemetry["gnn_latency_ms"] = elapsed_ms

    top_candidates = []
    for i, (name, score, m) in enumerate(ranked[:top_k]):
        cand = {
            "rank": i + 1,
            "method": name,
            "suspiciousness": f"{round(score * 100, 1)}%",
            "file": m.file_path,
            "method_line_range": [m.start_line, m.end_line]
        }
        full_fpath = os.path.join(repo_path, m.file_path)
        expr_info = find_exact_faulty_expression(full_fpath, m.start_line, m.end_line, error_trace)
        if expr_info:
            cand.update(expr_info)
        top_candidates.append(cand)

    return {
        "status": "SUCCESS",
        "top_candidates": top_candidates,
        "pruned_code_context": pruned_context,
        "telemetry": telemetry
    }

def handle_jsonrpc(req_data: dict) -> dict:
    method = req_data.get("method")
    msg_id = req_data.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "bugpilot", "version": "1.1.0"}
            }
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "tools": [
                    {
                        "name": "bugpilot_localize_and_prune",
                        "description": "Uses Graph Neural Network fault localization to pinpoint suspicious functions in a repository down to the exact statement line, returning an AST-pruned code context slice under a strict token budget.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "repo_path": {"type": "string", "description": "Root path of repository."},
                                "error_trace": {"type": "string", "description": "Failing test error message or crash trace."},
                                "top_k": {"type": "integer", "description": "Number of top suspicious functions to retain.", "default": 2}
                            },
                            "required": []
                        }
                    }
                ]
            }
        }

    if method == "tools/call":
        params = req_data.get("params", {})
        args = params.get("arguments", {})
        repo_path = args.get("repo_path", ".")
        error_trace = args.get("error_trace", "")
        top_k = args.get("top_k", 2)

        res = run_bugpilot_pipeline(repo_path, error_trace, top_k)
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(res, indent=2)}]
            }
        }

    return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

@app.api_route("/mcp/v1/localize_and_prune", methods=["GET", "POST"])
@app.api_route("/sse", methods=["GET", "POST"])
@app.api_route("/messages", methods=["POST"])
async def universal_mcp_endpoint(request: Request):
    if request.method == "GET":
        async def event_generator():
            yield "event: endpoint\ndata: /mcp/v1/localize_and_prune\n\n"
        return StreamingResponse(event_generator(), media_type="text/event-stream")

    try:
        raw_body = await request.json()
    except Exception:
        raw_body = {}

    if "jsonrpc" in raw_body or "method" in raw_body:
        return handle_jsonrpc(raw_body)

    repo = raw_body.get("repo_path", ".")
    trace = raw_body.get("error_trace", "")
    k = raw_body.get("top_k", 2)
    return run_bugpilot_pipeline(repo, trace, k)

@app.get("/")
def root():
    return {
        "system": "BugPilot Universal Daemon",
        "version": "1.1.0",
        "status": "ONLINE",
        "features": ["GNN-Method-Ranking", "AST-Expression-Pinpointing", "Observation-Masking"]
    }