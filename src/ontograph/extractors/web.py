"""Pure-Python Level B static extractors (JSONC, SQL, HTML, CSS, YAML/TOML/config) & HTTP utils."""

from __future__ import annotations

import json
import re
import tomllib
from html.parser import HTMLParser
from pathlib import Path

from ontograph.extractors.base import (
    ExtractedDataFact,
    ExtractedHttpFact,
    ExtractionResult,
)
from ontograph.index.inventory import ParseStatus

_SQL_TABLE_RE = re.compile(
    r"\b(?:CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?|FROM|JOIN|INTO|UPDATE)\s+"
    r"([`\"\[]?[A-Za-z_][A-Za-z0-9_.]*[`\"\]]?)",
    re.IGNORECASE,
)
_CSS_SEL_RE = re.compile(r"([#.][A-Za-z_-][A-Za-z0-9_-]*)\s*\{")
_YAML_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)\s*:", re.MULTILINE)
_ENV_KEY_RE = re.compile(r"^(?:export\s+)?([A-Z_][A-Z0-9_]*)\s*=", re.MULTILINE)
_PRISMA_MODEL_RE = re.compile(r"^\s*model\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", re.MULTILINE)
_PARAM_SEGMENT_RE = re.compile(
    r"(\$\{[^}]+\}|\{[A-Za-z0-9_]+\}|<(?:[A-Za-z_][A-Za-z0-9_]*:)?[A-Za-z_][A-Za-z0-9_]*>|"
    r"\[(?:\.\.\.)?[A-Za-z0-9_]+\]|:[A-Za-z0-9_]+)"
)


def clean_jsonc(raw: str) -> str:
    """Strip // and /* */ comments and trailing commas from JSONC without corrupting strings."""
    out: list[str] = []
    i = 0
    n = len(raw)
    in_str = False
    escaped = False

    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue

        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and raw[i + 1] == "/":
            i += 2
            while i < n and raw[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and raw[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1

    cleaned = "".join(out)
    # Remove simple trailing commas outside JSON string literals
    res_chars: list[str] = []
    in_s = False
    esc = False
    j = 0
    m = len(cleaned)
    while j < m:
        c = cleaned[j]
        if in_s:
            res_chars.append(c)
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
            res_chars.append(c)
            j += 1
        elif c == ",":
            k = j + 1
            while k < m and cleaned[k] in " \t\r\n":
                k += 1
            if k < m and cleaned[k] in "}]":
                j += 1
            else:
                res_chars.append(c)
                j += 1
        else:
            res_chars.append(c)
            j += 1
    return "".join(res_chars)


def parse_jsonc_object(raw: str) -> dict[str, object] | None:
    """Parse JSON or JSONC into a dict safely, returning None on failure."""
    try:
        loaded = json.loads(clean_jsonc(raw))
    except json.JSONDecodeError:
        return None
    return loaded if isinstance(loaded, dict) else None


def normalize_route(raw_path: str) -> str:
    """Normalize Express (:id), FastAPI ({id}), Next ([id]), and template (${id}) segments."""
    path = raw_path.strip()
    if not path:
        return "/"
    m = re.match(r"^https?://[^/]+(.*)$", path, flags=re.IGNORECASE)
    if m:
        path = m.group(1) or "/"
    path = path.split("?", 1)[0].split("#", 1)[0]
    path = re.sub(r"\$\{[^}]+\}", ":param", path)
    if not path.startswith("/"):
        path = "/" + path
    segments: list[str] = []
    for seg in path.split("/"):
        if not seg:
            continue
        if _PARAM_SEGMENT_RE.fullmatch(seg) or "${" in seg:
            segments.append(":param")
        else:
            segments.append(seg)
    return "/" + "/".join(segments)


def extract_static_route_suffix(raw_path: str) -> str | None:
    """Extract a normalized static trailing path after a leading `${BASE}` interpolation."""
    s = raw_path.strip()
    m = re.match(r"^https?://[^/]+(.*)$", s, flags=re.IGNORECASE)
    if m:
        s = m.group(1) or "/"
    s = s.split("?", 1)[0].split("#", 1)[0].lstrip("/")
    if not s or "/" not in s:
        return None
    first_seg, rest = s.split("/", 1)
    if "${" not in first_seg or not rest:
        return None
    norm = normalize_route("/" + rest)
    static_segs = [seg for seg in norm.split("/") if seg and seg != ":param"]
    if not static_segs:
        return None
    return norm


def classify_url_origin(raw_path: str) -> str:
    """Classify a raw HTTP URL/path as 'relative', 'local', or 'external'."""
    s = raw_path.strip()
    m = re.match(r"^https?://([^/]+)", s, flags=re.IGNORECASE)
    if not m:
        if s.startswith("//"):
            host = s[2:].split("/", 1)[0].split(":", 1)[0].lower()
            return "local" if host in ("localhost", "127.0.0.1", "[::1]", "0.0.0.0") else "external"
        return "relative"
    host_port = m.group(1).lower()
    if host_port.startswith("[::1]"):
        return "local"
    host = host_port.split(":", 1)[0]
    if host in ("localhost", "127.0.0.1", "0.0.0.0") or host.startswith("${"):
        return "local"
    return "external"


def has_dynamic_leading_path_segment(raw_path: str) -> bool:
    """Return True if the first concrete URL path segment comes from a template expression."""
    s = raw_path.strip()
    m = re.match(r"^https?://[^/]+(.*)$", s, flags=re.IGNORECASE)
    if m:
        s = m.group(1) or "/"
    s = s.split("?", 1)[0].split("#", 1)[0].lstrip("/")
    if not s:
        return False
    first_seg = s.split("/", 1)[0]
    return "${" in first_seg


def join_route_paths(prefix: str, sub: str) -> str:
    """Join a router prefix and route suffix cleanly before normalization."""
    left = prefix.strip().rstrip("/")
    right = sub.strip().lstrip("/")
    if right.lower().startswith(("http://", "https://")):
        return normalize_route(right)
    if not left and not right:
        return "/"
    if not left:
        return normalize_route("/" + right)
    if not right:
        return normalize_route(left)
    return normalize_route(f"{left}/{right}")


def nextjs_route_from_path(rel_path: str) -> str | None:
    """Infer a Next.js App Router or Pages API route from a workspace-relative path."""
    norm = rel_path.replace("\\", "/")
    # App Router: .../app/<segments>/route.(ts|tsx|js|jsx)
    m_app = re.search(r"(?:^|/)app/(.*?)/route\.(?:[jt]sx?|mjs|cjs)$", norm)
    if m_app:
        raw_segs = [
            seg
            for seg in m_app.group(1).split("/")
            if seg and not (seg.startswith("(") and seg.endswith(")"))
        ]
        return normalize_route("/" + "/".join(raw_segs))
    # Root app/route.ts
    if re.search(r"(?:^|/)app/route\.(?:[jt]sx?|mjs|cjs)$", norm):
        return "/"
    # Pages API: .../pages/api/<segments>.(ts|js)
    m_pages = re.search(r"(?:^|/)pages/(api(?:/.*)?)\.(?:[jt]sx?|mjs|cjs)$", norm)
    if m_pages:
        seg = m_pages.group(1)
        if seg.endswith("/index"):
            seg = seg[: -len("/index")]
        return normalize_route("/" + seg)
    return None


class _DomHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.entities: list[tuple[str, int]] = []
        self.events: list[tuple[str, str, int]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line = self.getpos()[0]
        for k, v in attrs:
            if k == "id" and v:
                self.entities.append((f"#{v}", line))
            elif k.startswith("on") and v:
                self.events.append((tag, f"{k}:{v.strip()}", line))


def extract_level_b(source_bytes: bytes, language: str, rel_path: str) -> ExtractionResult:
    """Extract static configuration, SQL, DOM, and CSS facts from Level B files."""
    text = source_bytes.decode("utf-8", "replace")
    res = ExtractionResult(path=rel_path, language=language, parse_status=ParseStatus.PARSED)
    identifiers: list[str] = []
    literals: list[str] = []

    if language in ("json", "jsonc"):
        obj = parse_jsonc_object(text)
        if obj is None:
            res.parse_status = ParseStatus.PARTIAL
            res.has_syntax_errors = True
        else:
            for k in obj:
                identifiers.append(k)
                res.data_facts.append(
                    ExtractedDataFact(
                        owner_qualname="<module>",
                        domain="config",
                        entity_key=f"json:{Path(rel_path).name}:{k}",
                        access_mode="config",
                        byte_start=0,
                        byte_end=len(source_bytes),
                        line_start=1,
                        line_end=max(1, text.count("\n") + 1),
                    )
                )
    elif language == "toml":
        try:
            parsed = tomllib.loads(text)
            for k in parsed:
                identifiers.append(k)
                res.data_facts.append(
                    ExtractedDataFact(
                        owner_qualname="<module>",
                        domain="config",
                        entity_key=f"toml:{Path(rel_path).name}:{k}",
                        access_mode="config",
                        byte_start=0,
                        byte_end=len(source_bytes),
                        line_start=1,
                        line_end=max(1, text.count("\n") + 1),
                    )
                )
        except tomllib.TOMLDecodeError:
            res.parse_status = ParseStatus.PARTIAL
            res.has_syntax_errors = True
    elif language == "sql":
        import bisect

        nl_offsets = [m_nl.start() for m_nl in re.finditer("\n", text)]
        for m in _SQL_TABLE_RE.finditer(text):
            tbl = m.group(1).strip('`"[]').lower()
            line = bisect.bisect_left(nl_offsets, m.start()) + 1
            bs = len(text[: m.start(1)].encode("utf-8"))
            be = bs + len(m.group(1).encode("utf-8"))
            identifiers.append(tbl)
            res.data_facts.append(
                ExtractedDataFact(
                    owner_qualname="<module>",
                    domain="sql",
                    entity_key=f"table:{tbl}",
                    access_mode="schema" if "create" in m.group(0).lower() else "read",
                    byte_start=bs,
                    byte_end=be,
                    line_start=line,
                    line_end=line,
                )
            )
    elif language == "html":
        hp = _DomHtmlParser()
        try:
            hp.feed(text)
            for ent, line in hp.entities:
                identifiers.append(ent)
                res.data_facts.append(
                    ExtractedDataFact(
                        owner_qualname="<module>",
                        domain="dom",
                        entity_key=f"dom:{ent}",
                        access_mode="schema",
                        byte_start=0,
                        byte_end=0,
                        line_start=line,
                        line_end=line,
                    )
                )
            for _tag, evt, _line in hp.events:
                literals.append(evt)
        except Exception:
            res.parse_status = ParseStatus.PARTIAL
            res.has_syntax_errors = True
    elif language == "css":
        import bisect

        nl_offsets = [m_nl.start() for m_nl in re.finditer("\n", text)]
        for m in _CSS_SEL_RE.finditer(text):
            sel = m.group(1)
            line = bisect.bisect_left(nl_offsets, m.start()) + 1
            bs = len(text[: m.start(1)].encode("utf-8"))
            be = bs + len(m.group(1).encode("utf-8"))
            identifiers.append(sel)
            res.data_facts.append(
                ExtractedDataFact(
                    owner_qualname="<module>",
                    domain="dom",
                    entity_key=f"css:{sel}",
                    access_mode="schema",
                    byte_start=bs,
                    byte_end=be,
                    line_start=line,
                    line_end=line,
                )
            )
    elif language == "yaml":
        import bisect

        nl_offsets = [m_nl.start() for m_nl in re.finditer("\n", text)]
        for m in _YAML_KEY_RE.finditer(text):
            k = m.group(1)
            line = bisect.bisect_left(nl_offsets, m.start()) + 1
            bs = len(text[: m.start(1)].encode("utf-8"))
            be = bs + len(m.group(1).encode("utf-8"))
            identifiers.append(k)
            res.data_facts.append(
                ExtractedDataFact(
                    owner_qualname="<module>",
                    domain="config",
                    entity_key=f"yaml:{k}",
                    access_mode="config",
                    byte_start=bs,
                    byte_end=be,
                    line_start=line,
                    line_end=line,
                )
            )
    else:
        import bisect

        nl_offsets = [m_nl.start() for m_nl in re.finditer("\n", text)]
        # .env.example, .prisma, ini/cfg/conf — extract ONLY key/model names, never secret values
        for m in _PRISMA_MODEL_RE.finditer(text):
            model = m.group(1)
            line = bisect.bisect_left(nl_offsets, m.start()) + 1
            bs = len(text[: m.start(1)].encode("utf-8"))
            be = bs + len(m.group(1).encode("utf-8"))
            identifiers.append(model)
            res.data_facts.append(
                ExtractedDataFact(
                    owner_qualname="<module>",
                    domain="prisma",
                    entity_key=f"model:{model.lower()}",
                    access_mode="schema",
                    byte_start=bs,
                    byte_end=be,
                    line_start=line,
                    line_end=line,
                )
            )
        for m in _ENV_KEY_RE.finditer(text):
            k = m.group(1)
            line = bisect.bisect_left(nl_offsets, m.start()) + 1
            bs = len(text[: m.start(1)].encode("utf-8"))
            be = bs + len(m.group(1).encode("utf-8"))
            identifiers.append(k)
            res.data_facts.append(
                ExtractedDataFact(
                    owner_qualname="<module>",
                    domain="config",
                    entity_key=f"env:{k}",
                    access_mode="config",
                    byte_start=bs,
                    byte_end=be,
                    line_start=line,
                    line_end=line,
                )
            )

    res.identifiers_text = " ".join(dict.fromkeys(identifiers))
    res.literals_text = " ".join(dict.fromkeys(literals))
    return res


def extract_http_fact_from_call(
    *,
    owner_qualname: str,
    callee_expr: str,
    args_texts: list[str],
    byte_start: int,
    byte_end: int,
    line_start: int,
    line_end: int,
    string_constants: dict[str, str],
    receiver_kind: str = "",
    router_scope: str = "",
) -> ExtractedHttpFact | None:
    """Detect Express, fetch, Axios, and candidate HTTP client calls/routes."""
    lower = callee_expr.lower()
    http_methods = {"get", "post", "put", "patch", "delete", "head", "options", "all"}

    def _resolve_arg_str(arg: str) -> str | None:
        s = arg.strip()
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            return s[1:-1]
        if s.startswith("`") and s.endswith("`"):
            inner = s[1:-1]
            # Substitute simple known constants ${BASE_URL}
            for k, v in string_constants.items():
                inner = inner.replace(f"${{{k}}}", v)
            return inner
        if s in string_constants:
            return string_constants[s]
        # Simple concatenation: BASE_URL + "/orders"
        if "+" in s:
            parts = [p.strip() for p in s.split("+")]
            resolved: list[str] = []
            for p in parts:
                sub = _resolve_arg_str(p)
                if sub is None:
                    return None
                resolved.append(sub)
            return "".join(resolved)
        return None

    # 1. fetch(url, { method: 'POST' })
    if lower in ("fetch", "window.fetch", "globalthis.fetch") and args_texts:
        url = _resolve_arg_str(args_texts[0])
        if url is None:
            return None
        method = "GET"
        if len(args_texts) >= 2:
            m = re.search(r"method\s*:\s*['\"]([A-Za-z]+)['\"]", args_texts[1])
            if m:
                method = m.group(1).upper()
        return ExtractedHttpFact(
            owner_qualname=owner_qualname,
            fact_kind="client_request",
            method=method,
            raw_path=url,
            handler_expr=None,
            framework="fetch",
            byte_start=byte_start,
            byte_end=byte_end,
            line_start=line_start,
            line_end=line_end,
            receiver_expr=callee_expr,
            receiver_kind="fetch",
            has_dynamic_leading_segment=has_dynamic_leading_path_segment(url),
        )

    # 2. axios({ method, url }) or axios.get/post/put/patch/delete(url, ...)
    if lower == "axios" and args_texts:
        arg0 = args_texts[0].strip()
        m_url = re.search(r"\burl\s*:\s*(['\"`][^'\"`]+['\"`])", arg0)
        if m_url:
            url = _resolve_arg_str(m_url.group(1))
            if url is not None:
                m_meth = re.search(r"\bmethod\s*:\s*['\"]([A-Za-z]+)['\"]", arg0)
                method = m_meth.group(1).upper() if m_meth else "GET"
                return ExtractedHttpFact(
                    owner_qualname=owner_qualname,
                    fact_kind="client_request",
                    method=method,
                    raw_path=url,
                    handler_expr=None,
                    framework="axios",
                    byte_start=byte_start,
                    byte_end=byte_end,
                    line_start=line_start,
                    line_end=line_end,
                    receiver_expr="axios",
                    receiver_kind="axios_client",
                    has_dynamic_leading_segment=has_dynamic_leading_path_segment(url),
                )
    if lower.startswith("axios.") and "." in callee_expr:
        meth = callee_expr.split(".")[-1].lower()
        if meth in http_methods and args_texts:
            url = _resolve_arg_str(args_texts[0])
            if url is not None:
                return ExtractedHttpFact(
                    owner_qualname=owner_qualname,
                    fact_kind="client_request",
                    method=meth.upper(),
                    raw_path=url,
                    handler_expr=None,
                    framework="axios",
                    byte_start=byte_start,
                    byte_end=byte_end,
                    line_start=line_start,
                    line_end=line_end,
                    receiver_expr="axios",
                    receiver_kind="axios_client",
                    has_dynamic_leading_segment=has_dynamic_leading_path_segment(url),
                )

    # 3. Member call: known axios instance, Express app/router, or cross-file candidate client
    if "." in callee_expr:
        recv, prop = callee_expr.rsplit(".", 1)
        prop_l = prop.lower()

        # Known local axios.create(...) instance (e.g. api.get('/orders', opts))
        if receiver_kind == "axios_client" and prop_l in http_methods and args_texts:
            url = _resolve_arg_str(args_texts[0])
            if url is not None:
                return ExtractedHttpFact(
                    owner_qualname=owner_qualname,
                    fact_kind="client_request",
                    method=prop_l.upper(),
                    raw_path=url,
                    handler_expr=None,
                    framework="axios",
                    byte_start=byte_start,
                    byte_end=byte_end,
                    line_start=line_start,
                    line_end=line_end,
                    receiver_expr=recv,
                    receiver_kind="axios_client",
                    has_dynamic_leading_segment=has_dynamic_leading_path_segment(url),
                )
            return None

        # Never treat axios/httpClient interceptors as Express router mounts
        if ".interceptors." in lower or lower.endswith(".interceptors"):
            return None

        if prop_l == "use" and len(args_texts) >= 2:
            prefix = _resolve_arg_str(args_texts[0])
            if prefix is not None and prefix.startswith("/"):
                if receiver_kind in ("axios_client",):
                    return None
                tail_args = [a.strip() for a in args_texts[1:] if a.strip()]
                ident_args = [
                    a for a in tail_args if re.fullmatch(r"[A-Za-z_$][\w$]*", a)
                ]
                mount_t = ident_args[-1] if ident_args else tail_args[-1]
                return ExtractedHttpFact(
                    owner_qualname=owner_qualname,
                    fact_kind="router_mount",
                    method="USE",
                    raw_path=prefix,
                    handler_expr=mount_t,
                    framework="express",
                    byte_start=byte_start,
                    byte_end=byte_end,
                    line_start=line_start,
                    line_end=line_end,
                    router_var=recv,
                    mount_target=mount_t,
                    handler_exprs=tuple(tail_args[:-1]),
                    receiver_expr=recv,
                    receiver_kind=receiver_kind,
                    router_scope=router_scope,
                )
            return None

        if prop_l in http_methods and args_texts and recv != "axios":
            route_path = _resolve_arg_str(args_texts[0])
            if route_path is None:
                return None
            # Explicit full URL scheme -> NEVER an Express server route; emit client candidate
            if route_path.lower().startswith(("http://", "https://", "ws://", "wss://", "//")):
                return ExtractedHttpFact(
                    owner_qualname=owner_qualname,
                    fact_kind="client_request",
                    method=prop_l.upper(),
                    raw_path=route_path,
                    handler_expr=None,
                    framework="http_client",
                    byte_start=byte_start,
                    byte_end=byte_end,
                    line_start=line_start,
                    line_end=line_end,
                    receiver_expr=recv,
                    receiver_kind=receiver_kind or "maybe_http_client",
                    has_dynamic_leading_segment=has_dynamic_leading_path_segment(route_path),
                )
            if not route_path.startswith(("/", "*")):
                return None
            if len(args_texts) == 1:
                # Single-arg obj.get('/path') can be an imported axios client, never Express route
                if receiver_kind not in ("express_app", "express_router"):
                    return ExtractedHttpFact(
                        owner_qualname=owner_qualname,
                        fact_kind="client_request",
                        method=prop_l.upper(),
                        raw_path=route_path,
                        handler_expr=None,
                        framework="http_client",
                        byte_start=byte_start,
                        byte_end=byte_end,
                        line_start=line_start,
                        line_end=line_end,
                        receiver_expr=recv,
                        receiver_kind=receiver_kind or "maybe_http_client",
                        has_dynamic_leading_segment=has_dynamic_leading_path_segment(route_path),
                    )
                return None
            # Reject obvious non-handler second arguments (object literal, primitive, null)
            arg1_s = args_texts[1].strip()
            if (
                arg1_s.startswith(("{", "'", '"', "`"))
                or arg1_s in ("null", "undefined", "true", "false")
                or re.fullmatch(r"-?\d+(?:\.\d+)?", arg1_s)
            ):
                if receiver_kind not in ("express_app", "express_router"):
                    return ExtractedHttpFact(
                        owner_qualname=owner_qualname,
                        fact_kind="client_request",
                        method=prop_l.upper(),
                        raw_path=route_path,
                        handler_expr=None,
                        framework="http_client",
                        byte_start=byte_start,
                        byte_end=byte_end,
                        line_start=line_start,
                        line_end=line_end,
                        receiver_expr=recv,
                        receiver_kind=receiver_kind or "maybe_http_client",
                        has_dynamic_leading_segment=has_dynamic_leading_path_segment(route_path),
                    )
                return None
            # Candidate Express server route (receiver provenance validated in routes.py)
            return ExtractedHttpFact(
                owner_qualname=owner_qualname,
                fact_kind="server_route",
                method=prop_l.upper(),
                raw_path=route_path,
                handler_expr=args_texts[-1].strip(),
                framework="express",
                byte_start=byte_start,
                byte_end=byte_end,
                line_start=line_start,
                line_end=line_end,
                router_var=recv,
                receiver_expr=recv,
                receiver_kind=receiver_kind,
                router_scope=router_scope,
            )

    return None
