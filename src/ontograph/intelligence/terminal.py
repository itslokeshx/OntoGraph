"""Phase G streaming terminal compression, bounded redacted recovery store, and command wrapper."""

from __future__ import annotations

import codecs
import contextlib
import hashlib
import json
import os
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import zlib
from collections import OrderedDict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from ontograph.config import default_workspace_cache_dir, workspace_id_for
from ontograph.inputs.security import ProductionRedactor
from ontograph.retrieval.diagnostics import _ANSI_RE, _ISO_TS_RE, _UUID_RE
from ontograph.workspace import WorkspaceJail, ensure_private_dir


def _clamp_utf8_md(text: str, max_bytes: int) -> str:
    """Fast stdlib UTF-8 Markdown clamp (avoids importing numpy/tree-sitter on CLI hook path)."""
    cap = max(64, int(max_bytes))
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= cap:
        return text
    suffix = "\n... [truncated]"
    keep = max(16, cap - len(suffix.encode("utf-8")))
    cut = raw[:keep].decode("utf-8", errors="ignore")
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    out = cut.rstrip() + suffix
    if len(out.encode("utf-8", errors="replace")) > cap:
        out = raw[:cap].decode("utf-8", errors="ignore")
    return out

SMALL_OUTPUT_BYPASS_BYTES = 2_048
DEFAULT_MAX_BYTES = 4_096
MAX_LINE_CHARS = 8_192
MAX_GROUPS = 256
MAX_STORED_RECORD_BYTES = 2 * 1024 * 1024
MAX_STORE_TOTAL_BYTES = 16 * 1024 * 1024
MAX_STORE_RECORDS = 32
DEFAULT_RECOVERY_TTL_S = 3_600.0
READ_CHUNK_BYTES = 16_384

_OSC_ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CLOCK_RE = re.compile(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b")
_HEX_RE = re.compile(r"\b0x[0-9a-fA-F]{6,}\b")
_VOLATILE_KV_RE = re.compile(
    r"(?i)\b(req(?:uest)?_?id|trace_?id|span_?id|corr(?:elation)?_?id|"
    r"pid|tid|worker|latency_ms|elapsed_ms|duration_ms|took)=([^\s,;)\]]+)"
)
_DUR_RE = re.compile(r"\b\d+(?:\.\d+)?(?:ms|us|µs|ns)\b")
_PROG_RE = re.compile(r"\[\s*\d+/\d+\s*\]|\b\d{1,3}%")
_ALL_NUM_RE = re.compile(r"\b\d+\b")

_SIGNAL_RE = re.compile(
    r"(?i)(?:^\s*(?:FAILED|FAIL|ERROR|FATAL|CRITICAL|E\s+|●\s+|panic:|Traceback|Caused by:|"
    r"--- FAIL:|test\s+\S+\s+\.\.\.\s+FAILED|at\s+\S+|AssertionError|Expected:|Received:)|"
    r"(?:^|[\s\[(|:])(?:ERROR|FATAL|CRITICAL|FAILED|FAIL|WARNING|WARN)(?:[\s\]):|-]|$)|"
    r"\b(?:error(?:\[E\d+\])?:|warning(?:\[[^\]]+\])?:|error\s+TS\d+|TS\d{4}:|"
    r"SQLSTATE\s+[0-9A-Z]{5}|HTTP\s+[45]\d\d|status(?:_code)?=[45]\d\d|"
    r"AssertionError|TypeError|ValueError|RuntimeError|SyntaxError|KeyError|AttributeError|"
    r"ImportError|ModuleNotFoundError|NullPointerException|Segmentation fault|Exception|"
    r"Traceback|panic:|panicked at|timeout|timed out|refused|denied|rejected|exit code [1-9])\b|"
    r'\.[cm]?[jt]sx?:\d+|File "[^"]+", line \d+|\.(?:py|go|rs|java|kt|cpp|c|h):\d+(?::\d+)?|'
    r"\b[A-Z]\d{3,4}\b.*:)"
)
_SUMMARY_RE = re.compile(
    r"(?i)(?:\b(?:\d+\s+(?:passed|failed|skipped|errors?|warnings?|xfailed)|"
    r"test result:|tests?:|suites?:|build (?:failed|succeeded)|compiled|finished in|"
    r"Found \d+ errors?|Success: no issues|All checks passed)\b|^(?:FAIL|ok)\s+\S+)"
)
_TEST_NOISE_RE = re.compile(
    r"^(?:[\.sFxE]+(?:\s+\[\s*\d+%\])?|\s*(?:PASS|ok|✓|✔)\s+\S+.*|"
    r"\s*test\s+\S+\s+\.\.\.\s+ok\s*|\s*--- PASS:.*)$"
)
_COMP_CONT_RE = re.compile(r"^\s*(?:note:|help:|\|\s|-->\s|\^+)")
_GIT_STAT_RE = re.compile(r"^(?:[ MADRCU?!]{2}\s+\S+|(?:modified|new file|deleted|renamed):\s+)")
_DIFF_HDR_RE = re.compile(r"^(?:diff --git |--- |\+\+\+ |@@ )")
_RG_RE = re.compile(r"^([^\s:][^:\n]{0,240}):(\d+)(?::(\d+))?:(.*)$")

_TEST_CMDS = ("pytest", "unittest", "jest", "vitest", "cargo test", "go test")
_COMP_CMDS = (
    "ruff", "mypy", "tsc", "eslint", "cargo check", "cargo build", "rustc", "go vet", "go build",
)
_JSON_PRIO = ("status", "ok", "error", "errors", "message", "code", "detail", "failed", "failures")
_INTERACTIVE_BINS = frozenset({"vim", "nvim", "nano", "vi", "less", "more", "top", "htop", "ssh"})


def _clean_line(line: str) -> str:
    s = _ANSI_RE.sub("", _OSC_ANSI_RE.sub("", line))
    return _CTRL_RE.sub("", s).replace("```", "` ` `").rstrip()


def diagnostic_fingerprint(line: str, *, is_signal: bool) -> str:
    """Group equivalent lines while preserving HTTP/compiler/SQL/assertion values (Finding H)."""
    s = line.strip()
    if not s:
        return ""
    if "-" in s and ":" in s:
        s = _ISO_TS_RE.sub("<TS>", s)
    if ":" in s:
        s = _CLOCK_RE.sub("<T>", s)
    if len(s) >= 36 and "-" in s:
        s = _UUID_RE.sub("<UUID>", s)
    if "0x" in s or "0X" in s:
        s = _HEX_RE.sub("<HEX>", s)
    if "=" in s:
        s = _VOLATILE_KV_RE.sub(r"\1=<V>", s)
    s = _DUR_RE.sub("<DUR>", s)
    if not is_signal:
        s = _ALL_NUM_RE.sub("<N>", _PROG_RE.sub("<P>", s))
    return s[:220]


def _detect_format(argv: Sequence[str], sample: Sequence[str]) -> str:
    cmd = " ".join(argv[:4]).lower()
    if any(k in cmd for k in _TEST_CMDS):
        return "test"
    if any(k in cmd for k in _COMP_CMDS):
        return "compiler_lint"
    if argv and Path(argv[0]).name in ("git", "rg", "grep"):
        return "git_search"
    first = next((ln.lstrip() for ln in sample if ln.strip()), "")
    if first.startswith(("{", "[")):
        return "json"
    head = "\n".join(sample[:30])
    if re.search(r"(?m)^(?:===.*test session|FAILED |--- FAIL:|test result:|FAIL\s+)", head):
        return "test"
    if re.search(r"(?m)(?:error TS\d+:|error\[E\d+\]:|^\S+:\d+:\d+: (?:error|warning):)", head):
        return "compiler_lint"
    if re.search(r"(?m)^(?:diff --git |On branch |Changes not staged|[ MADRCU?!]{2}\s+\S+)", head):
        return "git_search"
    return "log_build"


def _is_binary(sample: bytes) -> bool:
    if not sample:
        return False
    sl = sample[:4096]
    if b"\x00" in sl:
        return True
    return sum(1 for b in sl if b < 32 and b not in (9, 10, 13, 27)) / len(sl) > 0.30


def _summarize_json(raw_txt: str, max_bytes: int) -> str | None:
    try:
        obj = json.loads(raw_txt)
    except Exception:
        return None
    out = ["## Structured JSON Summary"]
    if isinstance(obj, dict):
        keys = list(obj.keys())
        out.append(f"- Keys ({len(keys)}): {', '.join(str(k) for k in keys[:16])}")
        for k in _JSON_PRIO:
            if k in obj:
                val = json.dumps(obj[k], ensure_ascii=False, separators=(",", ":"))[:260]
                out.append(f"- {k}: {val}")
        for k, v in obj.items():
            if k in _JSON_PRIO or len(out) >= 22:
                continue
            if isinstance(v, list):
                out.append(f"- {k}: list[{len(v)}]")
            elif isinstance(v, dict):
                out.append(f"- {k}: object({len(v)} keys)")
        if len(keys) > 16:
            out.append(f"- ... ({len(keys) - 16} keys omitted)")
    elif isinstance(obj, list):
        out.append(f"- Array length: {len(obj)}")
        for i, item in enumerate(obj[:5]):
            val = json.dumps(item, ensure_ascii=False, separators=(",", ":"))[:200]
            out.append(f"- [{i}]: {val}")
        if len(obj) > 5:
            out.append(f"- ... ({len(obj) - 5} items omitted)")
    else:
        out.append(f"- Value: {json.dumps(obj, ensure_ascii=False)[:240]}")
    return _clamp_utf8_md("\n".join(out), max(256, max_bytes - 200))


@dataclass
class _DiagGroup:
    group_id: int
    fingerprint: str
    first_line: int
    stream: str
    sample: str
    count: int = 1
    context: list[str] | None = None


@dataclass(frozen=True)
class CompressionResult:
    markdown: str
    bypassed: bool
    binary_detected: bool
    fmt: str
    raw_bytes: int
    stdout_bytes: int
    stderr_bytes: int
    compressed_bytes: int
    reduction_pct: float
    lines_in: int
    lines_out: int
    redacted_count: int
    omitted_bytes: int
    omitted_groups: int
    recovery_handle: str | None
    truncated_storage: bool
    metadata: dict[str, Any]


class StreamingTerminalCompressor:
    """Bounded-memory, thread-safe streaming compressor preserving distinct diagnostics."""

    def __init__(
        self,
        *,
        argv: Sequence[str] = (),
        max_bytes: int = DEFAULT_MAX_BYTES,
        bypass_threshold: int = SMALL_OUTPUT_BYPASS_BYTES,
        force_compress: bool = False,
        capture_recovery: bool = True,
    ) -> None:
        self._argv = tuple(argv)
        self._max_bytes = max(256, int(max_bytes))
        self._bypass_threshold = max(0, int(bypass_threshold))
        self._force_compress = bool(force_compress)
        self._capture_recovery = bool(capture_recovery)
        self._lock = threading.Lock()
        self._redactor = ProductionRedactor()

        self._raw_bytes = 0
        self._stdout_bytes = 0
        self._stderr_bytes = 0
        self._binary = False
        self._bypass_ok = not self._force_compress and self._max_bytes >= self._bypass_threshold
        self._bypass_chunks: list[tuple[str, bytes]] = []
        self._dec = {
            s: codecs.getincrementaldecoder("utf-8")("replace") for s in ("stdout", "stderr")
        }
        self._part = {"stdout": "", "stderr": ""}
        self._flushed = False

        self._lines_in = 0
        self._head: list[tuple[int, str, str]] = []
        self._tail: deque[tuple[int, str, str]] = deque(maxlen=16)
        self._groups: OrderedDict[str, _DiagGroup] = OrderedDict()
        self._extra_groups = 0
        self._noise: dict[str, int] = {}
        self._summaries: list[tuple[int, str]] = []
        self._rg: OrderedDict[str, list[str]] = OrderedDict()
        self._git_items: list[str] = []
        self._git_trunc = False
        self._is_diff = False
        self._last_grp: _DiagGroup | None = None

        self._jbuf: list[str] = []
        self._jbytes = 0
        self._jover = False

        self._st_head: list[str] = []
        self._st_head_b = 0
        self._st_sig: list[str] = []
        self._st_sig_b = 0
        self._st_tail: deque[str] = deque(maxlen=400)
        self._trunc_store = False

    def feed(self, chunk: bytes, stream: str = "stdout") -> None:
        if not chunk:
            return
        with self._lock:
            if self._raw_bytes < 4096 and _is_binary(chunk):
                self._binary = True
                self._bypass_ok = False
                self._bypass_chunks.clear()
            self._raw_bytes += len(chunk)
            if stream == "stderr":
                self._stderr_bytes += len(chunk)
            else:
                self._stdout_bytes += len(chunk)
            if self._bypass_ok:
                if self._raw_bytes <= self._bypass_threshold:
                    self._bypass_chunks.append((stream, chunk))
                else:
                    self._bypass_ok = False
                    self._bypass_chunks.clear()
            if not self._binary:
                self._ingest(self._dec[stream].decode(chunk, final=False), stream)

    def feed_text(self, text: str, stream: str = "stdout") -> None:
        if text:
            self.feed(text.encode("utf-8", errors="replace"), stream=stream)

    def _ingest(self, text: str, stream: str) -> None:
        buf = self._part[stream] + text.replace("\r\n", "\n").replace("\r", "\n")
        parts = buf.split("\n")
        self._part[stream] = parts.pop()
        for ln in parts:
            self._on_line(ln, stream)
        cur = self._part[stream]
        lim = (
            65_536
            if (not self._jover and not self._jbuf and cur.lstrip().startswith(("{", "[")))
            else MAX_LINE_CHARS
        )
        while len(cur) > lim:
            self._on_line(cur[:MAX_LINE_CHARS], stream)
            cur = cur[MAX_LINE_CHARS:]
            lim = MAX_LINE_CHARS
        self._part[stream] = cur

    def _on_line(self, raw_ln: str, stream: str) -> None:
        self._lines_in += 1
        ln_no = self._lines_in
        j_clean: str | None = None
        if not self._jover and self._jbytes <= 65_536:
            if not self._jbuf and raw_ln.strip() and not raw_ln.lstrip().startswith(("{", "[")):
                self._jover = True
            elif len(raw_ln) <= 65_536:
                j_clean = _clean_line(self._redactor.redact_line(raw_ln))
                self._jbuf.append(j_clean)
                self._jbytes += len(j_clean.encode("utf-8", "replace")) + 1
                if self._jbytes > 65_536:
                    self._jover = True
                    self._jbuf.clear()
            else:
                self._jover = True
                self._jbuf.clear()

        if j_clean is not None:
            cleaned = (
                j_clean[:MAX_LINE_CHARS] + " ...[line truncated]"
                if len(j_clean) > MAX_LINE_CHARS
                else j_clean
            )
        else:
            if len(raw_ln) > MAX_LINE_CHARS:
                raw_ln = raw_ln[:MAX_LINE_CHARS] + " ...[line truncated]"
            cleaned = _clean_line(self._redactor.redact_line(raw_ln))

        if self._capture_recovery:
            rec_ln = f"{ln_no}:[{stream[0]}] {cleaned}"
            rb = len(rec_ln.encode("utf-8", "replace")) + 1
            if self._st_head_b + rb <= MAX_STORED_RECORD_BYTES // 2:
                self._st_head.append(rec_ln)
                self._st_head_b += rb
            else:
                self._trunc_store = True
                self._st_tail.append(rec_ln)

        s = cleaned.strip()
        if not s:
            return
        if len(self._head) < 12:
            self._head.append((ln_no, stream, cleaned))
        self._tail.append((ln_no, stream, cleaned))

        if _DIFF_HDR_RE.match(cleaned) or _GIT_STAT_RE.match(cleaned):
            if _DIFF_HDR_RE.match(cleaned):
                self._is_diff = True
            if len(self._git_items) < 40:
                self._git_items.append(f"L{ln_no}: {cleaned[:160]}")
            else:
                self._git_trunc = True
        else:
            m_rg = _RG_RE.match(cleaned)
            if m_rg and not s.startswith(("http://", "https://")) and len(self._rg) < 40:
                hits = self._rg.setdefault(m_rg.group(1), [])
                if len(hits) < 4:
                    hits.append(f"L{m_rg.group(2)}: {m_rg.group(4).strip()[:120]}")

        if _TEST_NOISE_RE.match(cleaned):
            nt = diagnostic_fingerprint(s, is_signal=False)
            if nt and (nt in self._noise or len(self._noise) < 512):
                self._noise[nt] = self._noise.get(nt, 0) + 1
            return

        if _COMP_CONT_RE.match(cleaned) and self._last_grp is not None:
            if self._last_grp.context is not None and len(self._last_grp.context) < 3:
                self._last_grp.context.append(cleaned[:180])
            return

        if _SIGNAL_RE.search(s):
            fp = diagnostic_fingerprint(s, is_signal=True)
            grp = self._groups.get(fp)
            if grp is not None:
                grp.count += 1
                self._last_grp = grp
            elif len(self._groups) < MAX_GROUPS:
                grp = _DiagGroup(len(self._groups) + 1, fp, ln_no, stream, s[:220], 1, [])
                self._groups[fp] = grp
                self._last_grp = grp
            else:
                self._extra_groups += 1
                self._last_grp = None
            if (
                self._capture_recovery
                and self._trunc_store
                and self._st_sig_b < MAX_STORED_RECORD_BYTES // 3
            ):
                sl = f"{ln_no}:[{stream[0]}] {cleaned}"
                self._st_sig.append(sl)
                self._st_sig_b += len(sl.encode("utf-8", "replace")) + 1
        else:
            self._last_grp = None
            if _SUMMARY_RE.search(s) and len(self._summaries) < 16:
                self._summaries.append((ln_no, s[:220]))
            nt = diagnostic_fingerprint(s, is_signal=False)
            if nt and (nt in self._noise or len(self._noise) < 512):
                self._noise[nt] = self._noise.get(nt, 0) + 1

    def bypass_chunks(self) -> list[tuple[str, bytes]]:
        with self._lock:
            return list(self._bypass_chunks)

    def build_recovery_payload(self) -> tuple[bytes, list[dict[str, Any]], bool]:
        with self._lock:
            parts = list(self._st_head)
            if self._trunc_store:
                parts.append("--- [omitted middle lines due to bounded recovery quota] ---")
                if self._st_sig:
                    parts.extend(["--- [captured diagnostic lines] ---", *self._st_sig])
                if self._st_tail:
                    parts.extend(["--- [trailing lines] ---", *self._st_tail])
            body = "\n".join(parts).encode("utf-8", "replace")
            if len(body) > MAX_STORED_RECORD_BYTES:
                body = body[:MAX_STORED_RECORD_BYTES]
                self._trunc_store = True
            groups = [
                {
                    "id": g.group_id,
                    "fp": g.fingerprint,
                    "line": g.first_line,
                    "stream": g.stream,
                    "count": g.count,
                    "sample": g.sample,
                    "context": list(g.context or ()),
                }
                for g in self._groups.values()
            ]
            return body, groups, self._trunc_store

    def first_summary_line(self) -> str:
        with self._lock:
            if self._summaries:
                return self._summaries[-1][1]
            if self._tail:
                return self._tail[-1][2][:200]
            return ""

    def _make_result(
        self,
        *,
        md: str,
        bypassed: bool,
        binary: bool,
        fmt: str,
        comp_b: int,
        lines_out: int,
        red_cnt: int,
        omit_g: int,
        exit_code: int | None,
        rec_h: str | None,
    ) -> CompressionResult:
        raw_b = self._raw_bytes
        red_pct = (
            0.0 if (bypassed or raw_b == 0) else round((1.0 - comp_b / raw_b) * 100.0, 2)
        )
        omit_b = 0 if bypassed else max(0, raw_b - comp_b)
        return CompressionResult(
            markdown=md,
            bypassed=bypassed,
            binary_detected=binary,
            fmt=fmt,
            raw_bytes=raw_b,
            stdout_bytes=self._stdout_bytes,
            stderr_bytes=self._stderr_bytes,
            compressed_bytes=comp_b,
            reduction_pct=red_pct,
            lines_in=0 if binary else self._lines_in,
            lines_out=lines_out,
            redacted_count=0 if bypassed else red_cnt,
            omitted_bytes=omit_b,
            omitted_groups=omit_g,
            recovery_handle=rec_h,
            truncated_storage=self._trunc_store,
            metadata={
                "ontograph_compressed": not bypassed,
                "bypassed": bypassed,
                "redacted": not bypassed,
                "format": fmt,
                "exit_code": exit_code,
                "raw_bytes": raw_b,
                "compressed_bytes": comp_b,
                "redacted_count": 0 if bypassed else red_cnt,
                "omitted_bytes": omit_b,
                "omitted_groups": omit_g,
                "recovery_handle": rec_h,
            },
        )

    def finish(
        self, *, exit_code: int | None = None, recovery_handle: str | None = None
    ) -> CompressionResult:
        with self._lock:
            if not self._flushed:
                for s in ("stdout", "stderr"):
                    rem = self._dec[s].decode(b"", final=True)
                    if rem:
                        self._ingest(rem, s)
                    if self._part[s]:
                        self._on_line(self._part[s], s)
                        self._part[s] = ""
                self._flushed = True

            raw_b = self._raw_bytes
            red_cnt = self._redactor.redaction_count
            fmt = _detect_format(self._argv, [ln for _, _, ln in self._head])
            ec_lbl = f", exit={exit_code}" if exit_code is not None else ""

            if self._binary:
                md = (
                    f"# Binary Output Detected ({raw_b:,} B{ec_lbl})\n"
                    "Binary stream not compressed to avoid corruption; use `--raw` for output."
                )
                return self._make_result(
                    md=md, bypassed=False, binary=True, fmt="binary",
                    comp_b=len(md.encode()), lines_out=2, red_cnt=red_cnt,
                    omit_g=0, exit_code=exit_code, rec_h=None,
                )
            if raw_b == 0:
                return self._make_result(
                    md=f"# Compressed Output (EMPTY{ec_lbl})",
                    bypassed=self._bypass_ok, binary=False,
                    fmt="empty", comp_b=0, lines_out=0, red_cnt=0, omit_g=0,
                    exit_code=exit_code, rec_h=None,
                )
            if self._bypass_ok:
                raw_txt = b"".join(c for _, c in self._bypass_chunks).decode("utf-8", "replace")
                return self._make_result(
                    md=raw_txt, bypassed=True, binary=False, fmt=fmt, comp_b=raw_b,
                    lines_out=self._lines_in, red_cnt=0, omit_g=0, exit_code=exit_code, rec_h=None,
                )

            out = [
                f"# Compressed Output (fmt={fmt}{ec_lbl}, raw={raw_b:,} B, "
                f"lines={self._lines_in}, redactions={red_cnt})"
            ]
            omitted_g = self._extra_groups

            if fmt == "json":
                if not self._jover and self._jbuf:
                    j_sum = _summarize_json("\n".join(self._jbuf), self._max_bytes)
                    if j_sum:
                        out.extend(["", j_sum])
                elif self._jover:
                    out.append(
                        "\n## Structured JSON Note\n"
                        "- Oversized JSON (>64 KiB); omitted full parse to bound memory "
                        "(preview is not standalone JSON; use recovery handle or `--raw`)."
                    )

            groups = list(self._groups.values())
            if groups:
                out.append("\n## Errors, Failures & Diagnostics")
                for g in groups[:40]:
                    rep = f" (x{g.count})" if g.count > 1 else ""
                    stag = "[stderr] " if g.stream == "stderr" and self._stdout_bytes > 0 else ""
                    out.append(f"- L{g.first_line}: {stag}{g.sample}{rep}")
                    out.extend(f"  {c}" for c in (g.context or ())[:2])
                if len(groups) > 40:
                    omitted_g += len(groups) - 40
                if omitted_g > 0:
                    out.append(f"- ... ({omitted_g} additional distinct diagnostic groups omitted)")

            if fmt == "git_search":
                if self._git_items:
                    title = (
                        "\n## Diff Summary [TRUNCATED - not apply-ready]"
                        if self._is_diff
                        else "\n## Git Status Summary"
                    )
                    out.append(title)
                    out.extend(f"- {h}" for h in self._git_items[:24])
                    if self._git_trunc or len(self._git_items) > 24:
                        out.append("- ... (additional entries omitted)")
                elif self._rg and not groups:
                    out.append("\n## Search Matches (grouped by file)")
                    for fp, hits in list(self._rg.items())[:16]:
                        out.append(f"- {fp}: {' | '.join(hits[:3])}")

            sum_out: list[str] = []
            seen_s: set[int] = set()
            for ln_no, stxt in self._summaries[:10]:
                nt_s = diagnostic_fingerprint(stxt, is_signal=False)
                if nt_s and self._noise.get(nt_s, 0) >= 3:
                    continue
                seen_s.add(ln_no)
                sum_out.append(f"- L{ln_no}: {stxt}")
            for ln_no, strm, txt in list(self._tail)[-8:]:
                if ln_no in seen_s or len(sum_out) >= 12:
                    continue
                st = txt.strip()
                if not st or _SIGNAL_RE.search(st):
                    continue
                nt = diagnostic_fingerprint(st, is_signal=False)
                if nt and self._noise.get(nt, 0) >= 3 and not _SUMMARY_RE.search(st):
                    continue
                stag = "[stderr] " if strm == "stderr" and self._stdout_bytes > 0 else ""
                sum_out.append(f"- L{ln_no}: {stag}{st[:220]}")
            if sum_out:
                out.append("\n## Summary / Tail")
                out.extend(sum_out[:10])

            rep_noise = [
                (cnt, tpl)
                for tpl, cnt in sorted(self._noise.items(), key=lambda kv: (-kv[1], kv[0]))
                if cnt >= 3 and not _SIGNAL_RE.search(tpl)
            ][:5]
            if rep_noise:
                out.append("\n## Collapsed Repeated Noise")
                out.extend(f"- [x{cnt}] {tpl[:140]}" for cnt, tpl in rep_noise)

            if len(out) == 1:
                out.append("\n## Output Preview")
                out.extend(f"- L{ln_no}: {txt[:200]}" for ln_no, _st, txt in self._head[:8])
                if self._lines_in > 12:
                    out.append(f"- ... ({self._lines_in - 12} lines omitted)")
                    out.extend(
                        f"- L{ln_no}: {txt[:200]}" for ln_no, _st, txt in list(self._tail)[-4:]
                    )

            footer = (
                f"\nRecovery: `ontograph recover {recovery_handle}` (redacted; no rerun)"
                if recovery_handle
                else ""
            )
            body_cap = (
                max(128, self._max_bytes - len(footer.encode()) - 4) if footer else self._max_bytes
            )
            md = _clamp_utf8_md(
                _clamp_utf8_md("\n".join(out), body_cap) + footer, self._max_bytes
            )
            comp_b = len(md.encode("utf-8", "replace"))
            return self._make_result(
                md=md, bypassed=False, binary=False, fmt=fmt, comp_b=comp_b,
                lines_out=len(md.splitlines()), red_cnt=red_cnt, omit_g=omitted_g,
                exit_code=exit_code, rec_h=recovery_handle,
            )


def _shash(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()[:24] if sid else ""


class TerminalRecoveryStore:
    """Bounded, redacted, workspace-scoped SQLite recovery store outside indexed repos."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        max_total_bytes: int = MAX_STORE_TOTAL_BYTES,
        max_records: int = MAX_STORE_RECORDS,
        ttl_s: float = DEFAULT_RECOVERY_TTL_S,
    ) -> None:
        self._dir = cache_dir
        self._db = cache_dir / "terminal_recovery.sqlite"
        self._max_b = max(65_536, int(max_total_bytes))
        self._max_n = max(2, int(max_records))
        self._ttl_s = max(0.05, float(ttl_s))
        self._lock = threading.Lock()

    def _reset(self) -> None:
        for suf in ("", "-wal", "-shm"):
            p = Path(str(self._db) + suf)
            with contextlib.suppress(OSError):
                if p.exists():
                    p.unlink()

    def _connect(self) -> sqlite3.Connection:
        ensure_private_dir(self._dir)
        for attempt in range(2):
            try:
                conn = sqlite3.connect(str(self._db), timeout=2.0)
                with contextlib.suppress(OSError):
                    os.chmod(self._db, 0o600)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS runs ("
                    "handle TEXT PRIMARY KEY, ws TEXT NOT NULL, sh TEXT NOT NULL,"
                    "created REAL NOT NULL, expires REAL NOT NULL, argv TEXT NOT NULL,"
                    "cwd TEXT NOT NULL, rc INTEGER NOT NULL, fmt TEXT NOT NULL,"
                    "raw_b INTEGER NOT NULL, comp_b INTEGER NOT NULL, red_n INTEGER NOT NULL,"
                    "omit_b INTEGER NOT NULL, rec_b INTEGER NOT NULL DEFAULT 0,"
                    "st_b INTEGER NOT NULL, trunc INTEGER NOT NULL, grps TEXT NOT NULL,"
                    "body BLOB NOT NULL)"
                )
                conn.commit()
                return conn
            except sqlite3.DatabaseError:
                if attempt == 0:
                    self._reset()
                    continue
                raise
        raise sqlite3.DatabaseError("Cannot open recovery DB")

    def disk_usage_bytes(self) -> int:
        tot = 0
        for suf in ("", "-wal", "-shm"):
            p = Path(str(self._db) + suf)
            with contextlib.suppress(OSError):
                if p.exists():
                    tot += p.stat().st_size
        return tot

    def delete(self, handle: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM runs WHERE handle = ?", (handle,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def _evict(self, conn: sqlite3.Connection, now: float) -> None:
        conn.execute("DELETE FROM runs WHERE expires <= ?", (now,))
        rows = conn.execute("SELECT handle, st_b FROM runs ORDER BY created ASC").fetchall()
        deleted = False
        while len(rows) > self._max_n:
            conn.execute("DELETE FROM runs WHERE handle = ?", (rows.pop(0)[0],))
            deleted = True
        tot = sum(int(r[1]) for r in rows)
        while len(rows) > 1 and tot > self._max_b:
            h, sb = rows.pop(0)
            conn.execute("DELETE FROM runs WHERE handle = ?", (h,))
            tot -= int(sb)
            deleted = True
        if deleted or self.disk_usage_bytes() > self._max_b:
            conn.commit()
            with contextlib.suppress(sqlite3.DatabaseError):
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            while len(rows) > 1 and self.disk_usage_bytes() > self._max_b:
                h, _sb = rows.pop(0)
                conn.execute("DELETE FROM runs WHERE handle = ?", (h,))
                conn.commit()
                with contextlib.suppress(sqlite3.DatabaseError):
                    conn.execute("VACUUM")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def save(
        self,
        *,
        workspace_id: str,
        argv: Sequence[str],
        cwd: str,
        exit_code: int,
        fmt: str,
        raw_bytes: int,
        compressed_bytes: int,
        redacted_count: int,
        omitted_bytes: int,
        redacted_body: bytes,
        groups: list[dict[str, Any]],
        truncated_storage: bool,
        session_id: str = "",
        handle: str | None = None,
    ) -> str:
        tok = handle or f"trun_{secrets.token_urlsafe(16)}"
        now = time.time()
        zblob = zlib.compress(redacted_body[:MAX_STORED_RECORD_BYTES], level=1)
        red = ProductionRedactor()
        safe_argv = [red.redact_line(str(a)[:240]) for a in argv[:24]]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO runs VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?)",
                    (
                        tok, workspace_id, _shash(session_id), now, now + self._ttl_s,
                        json.dumps(safe_argv, separators=(",", ":")), cwd[:512], int(exit_code),
                        fmt, int(raw_bytes), int(compressed_bytes), int(redacted_count),
                        int(omitted_bytes), len(zblob), 1 if truncated_storage else 0,
                        json.dumps(groups[:MAX_GROUPS], separators=(",", ":")), zblob,
                    ),
                )
                self._evict(conn, now)
                conn.commit()
            finally:
                conn.close()
        return tok

    def recover(
        self,
        handle: str,
        *,
        workspace_id: str,
        session_id: str = "",
        line_start: int | None = None,
        line_end: int | None = None,
        search: str | None = None,
        group_index: int | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> dict[str, Any]:
        if not handle or not handle.startswith("trun_") or len(handle) > 64:
            return {"ok": False, "status": "INVALID_HANDLE", "error": "invalid_handle"}
        now = time.time()
        cap = max(256, min(16_384, int(max_bytes)))
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT ws, sh, expires, argv, cwd, rc, fmt, raw_b, comp_b, "
                    "rec_b, trunc, grps, body FROM runs WHERE handle = ?",
                    (handle,),
                ).fetchone()
                if row is None:
                    return {"ok": False, "status": "NOT_FOUND", "error": "unknown_or_evicted"}
                if float(row[2]) <= now:
                    conn.execute("DELETE FROM runs WHERE handle = ?", (handle,))
                    conn.commit()
                    return {"ok": False, "status": "EXPIRED", "error": "handle_expired"}
                if str(row[0]) != workspace_id:
                    return {"ok": False, "status": "FORBIDDEN", "error": "workspace_mismatch"}
                if str(row[1]) and _shash(session_id) != str(row[1]):
                    return {"ok": False, "status": "FORBIDDEN", "error": "session_mismatch"}
                try:
                    lines = zlib.decompress(row[12]).decode("utf-8", "replace").splitlines()
                    groups = json.loads(str(row[11]))
                    argv_l = json.loads(str(row[3]))
                except Exception:
                    return {"ok": False, "status": "CORRUPT", "error": "record_corrupt"}

                out = [
                    f"# Recovered Output ({handle}, exit={int(row[5])}, fmt={row[6]})",
                    f"Command: {' '.join(argv_l)[:180]} | cwd={row[4]} | redacted=True",
                ]
                if int(row[10]):
                    out.append("Note: storage cap reached; middle lines omitted.")
                if group_index is not None:
                    mg = next((g for g in groups if int(g.get("id", -1)) == int(group_index)), None)
                    if mg is None:
                        out.append(f"Group {group_index} not found (1..{len(groups)}).")
                    else:
                        out.append(f"\n## Group #{mg['id']} (x{mg['count']}, L{mg['line']})")
                        out.append(str(mg["sample"]))
                        out.extend(f"  {c}" for c in mg.get("context", ()))
                elif search:
                    term = search.lower()
                    hits: list[str] = []
                    for i, ln in enumerate(lines):
                        if term in ln.lower():
                            hits.extend(lines[max(0, i - 1) : min(len(lines), i + 2)])
                            hits.append("---")
                            if len(hits) >= 60:
                                break
                    out.append(f"\n## Search: {search!r}")
                    out.extend(hits or ["(no matches)"])
                else:
                    ls = max(1, int(line_start or 1))
                    le = max(ls, int(line_end or (ls + 79)))
                    out.append(f"\n## Lines {ls}-{le}")
                    out.extend(lines[ls - 1 : le] or ["(range outside stored lines)"])

                md = _clamp_utf8_md("\n".join(out), cap)
                rec_b = len(md.encode("utf-8", "replace"))
                new_rec = int(row[9]) + rec_b
                conn.execute("UPDATE runs SET rec_b = ? WHERE handle = ?", (new_rec, handle))
                conn.commit()
                if session_id:
                    with contextlib.suppress(Exception):
                        from ontograph.intelligence.session_ledger import (
                            SharedSessionLedger,
                            resolve_session_identity,
                        )

                        r_ident = resolve_session_identity(
                            workspace_id=workspace_id,
                            host_app="cli",
                            host_session_id=session_id,
                            trusted_source=True,
                        )
                        SharedSessionLedger(self._dir).record_metrics(
                            r_ident, recovery_bytes=rec_b
                        )
                with contextlib.suppress(Exception):
                    from ontograph.mcp.roi import WorkspaceROILedger

                    WorkspaceROILedger(self._dir).record(
                        bytes_delivered=rec_b,
                        original_output_bytes=rec_b,
                        recovery_bytes_delivered=rec_b,
                    )
                raw_b, comp_b = int(row[7]), int(row[8])
                cum_red = (
                    round((1.0 - (comp_b + new_rec) / max(1, raw_b)) * 100.0, 2) if raw_b else 0.0
                )
                return {
                    "ok": True, "status": "OK", "handle": handle, "exit_code": int(row[5]),
                    "recovered_bytes": rec_b, "cumulative_recovered_bytes": new_rec,
                    "cumulative_reduction_pct": cum_red, "markdown": md,
                }
            finally:
                conn.close()


def _posix_rc(rc: int) -> int:
    return (128 + (-rc)) if (os.name == "posix" and rc < 0) else int(rc)


def _launch_proc(
    cmd: list[str], err_io: BinaryIO, **kw: Any
) -> tuple[subprocess.Popen[Any] | None, int, str | None]:
    try:
        return subprocess.Popen(cmd, shell=False, **kw), 0, None
    except FileNotFoundError as exc:
        msg = f"ontograph run: command not found: {cmd[0]} ({exc})\n"
        err_io.write(msg.encode("utf-8", "replace"))
        err_io.flush()
        return None, 127, "command_not_found"
    except PermissionError as exc:
        msg = f"ontograph run: permission denied: {cmd[0]} ({exc})\n"
        err_io.write(msg.encode("utf-8", "replace"))
        err_io.flush()
        return None, 126, "permission_denied"
    except OSError as exc:
        msg = f"ontograph run: launch failed: {cmd[0]} ({exc})\n"
        err_io.write(msg.encode("utf-8", "replace"))
        err_io.flush()
        return None, 126, str(exc)


def run_wrapped_command(
    argv: Sequence[str],
    *,
    workspace: str | Path = ".",
    cache_dir: Path | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    raw_passthrough: bool = False,
    force_compress: bool = False,
    session_id: str = "",
    stdout_io: BinaryIO | None = None,
    stderr_io: BinaryIO | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run argv (shell=False), stream stdout/stderr safely, compress if noisy, keep exit code."""
    cmd = list(argv[1:] if argv and argv[0] == "--" else argv)
    out_io = stdout_io if stdout_io is not None else sys.stdout.buffer
    err_io = stderr_io if stderr_io is not None else sys.stderr.buffer
    if not cmd:
        err_io.write(b"ontograph run: missing command (usage: ontograph run -- <cmd> [args...])\n")
        err_io.flush()
        return 2, {"ok": False, "launch_error": "missing_command", "exit_code": 2}

    ws_root = WorkspaceJail(workspace).root
    ws_id = workspace_id_for(ws_root)
    cdir = cache_dir if cache_dir is not None else default_workspace_cache_dir(ws_root)
    caller_cwd = str(Path.cwd())

    auto_tty = (
        not force_compress
        and stdout_io is None
        and sys.stdin.isatty()
        and sys.stdout.isatty()
        and Path(cmd[0]).name in _INTERACTIVE_BINS
    )
    t0 = time.perf_counter()
    if raw_passthrough or auto_tty:
        pipe_raw = stdout_io is not None or stderr_io is not None
        rkw: dict[str, Any] = (
            {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE} if pipe_raw else {}
        )
        proc, err_rc, lerr = _launch_proc(cmd, err_io, **rkw)
        if proc is None:
            return err_rc, {"ok": False, "launch_error": lerr, "exit_code": err_rc}
        if pipe_raw:
            def _copy(pipe: Any, dst: BinaryIO) -> None:
                try:
                    while True:
                        buf = pipe.read(READ_CHUNK_BYTES)
                        if not buf:
                            break
                        dst.write(buf)
                finally:
                    with contextlib.suppress(Exception):
                        pipe.close()

            to = threading.Thread(target=_copy, args=(proc.stdout, out_io), daemon=True)
            te = threading.Thread(target=_copy, args=(proc.stderr, err_io), daemon=True)
            to.start()
            te.start()
            rc = _posix_rc(proc.wait())
            to.join(timeout=5.0)
            te.join(timeout=5.0)
            out_io.flush()
            err_io.flush()
        else:
            rc = _posix_rc(proc.wait())
        return rc, {
            "ok": rc == 0, "exit_code": rc, "raw_passthrough": True,
            "child_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    pkw: dict[str, Any] = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    if os.name == "posix":
        pkw["start_new_session"] = True
    proc, err_rc, lerr = _launch_proc(cmd, err_io, **pkw)
    if proc is None:
        return err_rc, {"ok": False, "launch_error": lerr, "exit_code": err_rc}

    comp = StreamingTerminalCompressor(
        argv=cmd, max_bytes=max_bytes, force_compress=force_compress, capture_recovery=True
    )
    r_errs: list[Exception] = []

    def _drain(pipe: Any, name: str) -> None:
        try:
            while True:
                data = pipe.read(READ_CHUNK_BYTES)
                if not data:
                    break
                comp.feed(data, stream=name)
        except Exception as exc:
            r_errs.append(exc)
        finally:
            with contextlib.suppress(Exception):
                pipe.close()

    t_out = threading.Thread(target=_drain, args=(proc.stdout, "stdout"), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, "stderr"), daemon=True)
    t_out.start()
    t_err.start()

    term_sig: list[int] = []
    prev_term: Any = None
    in_main = os.name == "posix" and threading.current_thread() is threading.main_thread()
    if in_main:
        def _on_term(signum: int, _frame: Any) -> None:
            term_sig.append(signum)
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signum)

        prev_term = signal.signal(signal.SIGTERM, _on_term)

    interrupted = False
    try:
        raw_rc = proc.wait()
    except KeyboardInterrupt:
        interrupted = True
        with contextlib.suppress(OSError):
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGINT)
            else:
                proc.terminate()
        try:
            raw_rc = proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            raw_rc = proc.wait()
    finally:
        if in_main and prev_term is not None:
            signal.signal(signal.SIGTERM, prev_term)
        t_out.join(timeout=5.0)
        t_err.join(timeout=5.0)

    child_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    exit_code = 130 if interrupted else (128 + term_sig[0] if term_sig else _posix_rc(raw_rc))

    tc0 = time.perf_counter()
    try:
        if r_errs:
            raise r_errs[0]
        pre = comp.finish(exit_code=exit_code)
        if pre.bypassed:
            for sname, chunk in comp.bypass_chunks():
                (err_io if sname == "stderr" else out_io).write(chunk)
            out_io.flush()
            err_io.flush()
            return exit_code, {
                "ok": exit_code == 0, "exit_code": exit_code, "bypassed": True,
                "fmt": pre.fmt, "raw_bytes": pre.raw_bytes, "compressed_bytes": pre.raw_bytes,
                "reduction_pct": 0.0, "child_ms": child_ms,
                "compression_ms": round((time.perf_counter() - tc0) * 1000.0, 2),
                "recovery_handle": None,
            }

        rec_h: str | None = None
        needs_rec = (
            not pre.binary_detected
            and pre.raw_bytes > 0
            and (pre.omitted_bytes > 0 or pre.lines_out < pre.lines_in or pre.truncated_storage)
        )
        body_b, grps, trunc_st = comp.build_recovery_payload()
        if needs_rec:
            cand_h = f"trun_{secrets.token_urlsafe(16)}"
            final = comp.finish(exit_code=exit_code, recovery_handle=cand_h)
            try:
                rec_h = TerminalRecoveryStore(cdir).save(
                    workspace_id=ws_id, argv=cmd, cwd=caller_cwd, exit_code=exit_code,
                    fmt=final.fmt, raw_bytes=final.raw_bytes,
                    compressed_bytes=final.compressed_bytes, redacted_count=final.redacted_count,
                    omitted_bytes=final.omitted_bytes, redacted_body=body_b, groups=grps,
                    truncated_storage=trunc_st, session_id=session_id, handle=cand_h,
                )
            except Exception:
                rec_h = None
                final = pre
        else:
            final = pre

        out_md = final.markdown
        delta_info: dict[str, Any] = {}
        if session_id and not final.binary_detected:
            with contextlib.suppress(Exception):
                from ontograph.intelligence.session_ledger import (
                    SharedSessionLedger,
                    resolve_session_identity,
                )

                s_ident = resolve_session_identity(
                    workspace_id=ws_id,
                    host_app="cli",
                    host_session_id=session_id,
                    trusted_source=True,
                )
                ledger = SharedSessionLedger(cdir)
                delta_info = ledger.record_and_diff_terminal_run(
                    s_ident,
                    argv=cmd,
                    exit_code=exit_code,
                    fmt=final.fmt,
                    groups=grps,
                    summary_line=comp.first_summary_line(),
                    recovery_handle=rec_h,
                )
                d_md = str(delta_info.get("delta_markdown") or "")
                if d_md:
                    out_md = _clamp_utf8_md(out_md + "\n" + d_md, max(256, int(max_bytes)))
                ledger.record_metrics(
                    s_ident,
                    compression_in_bytes=final.raw_bytes,
                    compression_out_bytes=len(out_md.encode("utf-8", "replace")),
                    command_executions=1,
                    cli_fallback_calls=1,
                )
        with contextlib.suppress(Exception):
            from ontograph.mcp.observability import append_local_obs_event

            append_local_obs_event(
                "cli.run",
                raw_bytes=final.raw_bytes,
                out_bytes=len(out_md.encode("utf-8", "replace")),
                exit_code=exit_code,
            )

        comp_ms = round((time.perf_counter() - tc0) * 1000.0, 2)
        out_b = len(out_md.encode("utf-8", "replace"))
        with contextlib.suppress(Exception):
            from ontograph.mcp.roi import WorkspaceROILedger

            WorkspaceROILedger(cdir).record(
                bytes_delivered=out_b,
                original_output_bytes=final.raw_bytes,
                bytes_removed=max(0, final.raw_bytes - out_b),
                terminal_bytes_compressed=final.raw_bytes,
                log_bytes_distilled=final.raw_bytes,
            )
        out_io.write((out_md + "\n").encode("utf-8", "replace"))
        out_io.flush()
        out_b = len(out_md.encode("utf-8", "replace"))
        return exit_code, {
            "ok": exit_code == 0, "exit_code": exit_code, "bypassed": False,
            "binary_detected": final.binary_detected, "fmt": final.fmt,
            "raw_bytes": final.raw_bytes, "compressed_bytes": out_b,
            "redacted_count": final.redacted_count,
            "omitted_bytes": max(0, final.raw_bytes - out_b),
            "omitted_groups": final.omitted_groups, "reduction_pct": final.reduction_pct,
            "child_ms": child_ms, "compression_ms": comp_ms, "recovery_handle": rec_h,
            "session_delta": delta_info if delta_info.get("has_previous") else None,
            "markdown": out_md, "metadata": final.metadata,
        }
    except Exception as exc:
        msg = f"ontograph run: compression failed ({exc}); child exited {exit_code}\n"
        err_io.write(msg.encode("utf-8", "replace"))
        err_io.flush()
        return exit_code, {
            "ok": exit_code == 0, "exit_code": exit_code,
            "compression_error": str(exc), "child_ms": child_ms,
        }


SEARCH_COMPACT_MIN_BYTES = 3_072
SEARCH_COMPACT_MIN_LINES = 35
SEARCH_DEFAULT_MAX_BYTES = 1_900

_OPENCODE_GREP_FILE_HDR_RE = re.compile(r"^([^\s:][^:\n]{1,320}\.[A-Za-z0-9]{1,12}):\s*$")
_OPENCODE_GREP_LINE_RE = re.compile(r"^\s+Line\s+(\d+):\s?(.*)$")
_SEARCH_DECL_RE = re.compile(
    r"(?:^|\s)(?:export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|type|interface|enum)\b|"
    r"(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait|impl)\s+\w|"
    r"(?:async\s+)?def\s+\w+\s*\(|class\s+\w+[\s:(<]|function\s+\w+\s*\(|"
    r"func\s+(?:\([^)]*\)\s*)?\w+\s*\(|override\s+\w+\s*\()"
)
_SEARCH_ERR_RE = re.compile(
    r"\b(?:throw\s+new\b|throw\s+|raise\s+|panic\(|Error\(|Exception\(|return\s+)"
)
_SEARCH_LOW_PRIO_PATH_RE = re.compile(
    r"(?i)(?:^|/)(?:node_modules|dist|build|out|vendor|target|\.venv|venv|"
    r"__pycache__|coverage|fixtures?|snapshots?|__snapshots__|type-tests|generated)/|"
    r"(?:\.min\.[cm]?js|\.d\.[cm]?ts|\.map|\.lock|package-lock\.json|pnpm-lock\.yaml)$"
)
_SEARCH_TEST_PATH_RE = re.compile(
    r"(?i)(?:^|/)(?:tests?|__tests__|spec|specs|integration-tests|e2e)/|"
    r"(?:\.(?:test|spec)\.[A-Za-z0-9]+|_test\.[A-Za-z0-9]+|/test_[^/]+\.py)$"
)
_INLINE_SOURCEMAP_RE = re.compile(r"//#\s*sourceMappingURL=data:[^;\s]+;base64,", re.I)
_INTERNAL_FRAME_RE = re.compile(
    r"(?:node_modules/|site-packages/|node:internal/|internal/modules/|<frozen |"
    r"\(\s*node:internal/|\bdist/register-[A-Za-z0-9_-]+\.[cm]?js:\d+)"
)
_CRASH_HEADER_RE = re.compile(
    r"^\s*(?:[A-Z]\w*(?:Error|Exception)\b|Traceback \(most recent call last\):|"
    r"panic:|thread '[^']+' panicked at|Caused by:|UnhandledPromiseRejection|Require stack:|"
    r"Exit code:\s*[1-9]\d*)"
)
_CRASH_SIGNAL_RE = re.compile(
    r"(?m)(?:^(?:[A-Z]\w*(?:Error|Exception)|Traceback \(most recent call last\):|"
    r"panic:|thread '[^']+' panicked at|Caused by:|UnhandledPromiseRejection|Require stack:)|"
    r"^\s+at\s+\S+.*:\d+(?::\d+)?|\bExit code:\s*[1-9]\d*)"
)


def _relativize_search_path(raw_path: str, workspace_root: str) -> str:
    p = raw_path.strip().replace("\\", "/")
    if workspace_root:
        ws = workspace_root.replace("\\", "/").rstrip("/") + "/"
        if p.startswith(ws):
            p = p[len(ws) :]
    if p.startswith("./"):
        p = p[2:]
    return p


def _search_file_tier(rel_path: str) -> int:
    if _SEARCH_LOW_PRIO_PATH_RE.search(rel_path):
        return 2
    if _SEARCH_TEST_PATH_RE.search(rel_path):
        return 1
    return 0


def _score_search_match(content: str) -> int:
    s = content.strip()
    if not s:
        return -5
    score = 0
    if _SEARCH_DECL_RE.search(s):
        score += 4
    if _SEARCH_ERR_RE.search(s):
        score += 3
    if s.startswith(("//", "#", "/*", "*", "<!--")):
        score -= 2
    elif s.startswith(("import ", "from ", "use ", "require(")):
        score -= 1
    else:
        score += 1
    return score


def _compact_glob_list(
    lines: list[str],
    *,
    workspace_root: str,
    raw_bytes: int,
    red_cnt: int,
    max_bytes: int,
    max_dirs: int,
    max_per_dir: int,
    recovery_handle: str | None,
    recovery_status: str,
) -> tuple[str, int, int]:
    """Group oversized glob/file-listing outputs by parent directory."""
    by_dir: OrderedDict[str, list[str]] = OrderedDict()
    total_paths = 0
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("Found "):
            continue
        rel = _relativize_search_path(s, workspace_root)
        if not rel or " " in rel[:4] and "/" not in rel:
            continue
        total_paths += 1
        if "/" in rel:
            dname, bname = rel.rsplit("/", 1)
        else:
            dname, bname = ".", rel
        by_dir.setdefault(dname, []).append(bname)

    if total_paths < 12:
        return "", 0, 0

    ranked_dirs = sorted(
        by_dir.items(),
        key=lambda kv: (_search_file_tier(kv[0] + "/x"), -len(kv[1]), kv[0]),
    )
    shown_dirs = 0
    shown_files = 0
    out_lines = [
        f"# File Search ({total_paths} files across {len(by_dir)} dirs)"
    ]
    for dname, files in ranked_dirs[:max_dirs]:
        shown_dirs += 1
        keep = files[:max_per_dir]
        shown_files += len(keep)
        extra = len(files) - len(keep)
        suffix = f" (+{extra} more)" if extra > 0 else ""
        out_lines.append(f"- {dname}/: {', '.join(keep)}{suffix}")

    omitted_files = max(0, total_paths - shown_files)
    omitted_dirs = max(0, len(by_dir) - shown_dirs)
    rec_part = (
        f" Recovery: `ontograph recover {recovery_handle}` ({recovery_status}; no rerun)"
        if recovery_handle
        else f" Recovery: {recovery_status}"
    )
    footer = (
        f"[OntoGraph: compacted {total_paths} files across {len(by_dir)} dirs -> "
        f"showing {shown_files} in {shown_dirs} dirs ({omitted_dirs} dirs, "
        f"{omitted_files} files omitted); narrow glob pattern.{rec_part}]"
    )
    body_cap = max(256, max_bytes - len(footer.encode("utf-8", "replace")) - 4)
    md = _clamp_utf8_md("\n".join(out_lines), body_cap) + "\n" + footer
    return md, total_paths, omitted_files


def compact_search_output(
    raw_text: str,
    *,
    tool_name: str = "grep",
    command: str = "",
    pattern: str = "",
    workspace_root: str = "",
    exit_code: int | None = None,
    max_bytes: int = SEARCH_DEFAULT_MAX_BYTES,
    max_files: int = 12,
    max_matches_per_file: int = 4,
    recovery_handle: str | None = None,
    recovery_status: str = "full",
) -> tuple[CompressionResult, bytes]:
    """Evidence-aware, recoverable compactor for native grep/glob and shell rg/grep floods.

    Returns `(CompressionResult, redacted_recovery_body_bytes)`.
    Never truncates short/unstructured output; preserves exact `path:line` coordinates,
    omitted counts, and explicit recovery availability.
    """
    raw_b = raw_text.encode("utf-8", errors="replace")
    raw_len = len(raw_b)
    red = ProductionRedactor()
    raw_lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines = raw_lines[:-1]
    clean_lines = [_clean_line(red.redact_line(ln)) for ln in raw_lines]
    red_cnt = red.redaction_count
    rec_body = "\n".join(
        f"{idx + 1}:[s] {ln}" for idx, ln in enumerate(clean_lines)
    ).encode("utf-8", "replace")
    if len(rec_body) > MAX_STORED_RECORD_BYTES:
        rec_body = rec_body[:MAX_STORED_RECORD_BYTES]
        trunc_st = True
    else:
        trunc_st = False

    def _passthrough() -> tuple[CompressionResult, bytes]:
        out_txt = "\n".join(clean_lines) if red_cnt > 0 else raw_text
        out_b = len(out_txt.encode("utf-8", "replace"))
        return (
            CompressionResult(
                markdown=out_txt,
                bypassed=(red_cnt == 0),
                binary_detected=False,
                fmt="search",
                raw_bytes=raw_len,
                stdout_bytes=raw_len,
                stderr_bytes=0,
                compressed_bytes=out_b,
                reduction_pct=(
                    0.0
                    if red_cnt == 0
                    else round((1.0 - out_b / max(1, raw_len)) * 100.0, 2)
                ),
                lines_in=len(clean_lines),
                lines_out=len(clean_lines),
                redacted_count=red_cnt,
                omitted_bytes=0,
                omitted_groups=0,
                recovery_handle=None,
                truncated_storage=trunc_st,
                metadata={
                    "ontograph_compressed": False,
                    "bypassed": red_cnt == 0,
                    "format": "search",
                    "exit_code": exit_code,
                    "raw_bytes": raw_len,
                    "compressed_bytes": out_b,
                    "recovery_status": "not_needed",
                },
            ),
            rec_body,
        )

    if tool_name.strip().lower() == "glob":
        md_glob, tot_p, omit_p = _compact_glob_list(
            clean_lines,
            workspace_root=workspace_root,
            raw_bytes=raw_len,
            red_cnt=red_cnt,
            max_bytes=max_bytes,
            max_dirs=max_files,
            max_per_dir=max_matches_per_file,
            recovery_handle=recovery_handle,
            recovery_status="partial" if trunc_st else recovery_status,
        )
        if not md_glob or len(md_glob.encode("utf-8", "replace")) >= raw_len:
            return _passthrough()
        comp_b = len(md_glob.encode("utf-8", "replace"))
        return (
            CompressionResult(
                markdown=md_glob,
                bypassed=False,
                binary_detected=False,
                fmt="search_glob",
                raw_bytes=raw_len,
                stdout_bytes=raw_len,
                stderr_bytes=0,
                compressed_bytes=comp_b,
                reduction_pct=round((1.0 - comp_b / max(1, raw_len)) * 100.0, 2),
                lines_in=len(clean_lines),
                lines_out=len(md_glob.splitlines()),
                redacted_count=red_cnt,
                omitted_bytes=max(0, raw_len - comp_b),
                omitted_groups=omit_p,
                recovery_handle=recovery_handle,
                truncated_storage=trunc_st,
                metadata={
                    "ontograph_compressed": True,
                    "bypassed": False,
                    "format": "search_glob",
                    "exit_code": exit_code,
                    "raw_bytes": raw_len,
                    "compressed_bytes": comp_b,
                    "total_matches": tot_p,
                    "omitted_matches": omit_p,
                    "recovery_handle": recovery_handle,
                    "recovery_status": "partial" if trunc_st else recovery_status,
                },
            ),
            rec_body,
        )

    # Parse both `path:line(:col)?:content` and OpenCode grouped `path:\n  Line N: content`.
    file_hits: OrderedDict[str, list[tuple[int, str]]] = OrderedDict()
    cur_file = ""
    total_matches = 0
    for ln in clean_lines:
        if not ln.strip():
            continue
        if ln.startswith("Found ") and " match" in ln:
            continue
        m_rg = _RG_RE.match(ln)
        if m_rg and not ln.lstrip().startswith(("http://", "https://")):
            rel = _relativize_search_path(m_rg.group(1), workspace_root)
            if rel:
                file_hits.setdefault(rel, []).append((int(m_rg.group(2)), m_rg.group(4)))
                total_matches += 1
                cur_file = rel
                continue
        m_hdr = _OPENCODE_GREP_FILE_HDR_RE.match(ln)
        if m_hdr and not ln.startswith(" "):
            cur_file = _relativize_search_path(m_hdr.group(1), workspace_root)
            continue
        m_oc = _OPENCODE_GREP_LINE_RE.match(ln)
        if m_oc and cur_file:
            file_hits.setdefault(cur_file, []).append((int(m_oc.group(1)), m_oc.group(2)))
            total_matches += 1
            continue

    if total_matches < 3 or not file_hits:
        return _passthrough()

    # Rank files: source first, reserve up to 2 slots for tests, low-prio last.
    tier0 = [fp for fp in file_hits if _search_file_tier(fp) == 0]
    tier1 = [fp for fp in file_hits if _search_file_tier(fp) == 1]
    tier2 = [fp for fp in file_hits if _search_file_tier(fp) == 2]

    def _file_rank_key(fp: str) -> tuple[int, int]:
        hits = file_hits[fp]
        best_sc = max((_score_search_match(c) for _, c in hits), default=0)
        return (-best_sc, -min(len(hits), 8))

    def _interleave_by_pkg(files: list[str]) -> list[str]:
        by_pkg: OrderedDict[str, list[str]] = OrderedDict()
        for fp in files:
            pkg = fp.split("/", 1)[0] if "/" in fp else "."
            by_pkg.setdefault(pkg, []).append(fp)
        out_f: list[str] = []
        while by_pkg:
            empty_pkgs: list[str] = []
            for pkg, plist in by_pkg.items():
                out_f.append(plist.pop(0))
                if not plist:
                    empty_pkgs.append(pkg)
            for pkg in empty_pkgs:
                del by_pkg[pkg]
        return out_f

    tier0 = _interleave_by_pkg(sorted(tier0, key=_file_rank_key))
    tier1 = _interleave_by_pkg(sorted(tier1, key=_file_rank_key))
    tier2 = _interleave_by_pkg(sorted(tier2, key=_file_rank_key))

    selected_files: list[str] = []
    # Reserve up to 2 slots for test files when source files fill the cap.
    t1_reserve = min(2, len(tier1)) if tier0 else len(tier1)
    t0_cap = max(0, max_files - t1_reserve)
    selected_files.extend(tier0[:t0_cap])
    selected_files.extend(tier1[: max(0, max_files - len(selected_files))])
    if len(selected_files) < max_files:
        for fp in tier0[t0_cap:]:
            if len(selected_files) >= max_files:
                break
            selected_files.append(fp)
    if len(selected_files) < max_files:
        selected_files.extend(tier2[: max_files - len(selected_files)])

    eff_rec_status = "partial" if trunc_st else recovery_status
    rec_part = (
        f" Recovery: `ontograph recover {recovery_handle}` ({eff_rec_status}; no rerun)"
        if recovery_handle
        else f" Recovery: {eff_rec_status}"
    )

    # Render whole file blocks until budget fills so shown/omitted counts are 100% exact.
    eff_cap = max(512, int(max_bytes))
    q_tag = f" query={pattern[:60]!r}" if pattern else ""
    ec_tag = f" exit={exit_code}" if exit_code is not None else ""
    header = (
        f"# Search Results ({total_matches} matches across {len(file_hits)} files"
        f"{q_tag}{ec_tag})"
    )
    est_footer_b = 210 + len(rec_part.encode("utf-8", "replace"))
    body_cap = max(256, eff_cap - est_footer_b)
    used_b = len(header.encode("utf-8", "replace")) + 1

    eff_per_file = min(
        max_matches_per_file, 3 if len(selected_files) >= 8 else max_matches_per_file
    )
    shown_files = 0
    shown_matches = 0
    body_blocks: list[str] = []
    for fp in selected_files:
        hits = file_hits[fp]
        scored = [
            (_score_search_match(content), idx, ln_no, content)
            for idx, (ln_no, content) in enumerate(hits)
        ]
        scored.sort(key=lambda item: (-item[0], item[1]))
        chosen: list[tuple[int, str]] = []
        seen_norm: set[str] = set()
        for _sc, _idx, ln_no, content in scored:
            snip = re.sub(r"\s+", " ", content.strip())
            norm_k = snip[:80]
            if norm_k in seen_norm and len(hits) > eff_per_file:
                continue
            seen_norm.add(norm_k)
            chosen.append((ln_no, snip[:110] + ("..." if len(snip) > 110 else "")))
            if len(chosen) >= eff_per_file:
                break
        chosen.sort(key=lambda pair: pair[0])
        extra = len(hits) - len(chosen)
        extra_s = f", +{extra} more" if extra > 0 else ""
        hdr = f"{fp} ({len(hits)} hits{extra_s}):" if len(hits) > 1 else f"{fp}:"
        lines_blk = [hdr]
        for ln_no, snip in chosen:
            lines_blk.append(f"  L{ln_no}: {snip}")
        blk_txt = "\n".join(lines_blk)
        blk_b = len(blk_txt.encode("utf-8", "replace")) + 1
        if body_blocks and used_b + blk_b > body_cap:
            # Try fitting with just the top 1 match from this file for maximum file diversity.
            one_hdr = (
                f"{fp} ({len(hits)} hits, +{len(hits) - 1} more):"
                if len(hits) > 1
                else f"{fp}:"
            )
            one_txt = f"{one_hdr}\n  L{chosen[0][0]}: {chosen[0][1]}"
            one_b = len(one_txt.encode("utf-8", "replace")) + 1
            if used_b + one_b <= body_cap:
                body_blocks.append(one_txt)
                used_b += one_b
                shown_files += 1
                shown_matches += 1
            continue
        body_blocks.append(blk_txt)
        used_b += blk_b
        shown_files += 1
        shown_matches += len(chosen)

    omitted_files = max(0, len(file_hits) - shown_files)
    omitted_matches = max(0, total_matches - shown_matches)
    footer = (
        f"[OntoGraph: compacted {total_matches} matches across {len(file_hits)} files -> "
        f"showing top {shown_matches} in {shown_files} files "
        f"({omitted_files} files, {omitted_matches} matches omitted); "
        f"narrow pattern or pass path filter.{rec_part}]"
    )
    md = header + "\n" + "\n".join(body_blocks) + "\n" + footer
    comp_b = len(md.encode("utf-8", "replace"))
    if comp_b >= raw_len and red_cnt == 0:
        return _passthrough()

    return (
        CompressionResult(
            markdown=md,
            bypassed=False,
            binary_detected=False,
            fmt="search",
            raw_bytes=raw_len,
            stdout_bytes=raw_len,
            stderr_bytes=0,
            compressed_bytes=comp_b,
            reduction_pct=round((1.0 - comp_b / max(1, raw_len)) * 100.0, 2),
            lines_in=len(clean_lines),
            lines_out=len(md.splitlines()),
            redacted_count=red_cnt,
            omitted_bytes=max(0, raw_len - comp_b),
            omitted_groups=omitted_files,
            recovery_handle=recovery_handle,
            truncated_storage=trunc_st,
            metadata={
                "ontograph_compressed": True,
                "bypassed": False,
                "format": "search",
                "exit_code": exit_code,
                "raw_bytes": raw_len,
                "compressed_bytes": comp_b,
                "total_matches": total_matches,
                "total_files": len(file_hits),
                "shown_matches": shown_matches,
                "omitted_matches": omitted_matches,
                "omitted_files": omitted_files,
                "recovery_handle": recovery_handle,
                "recovery_status": eff_rec_status,
            },
        ),
        rec_body,
    )


def _is_minified_bundle_line(line: str) -> bool:
    if _INLINE_SOURCEMAP_RE.search(line):
        return True
    if len(line) < 500:
        return False
    ws_ratio = sum(1 for ch in line[:2000] if ch.isspace()) / min(len(line), 2000)
    return ws_ratio < 0.08 and any(
        tok in line[:2000]
        for tok in ("function(", "=>", "var ", "const ", "return ", "module.exports", ";")
    )


def has_runtime_crash_noise(raw_text: str, exit_code: int | None = None) -> bool:
    """Return True only when confirmed runtime crash / inline-sourcemap noise is present."""
    if not raw_text:
        return False
    has_sm = bool(_INLINE_SOURCEMAP_RE.search(raw_text))
    has_crash = bool(_CRASH_SIGNAL_RE.search(raw_text)) or (
        exit_code is not None and exit_code != 0
    )
    if has_sm and has_crash:
        return True
    if not has_crash:
        return False
    lines = raw_text.splitlines()
    if any(_is_minified_bundle_line(ln) for ln in lines[:40]):
        return True
    internal_run = 0
    max_internal_run = 0
    for ln in lines[:200]:
        if _INTERNAL_FRAME_RE.search(ln):
            internal_run += 1
            if internal_run > max_internal_run:
                max_internal_run = internal_run
        else:
            internal_run = 0
    return max_internal_run >= 5 and len(raw_text.encode("utf-8", "replace")) > 2_048


def sanitize_runtime_diagnostic(
    raw_text: str,
    *,
    command: str = "",
    workspace_root: str = "",
    exit_code: int | None = None,
    max_bytes: int = 2_048,
    recovery_handle: str | None = None,
    recovery_status: str = "full",
) -> tuple[CompressionResult, bytes]:
    """Strip inline base64 sourcemaps, minified bundle dumps, and internal frames from crashes.

    Preserves error class, error message, workspace stack frames, and exit status verbatim.
    """
    raw_b = raw_text.encode("utf-8", errors="replace")
    raw_len = len(raw_b)
    red = ProductionRedactor()
    raw_lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines = raw_lines[:-1]
    clean_lines = [_clean_line(red.redact_line(ln)) for ln in raw_lines]
    red_cnt = red.redaction_count
    rec_body = "\n".join(
        f"{idx + 1}:[s] {ln}" for idx, ln in enumerate(clean_lines)
    ).encode("utf-8", "replace")
    trunc_st = len(rec_body) > MAX_STORED_RECORD_BYTES
    if trunc_st:
        rec_body = rec_body[:MAX_STORED_RECORD_BYTES]

    out_lines: list[str] = []
    omitted_minified = 0
    omitted_frames = 0
    internal_buf: list[str] = []
    prev_was_minified = False

    def _flush_internal() -> None:
        nonlocal omitted_frames
        if not internal_buf:
            return
        if len(internal_buf) >= 3:
            out_lines.append(internal_buf[0][:180])
            omitted_frames += len(internal_buf) - 1
            out_lines.append(f"    [... {len(internal_buf) - 1} internal frames omitted ...]")
        else:
            out_lines.extend(f[:200] for f in internal_buf)
        internal_buf.clear()

    ws_norm = workspace_root.replace("\\", "/").rstrip("/") + "/" if workspace_root else ""

    for ln in clean_lines:
        # Drop giant whitespace caret pointer lines immediately following stripped minified code.
        if prev_was_minified and len(ln) > 120 and ln.strip() in ("^", "^^", "^^^", ""):
            continue
        prev_was_minified = False

        if _is_minified_bundle_line(ln):
            _flush_internal()
            omitted_minified += 1
            prev_was_minified = True
            kind = (
                "inline sourcemap/minified bundle"
                if _INLINE_SOURCEMAP_RE.search(ln)
                else "minified bundle line"
            )
            out_lines.append(f"[{kind} omitted ({len(ln.encode('utf-8', 'replace')):,} B)]")
            continue

        if _INTERNAL_FRAME_RE.search(ln) and (
            ln.lstrip().startswith(("at ", "❯ ", "File "))
            or ".pnpm/" in ln
            or "node_modules/" in ln
        ) and not _CRASH_HEADER_RE.match(ln):
            internal_buf.append(ln)
            continue

        _flush_internal()
        disp = ln.replace(ws_norm, "") if ws_norm else ln
        out_lines.append(disp[:300] + ("..." if len(disp) > 300 else ""))

    _flush_internal()

    eff_rec_status = "partial" if trunc_st else recovery_status
    rec_part = (
        f" Recovery: `ontograph recover {recovery_handle}` ({eff_rec_status}; no rerun)"
        if recovery_handle
        else f" Recovery: {eff_rec_status}"
    )
    ec_lbl = f" exit={exit_code}" if exit_code is not None else ""
    footer = (
        f"[OntoGraph: sanitized runtime diagnostic ({raw_len:,} B, "
        f"minified_omitted={omitted_minified}, internal_frames_omitted={omitted_frames}"
        f"{ec_lbl}).{rec_part}]"
    )
    eff_cap = max(512, int(max_bytes))
    body_cap = max(256, eff_cap - len(footer.encode("utf-8", "replace")) - 4)
    md = _clamp_utf8_md("\n".join(out_lines), body_cap) + "\n" + footer
    comp_b = len(md.encode("utf-8", "replace"))
    return (
        CompressionResult(
            markdown=md,
            bypassed=False,
            binary_detected=False,
            fmt="runtime_diagnostic",
            raw_bytes=raw_len,
            stdout_bytes=raw_len,
            stderr_bytes=0,
            compressed_bytes=comp_b,
            reduction_pct=round((1.0 - comp_b / max(1, raw_len)) * 100.0, 2),
            lines_in=len(clean_lines),
            lines_out=len(md.splitlines()),
            redacted_count=red_cnt,
            omitted_bytes=max(0, raw_len - comp_b),
            omitted_groups=omitted_minified + omitted_frames,
            recovery_handle=recovery_handle,
            truncated_storage=trunc_st,
            metadata={
                "ontograph_compressed": True,
                "bypassed": False,
                "format": "runtime_diagnostic",
                "exit_code": exit_code,
                "raw_bytes": raw_len,
                "compressed_bytes": comp_b,
                "omitted_minified": omitted_minified,
                "omitted_internal_frames": omitted_frames,
                "recovery_handle": recovery_handle,
                "recovery_status": eff_rec_status,
            },
        ),
        rec_body,
    )


__all__ = [
    "DEFAULT_MAX_BYTES",
    "SEARCH_COMPACT_MIN_BYTES",
    "SEARCH_COMPACT_MIN_LINES",
    "SEARCH_DEFAULT_MAX_BYTES",
    "SMALL_OUTPUT_BYPASS_BYTES",
    "CompressionResult",
    "StreamingTerminalCompressor",
    "TerminalRecoveryStore",
    "compact_search_output",
    "diagnostic_fingerprint",
    "has_runtime_crash_noise",
    "run_wrapped_command",
    "sanitize_runtime_diagnostic",
]
