"""Typed configuration for the OntoGraph universal MCP server (Phase 4E)."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ontograph.errors import OntoGraphError, WorkspaceSecurityError

TransportKind = Literal["stdio", "streamable-http"]
OutputMode = Literal["auto", "structured", "text"]
WireFormat = Literal["json", "markdown"]
ToolProfile = Literal["full", "compact"]
V3GNNMode = Literal["adaptive", "fixed", "off"]

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_HTTP_HOST = "127.0.0.1"
DEFAULT_HTTP_PORT = 8765
DEFAULT_HTTP_PATH = "/mcp"
DEFAULT_MAX_REQUEST_BODY_BYTES = 8 * 1024 * 1024  # 8 MiB HTTP body (fits 50K logs + JSON)
HARD_MAX_REQUEST_BODY_BYTES = 20 * 1024 * 1024  # 20 MiB (16 MiB inline log + 4 MiB JSON framing)
DEFAULT_STDIO_INLINE_LOG_MAX_BYTES = 16 * 1024 * 1024  # Matches Phase 4B inline limit
DEFAULT_HTTP_INLINE_LOG_MAX_BYTES = 4 * 1024 * 1024  # Leaves JSON escaping headroom inside 8 MiB
REQUEST_FRAMING_RESERVE_BYTES = 1 * 1024 * 1024  # Reserve 1 MiB for JSON wrapper/framing
DEFAULT_MAX_CONCURRENT_REQUESTS = 8
HARD_MAX_CONCURRENT_REQUESTS = 64
DEFAULT_RATE_LIMIT_PER_MIN = 120
HARD_MAX_RATE_LIMIT_PER_MIN = 1200
DEFAULT_REQUEST_TIMEOUT_S = 30.0
HARD_MAX_REQUEST_TIMEOUT_S = 120.0
DEFAULT_INITIAL_COLD_WAIT_S = 18.0
DEFAULT_EXPANSION_TTL_S = 900.0
DEFAULT_MAX_EXPANSION_HANDLES = 128

# Explicit secret/credential filename patterns rejected even if present inside a workspace.
BLOCKED_SECRET_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        ".env.development",
        ".env.staging",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "credentials",
        "credentials.json",
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
        "service-account.json",
    }
)
BLOCKED_SECRET_SUFFIXES: tuple[str, ...] = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
)


def is_loopback_host(host: str) -> bool:
    """Return True strictly for loopback hostnames and IP addresses."""
    h = host.strip().lower().strip("[]")
    if h in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def validate_workspace_path(workspace: str | Path) -> Path:
    """Validate and canonicalize an explicitly configured local workspace directory."""
    raw = str(workspace)
    if not raw or "\x00" in raw or "://" in raw:
        raise WorkspaceSecurityError("Invalid or remote workspace root is forbidden")
    p = Path(raw)
    if not p.exists():
        raise WorkspaceSecurityError(f"Configured workspace does not exist: {raw}")
    canon = Path(os.path.realpath(p))
    if not canon.is_dir():
        raise WorkspaceSecurityError(f"Configured workspace is not a directory: {canon}")
    return canon


@dataclass(frozen=True)
class MCPServerConfig:
    """Immutable validated configuration for STDIO and Streamable HTTP MCP transports."""

    workspace: Path
    cache_dir: Path | None = None
    dynamic_workspace: bool = False
    allowed_roots: tuple[Path, ...] = ()
    transport: TransportKind = "stdio"
    host: str = DEFAULT_HTTP_HOST
    port: int = DEFAULT_HTTP_PORT
    streamable_http_path: str = DEFAULT_HTTP_PATH
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    output_mode: OutputMode = "auto"
    wire_format: WireFormat = "json"
    tool_profile: ToolProfile = "full"
    default_budget: str | int = "balanced"
    default_bug_mode: str = "auto"
    model_root: Path | None = None
    lightgbm_dir: Path | None = None
    gnn_dir: Path | None = None
    cpu_threads: int = 2
    max_request_body_bytes: int = DEFAULT_MAX_REQUEST_BODY_BYTES
    inline_log_max_bytes: int | None = None
    max_concurrent_requests: int = DEFAULT_MAX_CONCURRENT_REQUESTS
    rate_limit_per_minute: int = DEFAULT_RATE_LIMIT_PER_MIN
    request_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S
    initial_cold_wait_s: float = DEFAULT_INITIAL_COLD_WAIT_S
    expansion_ttl_s: float = DEFAULT_EXPANSION_TTL_S
    max_expansion_handles: int = DEFAULT_MAX_EXPANSION_HANDLES
    log_file: Path | None = None
    # Remote / HTTP auth policy
    bearer_token_env: str | None = None
    issuer_url: str | None = None
    resource_server_url: str | None = None
    required_scopes: tuple[str, ...] = ()
    jwks_url: str | None = None
    jwt_algorithms: tuple[str, ...] = ("RS256", "ES256")
    jwt_public_key_pem_env: str | None = None
    workspace_claim: str = "workspaces"
    allow_non_loopback: bool = False
    tls_terminated: bool = False
    require_auth: bool = False
    auto_index: bool = False
    live_sync: bool = False
    max_concurrent_index_jobs: int = 1
    index_debounce_ms: float = 200.0
    index_max_queue_size: int = 2048
    max_cache_bytes: int | None = None
    adaptive_routing: bool = True
    v3_engine: bool = False
    v3_gnn_mode: V3GNNMode = "adaptive"

    def __post_init__(self) -> None:
        if self.dynamic_workspace and self.transport != "stdio":
            raise WorkspaceSecurityError(
                "Dynamic workspace resolution (--workspace auto) is supported on STDIO only; "
                "Streamable HTTP requires an explicit workspace or authorized OAuth scope."
            )
        canon_allowed: list[Path] = []
        for raw_r in self.allowed_roots:
            sr = str(raw_r).strip()
            if not sr or "\x00" in sr or "://" in sr:
                raise WorkspaceSecurityError(f"Invalid allowed_root: {raw_r!r}")
            pr = Path(sr).expanduser()
            if not pr.exists():
                raise WorkspaceSecurityError(f"Authorized root does not exist: {sr}")
            cr = Path(os.path.realpath(pr))
            if not cr.is_dir():
                raise WorkspaceSecurityError(f"Authorized root is not a directory: {cr}")
            anchor = Path(cr.anchor) if cr.anchor else Path("/")
            if cr == anchor:
                raise WorkspaceSecurityError("Refusing filesystem root as allowed_root.")
            if cr not in canon_allowed:
                canon_allowed.append(cr)
        object.__setattr__(self, "allowed_roots", tuple(canon_allowed))

        if self.dynamic_workspace:
            raw_ws = str(self.workspace)
            if raw_ws and raw_ws.lower() != "auto":
                canon = validate_workspace_path(self.workspace)
            else:
                canon = Path(os.path.realpath(Path.cwd()))
            object.__setattr__(self, "workspace", canon)
        else:
            canon = validate_workspace_path(self.workspace)
            object.__setattr__(self, "workspace", canon)

        if self.cache_dir is not None:
            raw_c = str(self.cache_dir)
            if "\x00" in raw_c or "://" in raw_c:
                raise WorkspaceSecurityError("Invalid cache_dir")
            object.__setattr__(self, "cache_dir", Path(os.path.realpath(raw_c)))

        if not isinstance(self.adaptive_routing, bool):
            raise OntoGraphError("adaptive_routing must be a boolean")
        if self.transport not in ("stdio", "streamable-http"):
            raise OntoGraphError(f"Unsupported MCP transport: {self.transport!r}")
        if self.output_mode not in ("auto", "structured", "text"):
            raise OntoGraphError(f"Unsupported output_mode: {self.output_mode!r}")
        if self.wire_format not in ("json", "markdown"):
            raise OntoGraphError(f"Unsupported wire_format: {self.wire_format!r}")
        if self.tool_profile not in ("full", "compact"):
            raise OntoGraphError(f"Unsupported tool_profile: {self.tool_profile!r}")
        if self.default_bug_mode not in ("auto", "fast", "graph", "light"):
            raise OntoGraphError(f"Unsupported default_bug_mode: {self.default_bug_mode!r}")
        if not (1 <= int(self.port) <= 65535):
            raise OntoGraphError(f"Port must be in [1, 65535], got {self.port}")
        if not self.streamable_http_path.startswith("/") or "\x00" in self.streamable_http_path:
            raise OntoGraphError(
                f"Invalid streamable_http_path: {self.streamable_http_path!r}"
            )
        if not (1024 <= int(self.max_request_body_bytes) <= HARD_MAX_REQUEST_BODY_BYTES):
            raise OntoGraphError("max_request_body_bytes outside safe bounds [1024, 20 MiB]")
        if self.inline_log_max_bytes is not None and not (
            1024 <= int(self.inline_log_max_bytes) <= DEFAULT_STDIO_INLINE_LOG_MAX_BYTES
        ):
            raise OntoGraphError("inline_log_max_bytes outside safe bounds [1024, 16 MiB]")
        if not (1 <= int(self.max_concurrent_requests) <= HARD_MAX_CONCURRENT_REQUESTS):
            raise OntoGraphError("max_concurrent_requests outside safe bounds [1, 64]")
        if not (1 <= int(self.rate_limit_per_minute) <= HARD_MAX_RATE_LIMIT_PER_MIN):
            raise OntoGraphError("rate_limit_per_minute outside safe bounds [1, 1200]")
        if not (0.5 <= float(self.request_timeout_s) <= HARD_MAX_REQUEST_TIMEOUT_S):
            raise OntoGraphError("request_timeout_s outside safe bounds [0.5, 120.0]")
        if not (0.0 <= float(self.initial_cold_wait_s) <= HARD_MAX_REQUEST_TIMEOUT_S):
            raise OntoGraphError("initial_cold_wait_s outside safe bounds [0.0, 120.0]")
        if not (1 <= int(self.cpu_threads) <= 16):
            raise OntoGraphError("cpu_threads outside safe bounds [1, 16]")

        # Enforce strict non-loopback remote security policy.
        if self.transport == "streamable-http" and not is_loopback_host(self.host):
            if not self.allow_non_loopback:
                raise WorkspaceSecurityError(
                    "Refusing non-loopback Streamable HTTP bind without --allow-non-loopback. "
                    "Default loopback binding is 127.0.0.1."
                )
            if not self.tls_terminated:
                raise WorkspaceSecurityError(
                    "Refusing non-loopback Streamable HTTP bind without explicit --tls-terminated "
                    "(deploy behind verified HTTPS termination)."
                )
            if not (self.issuer_url and self.resource_server_url and (
                self.jwks_url or self.jwt_public_key_pem_env
            )):
                raise WorkspaceSecurityError(
                    "Refusing non-loopback Streamable HTTP bind without standards-compliant "
                    "OAuth/JWT configuration (--issuer-url, --resource-server-url, and "
                    "--jwks-url or --jwt-public-key-env). Anonymous or static-token remote "
                    "exposure is forbidden."
                )

        if self.transport == "streamable-http" and self.require_auth and not self.has_auth:
            raise WorkspaceSecurityError(
                "Authentication was required (--require-auth), but no verifier/token env "
                "was configured."
            )

    @property
    def has_oauth(self) -> bool:
        return bool(
            self.issuer_url
            and self.resource_server_url
            and (self.jwks_url or self.jwt_public_key_pem_env)
        )

    @property
    def has_auth(self) -> bool:
        return self.has_oauth or bool(self.bearer_token_env)

    @property
    def effective_inline_log_max_bytes(self) -> int:
        """Coherent transport-aware UTF-8 inline log cap aligned with Phase 4B (<=16 MiB)."""
        if self.inline_log_max_bytes is not None:
            if self.transport == "streamable-http":
                headroom = max(1024, self.max_request_body_bytes - REQUEST_FRAMING_RESERVE_BYTES)
                return min(int(self.inline_log_max_bytes), headroom)
            return int(self.inline_log_max_bytes)
        if self.transport == "stdio":
            return DEFAULT_STDIO_INLINE_LOG_MAX_BYTES
        headroom = max(1024, self.max_request_body_bytes - REQUEST_FRAMING_RESERVE_BYTES)
        return min(DEFAULT_HTTP_INLINE_LOG_MAX_BYTES, headroom)

    def effective_allowed_hosts(self) -> list[str]:
        if self.allowed_hosts:
            return list(self.allowed_hosts)
        h = self.host.strip().strip("[]")
        if is_loopback_host(h):
            return [
                f"127.0.0.1:{self.port}",
                "127.0.0.1",
                f"localhost:{self.port}",
                "localhost",
                f"[::1]:{self.port}",
                "[::1]",
            ]
        return [f"{h}:{self.port}", h]

    def effective_allowed_origins(self) -> list[str]:
        if self.allowed_origins:
            return list(self.allowed_origins)
        if is_loopback_host(self.host):
            return [
                f"http://127.0.0.1:{self.port}",
                f"http://localhost:{self.port}",
                f"http://[::1]:{self.port}",
                "http://127.0.0.1",
                "http://localhost",
                "http://[::1]",
            ]
        return []


__all__ = [
    "BLOCKED_SECRET_FILENAMES",
    "BLOCKED_SECRET_SUFFIXES",
    "DEFAULT_EXPANSION_TTL_S",
    "DEFAULT_HTTP_HOST",
    "DEFAULT_HTTP_INLINE_LOG_MAX_BYTES",
    "DEFAULT_HTTP_PATH",
    "DEFAULT_HTTP_PORT",
    "DEFAULT_MAX_CONCURRENT_REQUESTS",
    "DEFAULT_MAX_EXPANSION_HANDLES",
    "DEFAULT_MAX_REQUEST_BODY_BYTES",
    "DEFAULT_RATE_LIMIT_PER_MIN",
    "DEFAULT_REQUEST_TIMEOUT_S",
    "DEFAULT_STDIO_INLINE_LOG_MAX_BYTES",
    "HARD_MAX_CONCURRENT_REQUESTS",
    "HARD_MAX_RATE_LIMIT_PER_MIN",
    "HARD_MAX_REQUEST_BODY_BYTES",
    "HARD_MAX_REQUEST_TIMEOUT_S",
    "LOOPBACK_HOSTS",
    "REQUEST_FRAMING_RESERVE_BYTES",
    "MCPServerConfig",
    "OutputMode",
    "ToolProfile",
    "TransportKind",
    "WireFormat",
    "is_loopback_host",
    "validate_workspace_path",
]
