"""
BugPilot Context Pruner: AST Observation Masking & Token Telemetry.
Retains full code for Top-K suspicious methods while collapsing others to 1-line signatures.
Strictly ignores .venv, virtualenv, and installed site-packages.
"""

import ast
import os
from typing import List, Tuple, Set
from graph_engine import MethodInfo, IGNORE_DIRS

def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)

class ContextPruner:
    def __init__(self, repo_dir: str):
        self.repo_dir = os.path.abspath(repo_dir)

    def prune_repository(
        self,
        top_methods: List[Tuple[str, float, MethodInfo]],
        top_k: int = 2
    ) -> Tuple[str, dict]:
        suspicious_names: Set[str] = {item[0] for item in top_methods[:top_k]}

        full_uncompressed_context = []
        pruned_context_slices = []

        total_uncompressed_chars = 0
        total_pruned_chars = 0

        for root, dirs, files in os.walk(self.repo_dir):
            dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]

            if any(skip in root.split(os.sep) for skip in IGNORE_DIRS):
                continue

            for file in sorted(files):
                if file.endswith(".py") and not file.startswith("mcp_") and not file.startswith("test_"):
                    full_path = os.path.join(root, file)
                    rel_path = os.path.relpath(full_path, self.repo_dir)

                    with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                        raw_code = f.read()

                    full_uncompressed_context.append(f"### File: {rel_path}\n{raw_code}\n")
                    total_uncompressed_chars += len(raw_code)

                    masked_file_code = self._mask_file_content(raw_code, rel_path, suspicious_names)
                    pruned_context_slices.append(f"### File: {rel_path}\n{masked_file_code}\n")
                    total_pruned_chars += len(masked_file_code)

        uncompressed_str = "\n".join(full_uncompressed_context)
        pruned_str = "\n".join(pruned_context_slices)

        baseline_tokens = estimate_tokens(uncompressed_str)
        pruned_tokens = estimate_tokens(pruned_str)
        tokens_saved = max(0, baseline_tokens - pruned_tokens)
        pct_saved = (tokens_saved / max(1, baseline_tokens)) * 100.0

        telemetry = {
            "baseline_uncompressed_tokens": baseline_tokens,
            "bugpilot_pruned_tokens": pruned_tokens,
            "tokens_saved": tokens_saved,
            "percentage_saved": f"{round(pct_saved, 1)}%",
            "top_k_retained": list(suspicious_names)
        }

        return pruned_str, telemetry

    def _mask_file_content(self, source_code: str, file_path: str, suspicious_names: Set[str]) -> str:
        try:
            tree = ast.parse(source_code)
        except SyntaxError:
            return source_code

        lines = source_code.splitlines()
        masked_lines = list(lines)

        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                self._mask_function(node, "", suspicious_names, lines, masked_lines)
            elif isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, ast.FunctionDef):
                        self._mask_function(sub, node.name, suspicious_names, lines, masked_lines)

        return "\n".join([line for line in masked_lines if line is not None])

    def _mask_function(self, func_node: ast.FunctionDef, class_name: str, suspicious_names: Set[str], orig_lines: List[str], masked_lines: List[str]):
        qualified = f"{class_name}.{func_node.name}" if class_name else func_node.name

        if qualified in suspicious_names:
            return

        start = func_node.lineno - 1
        end = func_node.end_lineno if hasattr(func_node, "end_lineno") else start + len(func_node.body)

        sig_line = orig_lines[start]
        indent = len(sig_line) - len(sig_line.lstrip())
        indent_str = " " * (indent + 4)

        masked_lines[start] = sig_line
        masked_lines[start + 1] = f"{indent_str}...  # [Implementation masked by BugPilot to save tokens]"

        for i in range(start + 2, end):
            masked_lines[i] = None