from __future__ import annotations

from dataclasses import dataclass
import re

_PY_TB_RE = re.compile(
    r'File\s+"([^"]+)",\s+line\s+(\d+)(?:,\s+in\s+([A-Za-z0-9_<>.]+))?'
)
_JS_TB_RE = re.compile(
    r"at\s+(?:([A-Za-z0-9_$.<>]+)\s+)?\(?([^\s():]+\.(?:[jt]sx?|mjs|cjs)):(\d+)(?::\d+)?\)?"
)
_JAVA_TB_RE = re.compile(
    r"at\s+([A-Za-z0-9_.$]+)\.([A-Za-z0-9_<>]+)\(([^():]+\.java):(\d+)\)"
)
_GO_RUST_RE = re.compile(
    r"([A-Za-z0-9_./\\-]+\.(?:go|rs|py|js|ts|tsx|jsx|java|cpp|hpp|c|h)):(\d+)"
)
_PATH_TOKEN_RE = re.compile(r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]+")
_BACKTICK_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_./:-]{2,80})`")


@dataclass(slots=True)
class DiagnosticMention:
    raw_path: str | None
    symbol: str | None
    line: int | None
    source_kind: str


def parse_diagnostics(text: str) -> tuple[list[DiagnosticMention], bool]:
    if not text:
        return [], False
    mentions: list[DiagnosticMention] = []
    has_tb = False

    for match in _PY_TB_RE.finditer(text):
        has_tb = True
        mentions.append(
            DiagnosticMention(
                raw_path=match.group(1),
                symbol=match.group(3),
                line=int(match.group(2)),
                source_kind="python_traceback",
            )
        )

    for match in _JS_TB_RE.finditer(text):
        has_tb = True
        mentions.append(
            DiagnosticMention(
                raw_path=match.group(2),
                symbol=match.group(1),
                line=int(match.group(3)),
                source_kind="js_stack",
            )
        )

    for match in _JAVA_TB_RE.finditer(text):
        has_tb = True
        mentions.append(
            DiagnosticMention(
                raw_path=match.group(3),
                symbol=f"{match.group(1)}.{match.group(2)}",
                line=int(match.group(4)),
                source_kind="java_exception",
            )
        )

    for match in re.finditer(
        r"(?m)^\s*(?:at\s+)?([^\s:]+\.(?:go|rs|c|cpp|cc|hpp)):(\d+)(?::\d+)?(?:\s+\+0x[\da-fA-F]+|\s*$)",
        text,
    ):
        mentions.append(
            DiagnosticMention(match[1], None, int(match[2]), "native_frame")
        )
        has_tb = True

    for match in _GO_RUST_RE.finditer(text):
        path = match.group(1)
        if not any(
            m.raw_path == path and m.line == int(match.group(2)) for m in mentions
        ):
            mentions.append(
                DiagnosticMention(
                    raw_path=path,
                    symbol=None,
                    line=int(match.group(2)),
                    source_kind="file_line_ref",
                )
            )

    for match in _PATH_TOKEN_RE.finditer(text):
        path = match.group(0).lstrip("./")
        if not any(m.raw_path and m.raw_path.endswith(path) for m in mentions):
            mentions.append(
                DiagnosticMention(
                    raw_path=path,
                    symbol=None,
                    line=None,
                    source_kind="path_mention",
                )
            )

    for match in _BACKTICK_RE.finditer(text):
        tok = match.group(1)
        if "/" in tok and "." in tok.rsplit("/", 1)[-1]:
            mentions.append(
                DiagnosticMention(
                    raw_path=tok, symbol=None, line=None, source_kind="backtick_path"
                )
            )
        else:
            mentions.append(
                DiagnosticMention(
                    raw_path=None, symbol=tok, line=None, source_kind="backtick_symbol"
                )
            )

    return mentions, has_tb
