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
    calls: int


def encode_tree(root: Any, length: int, call_kinds: set[str]) -> Syntax:
    rows = []
    gaps = []
    errors = calls = count = 0
    chunks = []
    compressor = zlib.compressobj(1)
    cursor = root.walk()
    parents = []
    previous_end = 0
    while True:
        node = cursor.node
        start, end = node.start_byte, node.end_byte
        idx = count
        count += 1
        calls += int(node.type in call_kinds)
        flags = int(node.is_named) | int(node.is_error) << 1 | int(node.is_missing) << 2 | int(node.is_extra) << 3
        errors += int(node.is_missing or node.is_error)
        rows.append((parents[-1] if parents else -1, cursor.field_name, node.type, start, end, flags))
        if len(rows) == 4096:
            block = json.dumps(rows, separators=(",", ":")).encode()
            chunks.append(compressor.compress((b"[[" if idx == 4095 else b",") + block[1:-1]))
            rows.clear()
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
                if count != root.descendant_count:
                    raise ValueError("parser descendant count mismatch")
                tail = json.dumps(rows, separators=(",", ":")).encode()[1:-1]
                prefix = b"[[" if count < 4096 else (b"," if rows else b"")
                chunks.append(compressor.compress(prefix + tail + b"]," +
                              json.dumps(gaps,separators=(",",":")).encode() + b"]"))
                chunks.append(compressor.flush())
                return Syntax(b"".join(chunks), count, len(gaps), errors, calls)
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


def replay(rows: list, tree) -> None:
    """Independent traversal via child arrays compares every persisted parser field."""
    stack = [(tree.root_node, -1, None)]
    index = 0
    while stack:
        node, parent, field = stack.pop()
        flags = int(node.is_named) | int(node.is_error) << 1 | int(node.is_missing) << 2 | int(node.is_extra) << 3
        if index >= len(rows) or list(rows[index]) != [parent,field,node.type,node.start_byte,node.end_byte,flags]:
            raise ValueError(f"parser replay differs at ordinal {index}")
        children = node.children
        for i in range(len(children)-1,-1,-1):
            stack.append((children[i],index,node.field_name_for_child(i)))
        index += 1
    if index != len(rows):
        raise ValueError("stored parser node count differs from replay")
