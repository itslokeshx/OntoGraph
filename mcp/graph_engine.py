"""
BugPilot Graph Engine: AST & Interprocedural Call Graph Extractor.
Parses source files into Method Nodes, AST Features, and Call Edges.
Filters out virtual environments (.venv, site-packages, etc.).
"""

import ast
import os
from typing import Dict, List, Tuple, Set

IGNORE_DIRS = {
    ".venv", "venv", "env", ".env", "site-packages", "dist-packages",
    "__pycache__", ".git", ".pytest_cache", "node_modules", "tests"
}

class MethodInfo:
    def __init__(self, name: str, class_name: str, file_path: str, start_line: int, end_line: int, code: str):
        self.name = name
        self.class_name = class_name
        self.file_path = file_path
        self.start_line = start_line
        self.end_line = end_line
        self.code = code
        self.ast_features = {
            "has_branches": False,
            "has_exceptions": False,
            "has_loops": False,
            "complexity": 1
        }
        self.calls: Set[str] = set()

    @property
    def qualified_name(self) -> str:
        if self.class_name:
            return f"{self.class_name}.{self.name}"
        return self.name

    def __repr__(self):
        return f"<Method {self.qualified_name} at {self.file_path}:{self.start_line}>"


class RepositoryGraphExtractor:
    def __init__(self, repo_dir: str):
        self.repo_dir = os.path.abspath(repo_dir)
        self.methods: Dict[str, MethodInfo] = {}
        self.call_edges: List[Tuple[str, str]] = []

    def extract(self) -> Dict[str, MethodInfo]:
        for root, dirs, files in os.walk(self.repo_dir):
            # Prune out virtualenv and dependency folders in-place
            dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]

            # Double check path string
            if any(skip in root.split(os.sep) for skip in IGNORE_DIRS):
                continue

            for file in files:
                if file.endswith(".py") and not file.startswith("mcp_") and not file.startswith("test_"):
                    full_path = os.path.join(root, file)
                    rel_path = os.path.relpath(full_path, self.repo_dir)
                    self._parse_file(full_path, rel_path)

        self._resolve_calls()
        return self.methods

    def _parse_file(self, full_path: str, rel_path: str):
        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                source = f.read()
            lines = source.splitlines()
            tree = ast.parse(source, filename=rel_path)
        except Exception:
            # Fallback regex parser if syntax is broken
            self._parse_file_regex_fallback(full_path, rel_path)
            return

        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                self._record_function(node, "", rel_path, lines)
            elif isinstance(node, ast.ClassDef):
                for subnode in node.body:
                    if isinstance(subnode, ast.FunctionDef):
                        self._record_function(subnode, node.name, rel_path, lines)

    def _parse_file_regex_fallback(self, full_path: str, rel_path: str):
        import re
        with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        lines = content.splitlines()

        pattern = re.compile(r"^(async\s+def|def)\s+([a-zA-Z_]\w*)\s*\(", re.MULTILINE)
        for m in pattern.finditer(content):
            fn_name = m.group(2)
            start_line = content[:m.start()].count("\n") + 1
            code = lines[start_line - 1] if start_line <= len(lines) else ""
            method_info = MethodInfo(fn_name, "", rel_path, start_line, start_line + 5, code)
            self.methods[method_info.qualified_name] = method_info

    def _record_function(self, func_node: ast.FunctionDef, class_name: str, rel_path: str, lines: List[str]):
        start_line = func_node.lineno
        end_line = func_node.end_lineno if hasattr(func_node, "end_lineno") else start_line + len(func_node.body)
        code = "\n".join(lines[start_line - 1 : end_line])

        m = MethodInfo(func_node.name, class_name, rel_path, start_line, end_line, code)

        for sub in ast.walk(func_node):
            if isinstance(sub, (ast.If, ast.Match)):
                m.ast_features["has_branches"] = True
                m.ast_features["complexity"] += 1
            elif isinstance(sub, (ast.For, ast.While)):
                m.ast_features["has_loops"] = True
                m.ast_features["complexity"] += 1
            elif isinstance(sub, (ast.Raise, ast.Try)):
                m.ast_features["has_exceptions"] = True
            elif isinstance(sub, ast.Call):
                if isinstance(sub.func, ast.Name):
                    m.calls.add(sub.func.id)
                elif isinstance(sub.func, ast.Attribute):
                    m.calls.add(sub.func.attr)

        self.methods[m.qualified_name] = m

    def _resolve_calls(self):
        for caller_name, caller in self.methods.items():
            for called_ident in caller.calls:
                for candidate_name, candidate in self.methods.items():
                    if candidate.name == called_ident:
                        self.call_edges.append((caller_name, candidate_name))