"""Lossless preorder CST, with byte columns recoverable from the archived source."""
from __future__ import annotations

from dataclasses import dataclass
import json
import zlib
from typing import Any


@dataclass(slots=True)
class Syntax:
    packed: bytes
    nodes: int
    gaps: int
    errors: int


def encode_tree(root: Any, length: int) -> Syntax:
    rows = []
    gaps = []
    errors = 0
    cursor = root.walk()
    parents = []
    previous_end = 0
    while True:
        node = cursor.node
        start, end = node.start_byte, node.end_byte
        idx = len(rows)
        flags = int(node.is_named) | int(node.is_error) << 1 | int(node.is_missing) << 2 | int(node.is_extra) << 3
        errors += int(node.is_missing or node.is_error)
        rows.append((parents[-1] if parents else -1, cursor.field_name, node.type, start, end, flags))
        if cursor.goto_first_child():
            parents.append(idx)
            continue
        if start > previous_end:
            gaps.append((previous_end, start))
        previous_end = max(previous_end, end)
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                if previous_end < length:
                    gaps.append((previous_end, length))
                if len(rows) != root.descendant_count:
                    raise ValueError("parser descendant count mismatch")
                packed = zlib.compress(json.dumps([rows, gaps], separators=(",", ":")).encode(), 1)
                return Syntax(packed, len(rows), len(gaps), errors)
            parents.pop()


def unpack(packed: bytes) -> tuple[list, list]:
    rows, gaps = json.loads(zlib.decompress(packed))
    return rows, gaps


def validate(rows: list, gaps: list, length: int) -> None:
    """Check preorder, containment, sibling order and exact leaf/gap partition."""
    if not rows:
        raise ValueError("missing syntax root")
    parents = set()
    last_end = {}
    stack = []
    for i, (parent, _, _, start, end, _) in enumerate(rows):
        if not 0 <= start <= end <= length:
            raise ValueError(f"invalid syntax span at {i}")
        if i == 0:
            if parent != -1:
                raise ValueError("invalid root parent")
        else:
            while stack and stack[-1] != parent:
                stack.pop()
            if not stack or start < rows[parent][3] or end > rows[parent][4]:
                raise ValueError(f"invalid syntax parent at {i}")
            if start < last_end.get(parent, 0):
                raise ValueError(f"overlapping siblings at {i}")
            parents.add(parent)
            last_end[parent] = end
        stack.append(i)
    segments = [(r[3], r[4]) for i, r in enumerate(rows) if i not in parents and r[3] < r[4]]
    segments.extend((start, end) for start, end in gaps)
    pos = 0
    for start, end in sorted(segments):
        if start != pos or not start < end <= length:
            raise ValueError("invalid syntax leaf/gap partition")
        pos = end
    if pos != length:
        raise ValueError("truncated syntax coverage")
