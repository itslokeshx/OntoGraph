"""Minimal comment-preserving JSONC parser and surgical nested-object editor (stdlib only)."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def strip_jsonc(text: str) -> str:
    """Strip `//` and `/* ... */` comments outside strings plus trailing commas."""
    out: list[str] = []
    in_str = False
    escape = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\n", "\r"):
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                raise json.JSONDecodeError("Unterminated block comment in JSONC", text, i)
            out.append("\n" * text[i : end + 2].count("\n"))
            i = end + 2
            continue
        out.append(ch)
        i += 1
    stripped = "".join(out)
    while True:
        res_c: list[str] = []
        in_s = False
        esc = False
        j = 0
        m = len(stripped)
        changed = False
        while j < m:
            c = stripped[j]
            if in_s:
                res_c.append(c)
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_s = False
                j += 1
                continue
            if c == '"':
                in_s = True
                res_c.append(c)
                j += 1
            elif c == ",":
                k = j + 1
                while k < m and stripped[k] in " \t\r\n":
                    k += 1
                if k < m and stripped[k] in "}]":
                    changed = True
                    j += 1
                else:
                    res_c.append(c)
                    j += 1
            else:
                res_c.append(c)
                j += 1
        if not changed:
            return "".join(res_c)
        stripped = "".join(res_c)


def parse_jsonc(text: str) -> Any:
    """Parse JSON or JSONC into Python objects, raising `json.JSONDecodeError` on invalid syntax."""
    return json.loads(strip_jsonc(text))


def _skip_ws_and_comments(text: str, pos: int) -> int:
    n = len(text)
    i = pos
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                raise json.JSONDecodeError("Unterminated block comment in JSONC", text, i)
            i = end + 2
            continue
        break
    return i


def _scan_string(text: str, pos: int) -> tuple[str, int]:
    if pos >= len(text) or text[pos] != '"':
        raise json.JSONDecodeError("Expected string", text, pos)
    i = pos + 1
    n = len(text)
    escape = False
    while i < n:
        ch = text[i]
        if escape:
            escape = False
        elif ch == "\\":
            escape = True
        elif ch == '"':
            return json.loads(text[pos : i + 1]), i + 1
        i += 1
    raise json.JSONDecodeError("Unterminated string", text, pos)


def _scan_value_end(text: str, pos: int) -> int:
    pos = _skip_ws_and_comments(text, pos)
    n = len(text)
    if pos >= n:
        raise json.JSONDecodeError("Unexpected end of JSONC", text, pos)
    ch = text[pos]
    if ch == '"':
        _, end = _scan_string(text, pos)
        return end
    if ch in "{[":
        stack = ["}" if ch == "{" else "]"]
        i = pos + 1
        while i < n:
            i = _skip_ws_and_comments(text, i)
            if i >= n:
                break
            c = text[i]
            if c == '"':
                _, i = _scan_string(text, i)
                continue
            if c == "{":
                stack.append("}")
            elif c == "[":
                stack.append("]")
            elif c == stack[-1]:
                stack.pop()
                if not stack:
                    return i + 1
            elif c in "}]":
                raise json.JSONDecodeError("Mismatched delimiter in JSONC", text, i)
            i += 1
        raise json.JSONDecodeError("Unterminated container in JSONC", text, pos)
    i = pos
    while i < n and text[i] not in ",}] \t\r\n/":
        i += 1
    if i == pos:
        raise json.JSONDecodeError("Expected JSONC value", text, pos)
    return i


def _scan_object_entries(
    text: str, obj_start: int
) -> tuple[list[tuple[str, int, int, int, int]], int]:
    """Return `([(key, key_start, val_start, val_end, entry_comma_or_neg1), ...], obj_close)`."""
    if text[obj_start] != "{":
        raise json.JSONDecodeError("Expected '{'", text, obj_start)
    entries: list[tuple[str, int, int, int, int]] = []
    i = _skip_ws_and_comments(text, obj_start + 1)
    n = len(text)
    while i < n:
        if text[i] == "}":
            return entries, i
        key_start = i
        key, after_key = _scan_string(text, i)
        colon = _skip_ws_and_comments(text, after_key)
        if colon >= n or text[colon] != ":":
            raise json.JSONDecodeError("Expected ':'", text, colon)
        val_start = _skip_ws_and_comments(text, colon + 1)
        val_end = _scan_value_end(text, val_start)
        after_val = _skip_ws_and_comments(text, val_end)
        comma_pos = -1
        if after_val < n and text[after_val] == ",":
            comma_pos = after_val
            i = _skip_ws_and_comments(text, after_val + 1)
        elif after_val < n and text[after_val] == "}":
            entries.append((key, key_start, val_start, val_end, comma_pos))
            return entries, after_val
        else:
            raise json.JSONDecodeError("Expected ',' or '}'", text, after_val)
        entries.append((key, key_start, val_start, val_end, comma_pos))
    raise json.JSONDecodeError("Unterminated object", text, obj_start)


def _line_indent_at(text: str, pos: int) -> str:
    nl = text.rfind("\n", 0, pos)
    line_start = 0 if nl < 0 else nl + 1
    i = line_start
    while i < len(text) and text[i] in " \t":
        i += 1
    return text[line_start:i]


def _format_value_indented(value: Any, indent: str) -> str:
    raw = json.dumps(value, indent=2, ensure_ascii=False)
    lines = raw.splitlines()
    if len(lines) <= 1:
        return raw
    return "\n".join([lines[0], *(indent + ln for ln in lines[1:])])


def _insert_object_entry(
    text: str,
    obj_start: int,
    entries: list[tuple[str, int, int, int, int]],
    obj_close: int,
    key: str,
    value: Any,
) -> str:
    parent_indent = _line_indent_at(text, obj_start)
    child_indent = (
        _line_indent_at(text, entries[0][1]) if entries else (parent_indent + "  ")
    )
    rendered_val = _format_value_indented(value, child_indent)
    entry_line = f'{child_indent}{json.dumps(key, ensure_ascii=False)}: {rendered_val}'
    if not entries:
        return (
            text[: obj_start + 1]
            + "\n"
            + entry_line
            + "\n"
            + parent_indent
            + text[obj_close:]
        )

    last_val_end = entries[-1][3]
    last_comma = entries[-1][4]
    if last_comma >= 0:
        insert_after = last_comma + 1
        prefix = text[:insert_after]
    else:
        prefix = text[:last_val_end] + "," + text[last_val_end:last_val_end]
        insert_after = last_val_end

    tail_from_after = text[insert_after:obj_close]
    if "\n" in tail_from_after:
        last_nl = prefix.rfind("\n")
        # Place after trailing inline comment on the last entry's line when present.
        next_nl = text.find("\n", insert_after, obj_close)
        if next_nl >= 0:
            if last_comma >= 0:
                return text[: next_nl + 1] + entry_line + "\n" + text[next_nl + 1 :]
            return (
                text[:last_val_end]
                + ","
                + text[last_val_end : next_nl + 1]
                + entry_line
                + "\n"
                + text[next_nl + 1 :]
            )
        _ = last_nl
    closing_sep = f"\n{parent_indent}"
    if last_comma >= 0:
        return prefix + "\n" + entry_line + closing_sep + text[obj_close:]
    return prefix + "\n" + entry_line + closing_sep + text[obj_close:]


def _build_nested_obj(
    path_parts: tuple[str, ...], leaf_key: str, leaf_value: Any
) -> dict[str, Any]:
    obj: dict[str, Any] = {leaf_key: leaf_value}
    for part in reversed(path_parts):
        obj = {part: obj}
    return obj


def _find_object_at(
    text: str, segments: tuple[str, ...]
) -> tuple[int, list[tuple[str, int, int, int, int]], int] | None:
    root_pos = _skip_ws_and_comments(text, 0)
    if root_pos >= len(text) or text[root_pos] != "{":
        raise json.JSONDecodeError("JSONC root must be an object", text, root_pos)
    cur_start = root_pos
    entries, obj_close = _scan_object_entries(text, cur_start)
    for seg in segments:
        hit = next((e for e in entries if e[0] == seg), None)
        if hit is None:
            return None
        val_start = hit[2]
        if val_start >= len(text) or text[val_start] != "{":
            raise ValueError(f"Expected JSONC object at segment {seg!r}")
        cur_start = val_start
        entries, obj_close = _scan_object_entries(text, cur_start)
    return cur_start, entries, obj_close


def _get_nested_dict(data: dict[str, Any], root_key: str) -> dict[str, Any] | None:
    cur: Any = data
    for seg in root_key.split("."):
        if not isinstance(cur, dict) or seg not in cur:
            return None
        cur = cur[seg]
    return cur if isinstance(cur, dict) else None


def set_jsonc_nested_entry(
    text: str,
    *,
    root_key: str,
    server_name: str,
    entry_value: Any,
    schema_url: str | None = None,
) -> tuple[str, Literal["merged", "unchanged"], str]:
    """Surgically insert or replace `<root_key>.<server_name>` while preserving JSONC comments."""
    parsed = parse_jsonc(text)
    if not isinstance(parsed, dict):
        raise ValueError("Existing JSONC config root must be an object.")
    existing_parent = _get_nested_dict(parsed, root_key)
    if existing_parent is not None and existing_parent.get(server_name) == entry_value:
        return text, "unchanged", "already configured identically"

    updated = text
    if schema_url and "$schema" not in parsed:
        root_pos = _skip_ws_and_comments(updated, 0)
        root_entries, root_close = _scan_object_entries(updated, root_pos)
        updated = _insert_object_entry(
            updated, root_pos, root_entries, root_close, "$schema", schema_url
        )

    segments = tuple(root_key.split("."))
    for depth in range(len(segments)):
        prefix = segments[:depth]
        seg = segments[depth]
        found = _find_object_at(updated, segments[: depth + 1])
        if found is not None:
            continue
        parent_info = _find_object_at(updated, prefix)
        assert parent_info is not None
        p_start, p_entries, p_close = parent_info
        nested_new = _build_nested_obj(segments[depth + 1 :], server_name, entry_value)
        updated = _insert_object_entry(updated, p_start, p_entries, p_close, seg, nested_new)
        re_parsed = parse_jsonc(updated)
        assert _get_nested_dict(re_parsed, root_key)[server_name] == entry_value  # type: ignore[index]
        return updated, "merged", "merged preserving JSONC comments and unrelated settings"

    target_info = _find_object_at(updated, segments)
    assert target_info is not None
    t_start, t_entries, t_close = target_info
    existing_entry = next((e for e in t_entries if e[0] == server_name), None)
    if existing_entry is not None:
        _k, _ks, val_start, val_end, _c = existing_entry
        entry_indent = _line_indent_at(updated, _ks)
        rendered_val = _format_value_indented(entry_value, entry_indent)
        updated = updated[:val_start] + rendered_val + updated[val_end:]
    else:
        updated = _insert_object_entry(
            updated, t_start, t_entries, t_close, server_name, entry_value
        )

    re_parsed = parse_jsonc(updated)
    re_parent = _get_nested_dict(re_parsed, root_key)
    assert re_parent is not None and re_parent[server_name] == entry_value
    return updated, "merged", "merged preserving JSONC comments and unrelated settings"


def remove_jsonc_nested_entry(
    text: str,
    *,
    root_key: str,
    server_name: str,
) -> tuple[str, Literal["removed", "not_found"], str]:
    """Surgically remove `<root_key>.<server_name>` while preserving JSONC comments."""
    parsed = parse_jsonc(text)
    if not isinstance(parsed, dict):
        raise ValueError("Existing JSONC config root must be an object.")
    parent = _get_nested_dict(parsed, root_key)
    if parent is None or server_name not in parent:
        return text, "not_found", f"No '{server_name}' entry present."

    found = _find_object_at(text, tuple(root_key.split(".")))
    assert found is not None
    _t_start, entries, obj_close = found
    idx = next(i for i, e in enumerate(entries) if e[0] == server_name)
    _k, key_start, _val_start, val_end, comma_pos = entries[idx]

    del_start = key_start
    del_end = comma_pos + 1 if comma_pos >= 0 else val_end
    line_start = text.rfind("\n", 0, del_start)
    line_end = text.find("\n", del_end)
    only_on_line = (
        line_start >= 0
        and text[line_start + 1 : del_start].strip() == ""
        and (line_end < 0 or text[del_end:line_end].strip() == "")
    )
    if only_on_line:
        del_start = line_start + 1
        del_end = (line_end + 1) if line_end >= 0 else len(text)
    else:
        while del_start > 0 and text[del_start - 1] in " \t":
            del_start -= 1
        while del_end < len(text) and text[del_end] in " \t":
            del_end += 1

    updated = text[:del_start] + text[del_end:]
    if len(entries) > 1 and idx == len(entries) - 1 and comma_pos < 0:
        prev_comma = entries[idx - 1][4]
        if prev_comma >= 0 and prev_comma < len(updated) and updated[prev_comma] == ",":
            updated = updated[:prev_comma] + updated[prev_comma + 1 :]
    _ = obj_close
    re_parsed = parse_jsonc(updated)
    re_parent = _get_nested_dict(re_parsed, root_key)
    if re_parent is not None and server_name in re_parent:
        raise ValueError(f"Failed to remove '{server_name}' from JSONC object")
    return updated, "removed", f"removed '{server_name}' entry preserving comments"


__all__ = [
    "parse_jsonc",
    "remove_jsonc_nested_entry",
    "set_jsonc_nested_entry",
    "strip_jsonc",
]
