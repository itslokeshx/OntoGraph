from __future__ import annotations

import argparse
from collections import Counter
import logging
from pathlib import Path
import sys
from typing import Any, Sequence

from indexer.models import GrammarUnavailable
from indexer.parsing import parse_bytes

logger = logging.getLogger(__name__)

FALLBACK_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".java": "java",
    ".go": "go",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
    ".h": "cpp",
    ".rs": "rust",
    ".c": "c",
    ".cs": "csharp",
    ".php": "php",
    ".rb": "ruby",
    ".swift": "swift",
    ".kt": "kotlin",
    ".kts": "kotlin",
}


def resolve_grammar(path: Path, override: str | None) -> str | None:
    if override:
        return override
    try:
        from indexer.languages import language_for_path

        cfg = language_for_path(path)
        if cfg is not None and cfg.grammar:
            return cfg.grammar
    except ImportError as exc:
        logger.debug("languages module unavailable, using fallback map: %s", exc)
    return FALLBACK_EXTENSIONS.get(path.suffix.lower())


def format_tree(
    root: Any,
    max_depth: int,
    only_named: bool,
    show_fields: bool,
) -> list[str]:
    lines: list[str] = []
    stack: list[tuple[Any, int, str | None]] = [(root, 0, None)]
    while stack:
        node, depth, field_name = stack.pop()
        if only_named and not node.is_named:
            continue
        sr, sc = node.start_point
        er, ec = node.end_point
        indent = "  " * depth
        field_part = f" field={field_name}" if (show_fields and field_name) else ""
        lines.append(f"{indent}{node.type} [{sr}:{sc}-{er}:{ec}]{field_part}")
        if depth >= max_depth:
            continue
        children = node.children
        for idx in range(len(children) - 1, -1, -1):
            child = children[idx]
            if only_named and not child.is_named:
                continue
            child_field = node.field_name_for_child(idx)
            stack.append((child, depth + 1, child_field))
    return lines


def summarize_tree(root: Any, only_named: bool) -> list[str]:
    counts: Counter[str] = Counter()
    stack: list[Any] = [root]
    while stack:
        node = stack.pop()
        if only_named and not node.is_named:
            continue
        counts[node.type] += 1
        children = node.children
        for idx in range(len(children) - 1, -1, -1):
            child = children[idx]
            if not only_named or child.is_named:
                stack.append(child)
    return [f"{kind}: {counts[kind]}" for kind in sorted(counts)]


def inspect_file(
    path: Path,
    language_override: str | None,
    max_depth: int,
    only_named: bool,
    summary: bool,
    show_fields: bool,
) -> int:
    if not path.is_file():
        print(f"{path}: file not found")
        return 1
    grammar = resolve_grammar(path, language_override)
    if not grammar:
        print(f"{path}: unknown language")
        return 0
    try:
        data = path.read_bytes()
    except OSError as exc:
        print(f"{path}: read error: {exc}")
        return 1
    try:
        tree = parse_bytes(grammar, data)
    except GrammarUnavailable as exc:
        print(f"{path}: grammar unavailable ({exc})")
        return 0
    print(f"=== {path} ({grammar}) ===")
    if summary:
        for line in summarize_tree(tree.root_node, only_named):
            print(line)
    else:
        for line in format_tree(tree.root_node, max_depth, only_named, show_fields):
            print(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m indexer.inspect_trees")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--language", default=None)
    parser.add_argument("--max-depth", type=int, default=6)
    parser.add_argument(
        "--only-named",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--fields", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    exit_code = 0
    for path in args.files:
        rc = inspect_file(
            path=path,
            language_override=args.language,
            max_depth=args.max_depth,
            only_named=args.only_named,
            summary=args.summary,
            show_fields=args.fields,
        )
        if rc != 0:
            exit_code = rc
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
