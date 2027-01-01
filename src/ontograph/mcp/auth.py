"""Workspace authorization, secret-path filtering, and MCP HTTP token verification."""

from __future__ import annotations

import fnmatch
import hmac
import os
import posixpath
from pathlib import Path, PurePosixPath
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier

from ontograph.config import (
    DEFAULT_EXCLUDED_DIRS,
    DEFAULT_SENSITIVE_ALLOWLIST,
    DEFAULT_SENSITIVE_GLOBS,
)
from ontograph.errors import WorkspaceSecurityError
from ontograph.mcp.config import (
    BLOCKED_SECRET_FILENAMES,
    BLOCKED_SECRET_SUFFIXES,
    MCPServerConfig,
)
from ontograph.workspace import WorkspaceJail, normalize_relative_path

_EXTRA_SECRET_GLOBS: tuple[str, ...] = (
    "*secret*.json",
    "*secret*.yaml",
    "*secret*.yml",
    "id_dsa*",
    "id_ecdsa*",
)


def is_secret_relative_path(rel_path: str) -> bool:
    """Return True if a workspace-relative path targets excluded secrets or credential files."""
    parts = PurePosixPath(rel_path.replace("\\", "/")).parts
    for seg in parts[:-1]:
        if seg.lower() in (".git", ".ssh", ".gnupg", ".aws") and seg.lower() in (
            DEFAULT_EXCLUDED_DIRS | {".ssh", ".gnupg", ".aws"}
        ):
            return True
    name = parts[-1].lower() if parts else ""
    if name == ".git":
        return True
    if name in DEFAULT_SENSITIVE_ALLOWLIST:
        return False
    if name in BLOCKED_SECRET_FILENAMES:
        return True
    if any(name.endswith(sfx) for sfx in BLOCKED_SECRET_SUFFIXES):
        return True
    return any(
        fnmatch.fnmatch(name, pat) for pat in (*DEFAULT_SENSITIVE_GLOBS, *_EXTRA_SECRET_GLOBS)
    )


class WorkspaceAuthorizer:
    """Strict authorization guard confined to the explicitly configured workspace root.

    Client-supplied workspace paths or MCP roots declarations are NEVER accepted as authority.
    """

    def __init__(self, workspace_root: Path) -> None:
        self.jail = WorkspaceJail(workspace_root)
        self.root: Path = self.jail.root

    def validate_relative_path(self, raw_path: str, *, allow_missing: bool = False) -> str:
        """Validate a caller-supplied repository-relative path and reject secret files."""
        if not raw_path or "\x00" in raw_path or "://" in raw_path:
            raise WorkspaceSecurityError("Invalid, empty, or remote path rejected")
        candidate = raw_path.strip()
        if candidate.startswith("/") or (len(candidate) >= 2 and candidate[1] == ":"):
            raise WorkspaceSecurityError(
                "Absolute paths are not accepted; supply a workspace-relative path"
            )
        norm = normalize_relative_path(candidate.replace("\\", "/"))
        if is_secret_relative_path(norm):
            raise WorkspaceSecurityError(f"Access to excluded secret/config path denied: {norm}")
        if norm.startswith("../") or norm == "..":
            raise WorkspaceSecurityError(f"Path traversal rejected: {raw_path!r}")
        joined = self.root.joinpath(*norm.split("/"))
        # Check every existing segment for symlink escape out of workspace jail.
        cur = self.root
        for seg in norm.split("/"):
            cur = cur / seg
            if os.path.islink(cur) and not self.jail.contains_real_path(cur):
                raise WorkspaceSecurityError(f"Symlink escape rejected: {norm}")
        if (joined.exists() or os.path.islink(joined)) and not self.jail.contains_real_path(joined):
            raise WorkspaceSecurityError(f"Path escapes authorized workspace: {norm}")
        if not allow_missing and not joined.exists():
            # Keep relative path validation clean for symbol/graph lookups even if deleted on disk.
            return posixpath.normpath(norm)
        return norm

    def validate_relative_path_hint(self, raw_path: str) -> tuple[str, bool]:
        """Validate a relative file or directory-prefix hint (`dir/`, `./dir`, `dir/file.go`).

        Enforces the exact same jail, symlink, traversal, absolute-path, and secret-path
        restrictions as `validate_relative_path`, while accepting harmless leading `./` and
        trailing `/` directory suffixes.
        """
        if raw_path is None or "\x00" in raw_path or "://" in raw_path:
            raise WorkspaceSecurityError("Invalid, empty, or remote path rejected")
        candidate = raw_path.strip()
        if not candidate:
            raise WorkspaceSecurityError("Invalid, empty, or remote path rejected")
        if candidate.startswith("/") or (len(candidate) >= 2 and candidate[1] == ":"):
            raise WorkspaceSecurityError(
                "Absolute paths are not accepted; supply a workspace-relative path"
            )
        if candidate in (".", "./", ".\\"):
            return "", True
        slash_norm = candidate.replace("\\", "/")
        has_trailing_slash = slash_norm.endswith("/")
        trimmed = slash_norm
        while trimmed.startswith("./"):
            trimmed = trimmed[2:]
        trimmed = trimmed.rstrip("/")
        if trimmed in ("", "."):
            return "", True
        norm = self.validate_relative_path(trimmed, allow_missing=True)
        joined = self.root.joinpath(*norm.split("/"))
        is_dir = has_trailing_slash or (joined.exists() and joined.is_dir())
        return norm, is_dir

    def authorize_log_path(self, raw_log_path: str) -> str:
        """Validate a caller-supplied local log path strictly within the workspace."""
        norm = self.validate_relative_path(raw_log_path, allow_missing=True)
        resolved = self.jail.resolve_inside(norm)
        if not resolved.exists():
            raise WorkspaceSecurityError(f"Authorized log file not found: {norm}")
        if not resolved.is_file():
            raise WorkspaceSecurityError(f"Authorized log path is not a regular file: {norm}")
        return norm


class StaticEnvTokenVerifier(TokenVerifier):
    """Loopback-only bearer verifier backed by an environment variable.

    Uses constant-time `hmac.compare_digest`. Never accepted for non-loopback binds.
    """

    def __init__(self, *, env_var: str, workspace_id: str | None = None) -> None:
        self._env_var = env_var
        self._workspace_id = workspace_id
        if not os.environ.get(env_var):
            raise WorkspaceSecurityError(
                f"Configured auth token environment variable {env_var!r} is unset or empty"
            )

    async def verify_token(self, token: str) -> AccessToken | None:
        expected = os.environ.get(self._env_var, "")
        if not expected or not token:
            return None
        if not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
            return None
        claims: dict[str, Any] = {}
        if self._workspace_id:
            claims["workspaces"] = [self._workspace_id]
        return AccessToken(
            token=token,
            client_id="local-env-bearer",
            scopes=["ontograph:read"],
            subject="local-dev",
            claims=claims,
        )


class WorkspaceJWTVerifier(TokenVerifier):
    """Standards-compliant JWT bearer verifier powered by `PyJWT` (zero custom crypto).

    Requires verified `iss`, `aud` (resource indicator), `exp`, and rejects `alg=none`.
    """

    def __init__(
        self,
        *,
        issuer_url: str,
        audience: str,
        algorithms: tuple[str, ...] = ("RS256", "ES256"),
        public_key_pem: str | None = None,
        jwks_url: str | None = None,
        workspace_claim: str = "workspaces",
    ) -> None:
        import jwt  # Provided by mcp==2.4.0 (pyjwt[crypto])

        safe_algs = tuple(a for a in algorithms if a.upper() != "NONE")
        if not safe_algs:
            raise WorkspaceSecurityError("At least one secure JWT algorithm is required")
        if not public_key_pem and not jwks_url:
            raise WorkspaceSecurityError("JWT verifier requires public_key_pem or jwks_url")
        self._jwt = jwt
        self._issuer = issuer_url
        self._audience = audience
        self._algorithms = list(safe_algs)
        self._public_key_pem = public_key_pem
        self._jwks_client = jwt.PyJWKClient(jwks_url) if jwks_url else None
        self._workspace_claim = workspace_claim

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token:
            return None
        try:
            key: Any = (
                self._jwks_client.get_signing_key_from_jwt(token).key
                if self._jwks_client is not None
                else self._public_key_pem
            )
            decoded = self._jwt.decode(
                token,
                key=key,
                algorithms=self._algorithms,
                issuer=self._issuer,
                audience=self._audience,
                options={"require": ["exp", "iss", "aud"]},
            )
        except Exception:
            return None

        raw_scope = decoded.get("scope", "")
        if isinstance(raw_scope, str):
            scopes = [s for s in raw_scope.split() if s]
        elif isinstance(decoded.get("scp"), list):
            scopes = [str(s) for s in decoded["scp"]]
        else:
            scopes = []

        aud = decoded.get("aud")
        resource: str | None
        if isinstance(aud, list):
            resource = self._audience if self._audience in aud else str(aud[0])
        else:
            resource = str(aud) if aud is not None else None

        exp = decoded.get("exp")
        claims: dict[str, Any] = {}
        if self._workspace_claim in decoded:
            claims[self._workspace_claim] = decoded[self._workspace_claim]
        return AccessToken(
            token=token,
            client_id=str(decoded.get("azp") or decoded.get("client_id") or "oauth-client"),
            scopes=scopes,
            expires_at=int(exp) if isinstance(exp, (int, float)) else None,
            resource=resource,
            subject=str(decoded["sub"]) if decoded.get("sub") is not None else None,
            claims=claims,
        )


def build_token_verifier(
    config: MCPServerConfig,
    *,
    workspace_id: str | None = None,
) -> TokenVerifier | None:
    """Instantiate configured token verifier (OAuth/JWT preferred; env bearer loopback-only)."""
    if config.has_oauth:
        pem: str | None = None
        if config.jwt_public_key_pem_env:
            pem = os.environ.get(config.jwt_public_key_pem_env)
            if not pem:
                raise WorkspaceSecurityError(
                    f"JWT public key env var {config.jwt_public_key_pem_env!r} is unset or empty"
                )
        return WorkspaceJWTVerifier(
            issuer_url=str(config.issuer_url),
            audience=str(config.resource_server_url),
            algorithms=config.jwt_algorithms,
            public_key_pem=pem,
            jwks_url=config.jwks_url,
            workspace_claim=config.workspace_claim,
        )
    if config.bearer_token_env:
        return StaticEnvTokenVerifier(env_var=config.bearer_token_env, workspace_id=workspace_id)
    return None


def resolve_principal_and_authorize_workspace(
    *,
    workspace_id: str,
    workspace_root: Path,
    workspace_claim: str = "workspaces",
) -> str | None:
    """Extract authenticated principal and enforce workspace-claim restriction if present."""
    tok = get_access_token()
    if tok is None:
        return None
    claims = tok.claims or {}
    if workspace_claim in claims:
        raw_allowed = claims[workspace_claim]
        allowed_set = (
            {str(x) for x in raw_allowed}
            if isinstance(raw_allowed, (list, tuple, set))
            else {str(raw_allowed)}
        )
        if workspace_id not in allowed_set and str(workspace_root) not in allowed_set:
            raise WorkspaceSecurityError(
                "Authenticated principal is not authorized for this workspace"
            )
    subj = tok.subject or "anon"
    return f"{tok.client_id}:{subj}"


__all__ = [
    "StaticEnvTokenVerifier",
    "WorkspaceAuthorizer",
    "WorkspaceJWTVerifier",
    "build_token_verifier",
    "is_secret_relative_path",
    "resolve_principal_and_authorize_workspace",
]
