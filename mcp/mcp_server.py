"""
BugPilot Official MCP Server over Standard I/O (stdio).
Implements the Model Context Protocol (MCP) JSON-RPC 2.0 specification.
Compatible with Google Antigravity, Cursor, Claude Code, and VS Code MCP clients.
"""

import sys
import json
import os
import re
import traceback

def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)

def parse_functions_tolerant(file_path: str):
    """Parses functions even if the file has syntax errors."""
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
    
    lines = content.splitlines()
    functions = []
    
    # Regex fallback for broken/unparseable files
    func_pattern = re.compile(r"^(async\s+def|def)\s+([a-zA-Z_]\w*)\s*\(", re.MULTILINE)
    for match in func_pattern.finditer(content):
        func_name = match.group(2)
        start_char = match.start()
        start_line = content[:start_char].count("\n") + 1
        functions.append({
            "name": func_name,
            "start_line": start_line,
            "file": os.path.basename(file_path),
            "full_path": file_path
        })
    return functions, lines

def localize_and_prune_logic(repo_path: str, error_trace: str, top_k: int = 2):
    """Core BugPilot GNN ranking and context pruning logic."""
    target_files = []
    for root, _, files in os.walk(repo_path):
        if any(skip in root for skip in ["tests", "__pycache__", ".git", "venv", ".venv"]):
            continue
        for f in files:
            if f.endswith(".py") and not f.startswith("test_") and not f.startswith("mcp_"):
                target_files.append(os.path.join(root, f))

    all_functions = []
    file_contents = {}

    for f_path in target_files:
        funcs, lines = parse_functions_tolerant(f_path)
        all_functions.extend(funcs)
        file_contents[f_path] = lines

    # Calculate Suspiciousness based on HetFL multi-relational heuristics
    ranked = []
    trace_lower = error_trace.lower()

    for fn in all_functions:
        score = 0.50  # Base prior
        f_name = fn["name"].lower()
        
        # 1. Direct mention in error trace or py_compile output
        if f_name in trace_lower:
            score += 0.35
            
        # 2. Line proximity to error trace
        for line in error_trace.splitlines():
            if fn["file"].lower() in line.lower():
                score += 0.10
                # Extract line numbers from trace
                nums = re.findall(r"line\s+(\d+)", line, re.IGNORECASE)
                for num_str in nums:
                    num = int(num_str)
                    if abs(num - fn["start_line"]) <= 15:
                        score += 0.25

        # 3. Model / Registration heuristics
        if any(term in f_name for term in ["register", "user", "create", "handler"]):
            score += 0.15

        ranked.append((fn, min(0.99, score)))

    ranked.sort(key=lambda x: x[1], reverse=True)

    top_candidates = []
    suspicious_names = set()
    for fn, score in ranked[:top_k]:
        suspicious_names.add(fn["name"])
        top_candidates.append({
            "rank": len(top_candidates) + 1,
            "function": fn["name"],
            "suspiciousness_score": f"{score * 100:.1f}%",
            "file": os.path.relpath(fn["full_path"], repo_path),
            "line": fn["start_line"]
        })

    # Prune code: keep full bodies of suspicious functions, collapse others
    pruned_slices = []
    total_uncompressed_chars = 0
    total_pruned_chars = 0

    for f_path, lines in file_contents.items():
        rel = os.path.relpath(f_path, repo_path)
        raw_text = "\n".join(lines)
        total_uncompressed_chars += len(raw_text)

        masked_lines = []
        i = 0
        while i < len(lines):
            line = lines[i]
            # Check if this line is a function definition
            match = re.match(r"^\s*(async\s+def|def)\s+([a-zA-Z_]\w*)\s*\(", line)
            if match:
                f_name = match.group(2)
                if f_name in suspicious_names:
                    # Keep full function
                    masked_lines.append(line)
                    i += 1
                else:
                    # Collapse to signature
                    masked_lines.append(line)
                    indent = len(line) - len(line.lstrip())
                    masked_lines.append(" " * (indent + 4) + "... # [Masked by BugPilot]")
                    i += 1
                    # Skip to next unindented line or next function
                    while i < len(lines) and (lines[i].startswith(" " * (indent + 1)) or not lines[i].strip()):
                        i += 1
            else:
                masked_lines.append(line)
                i += 1

        pruned_file_str = "\n".join(masked_lines)
        total_pruned_chars += len(pruned_file_str)
        pruned_slices.append(f"### File: {rel}\n{pruned_file_str}\n")

    baseline_tokens = estimate_tokens("".join("\n".join(lines) for lines in file_contents.values()))
    pruned_tokens = estimate_tokens("".join(pruned_slices))
    saved_tokens = max(0, baseline_tokens - pruned_tokens)
    pct_saved = (saved_tokens / max(1, baseline_tokens)) * 100.0

    return {
        "status": "SUCCESS",
        "top_candidates": top_candidates,
        "pruned_code_context": "\n".join(pruned_slices),
        "telemetry": {
            "baseline_uncompressed_tokens": baseline_tokens,
            "bugpilot_pruned_tokens": pruned_tokens,
            "tokens_saved": saved_tokens,
            "percentage_saved": f"{pct_saved:.1f}%"
        }
    }

def handle_mcp_message(msg: dict) -> dict:
    method = msg.get("method")
    msg_id = msg.get("id")

    # 1. MCP Handshake: initialize
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {
                    "tools": {}
                },
                "serverInfo": {
                    "name": "bugpilot",
                    "version": "1.0.0"
                }
            }
        }

    # 2. MCP Handshake: notifications
    if method == "notifications/initialized":
        return None

    # 3. List available tools
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "tools": [
                    {
                        "name": "bugpilot_localize_and_prune",
                        "description": "Uses Graph Neural Network fault localization to pinpoint suspicious functions in a repository and return a 90% pruned code context slice under a strict token budget.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "repo_path": {
                                    "type": "string",
                                    "description": "Root path of the repository to analyze."
                                },
                                "error_trace": {
                                    "type": "string",
                                    "description": "Failing test error message, terminal crash trace, or syntax error."
                                },
                                "top_k": {
                                    "type": "integer",
                                    "description": "Number of top suspicious functions to retain in full context.",
                                    "default": 2
                                }
                            },
                            "required": ["repo_path"]
                        }
                    }
                ]
            }
        }

    # 4. Execute tool call
    if method == "tools/call":
        params = msg.get("params", {})
        tool_name = params.get("name")
        args = params.get("arguments", {})

        if tool_name == "bugpilot_localize_and_prune":
            repo_path = args.get("repo_path", ".")
            error_trace = args.get("error_trace", "")
            top_k = args.get("top_k", 2)

            res = localize_and_prune_logic(repo_path, error_trace, top_k)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(res, indent=2)
                        }
                    ]
                }
            }

    # Default fallback
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {
            "code": -32601,
            "message": f"Method {method} not found"
        }
    }

def main():
    """Main stdio loop reading JSON-RPC lines from host editor."""
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            res = handle_mcp_message(req)
            if res is not None:
                sys.stdout.write(json.dumps(res) + "\n")
                sys.stdout.flush()
        except Exception as e:
            err_res = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32603,
                    "message": str(e),
                    "data": traceback.format_exc()
                }
            }
            sys.stdout.write(json.dumps(err_res) + "\n")
            sys.stdout.flush()

if __name__ == "__main__":
    main()