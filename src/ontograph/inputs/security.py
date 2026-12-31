"""Phase 4B secret redaction wrapper and descriptor-based authorized local log access."""

from __future__ import annotations

import errno
import os
import re
import stat
import sys
from pathlib import Path, PurePosixPath

from ontograph.errors import WorkspaceSecurityError
from ontograph.retrieval.diagnostics import Redactor, is_benign_secret_or_type

# Bounded, backtracking-safe additive secret patterns layered over Phase 2 `Redactor`.
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,512}\.eyJ[A-Za-z0-9_-]{8,1024}\.[A-Za-z0-9_-]{8,512}\b"
)
_ENV_SECRET_RE = re.compile(
    r"(?i)\b([A-Z0-9_]{0,32}(?:API_?KEY|AUTH_?TOKEN|ACCESS_?TOKEN|REFRESH_?TOKEN|"
    r"SESSION_?SECRET|JWT_?SECRET|CLIENT_?SECRET|SECRET_?KEY|PRIVATE_?KEY_?PASS|"
    r"DB_?PASS(?:WORD)?|PGPASSWORD|REDIS_?PASS(?:WORD)?|MYSQL_?PWD|"
    r"CREDENTIAL|PASSWORD|PASSWD|TOKEN|SECRET))"
    r"((?:\s*:\s*[A-Za-z0-9_\[\]|.<>]{1,32})?\s*=\s*['\"]?|\s*:\s*['\"]?)"
    r"([^\s'\",;&]{4,256})"
)
_SLACK_TOKEN_RE = re.compile(r"\bxox[bpars]-[A-Za-z0-9-]{16,128}\b")
_GITLAB_TOKEN_RE = re.compile(r"\bglpat-[A-Za-z0-9_-]{16,128}\b")
_GOOGLE_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z_-]{32,64}\b")
_STRIPE_KEY_RE = re.compile(r"\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,128}\b")
_EXTRA_HEADER_RE = re.compile(
    r"(?i)((?:x-session-token|x-access-token|x-refresh-token|proxy-authorization)"
    r"\s*:\s*(?:bearer\s+|basic\s+)?)([^\r\n;,'\"\s]{6,256})"
)

SUPPORTED_REDACTION_PATTERNS: tuple[str, ...] = (
    "pem_private_key_blocks",
    "authorization_bearer_basic",
    "cookies_and_set_cookie",
    "header_api_keys_and_tokens",
    "url_embedded_credentials",
    "query_string_secrets",
    "jwt_tokens",
    "sensitive_env_var_assignments",
    "aws_access_keys",
    "github_tokens",
    "openai_sk_tokens",
    "stripe_api_keys",
    "slack_tokens",
    "gitlab_tokens",
    "google_api_keys",
)


class ProductionRedactor:
    """Streaming secret redactor reusing Phase 2 `Redactor` plus JWT/env/provider patterns.

    Limitations: pattern-based redaction cannot guarantee universal detection of arbitrary
    unlabeled secrets, custom binary encodings, or split non-PEM multi-line secrets.
    """

    def __init__(self) -> None:
        self._base = Redactor()
        self.extra_redaction_count = 0
        self.categories: set[str] = set()

    @property
    def redaction_count(self) -> int:
        return self._base.redaction_count + self.extra_redaction_count

    @property
    def in_pem_block(self) -> bool:
        return self._base.in_pem_block

    def redact_line(self, line: str) -> str:
        if not self._base.in_pem_block and "eyJ" in line and "." in line:
            line, n_jwt = _JWT_RE.subn("[REDACTED_JWT]", line)
            if n_jwt:
                self.extra_redaction_count += n_jwt
                self.categories.add("jwt")

        before_base = self._base.redaction_count
        out = self._base.redact_line(line)
        if self._base.redaction_count > before_base:
            if "[REDACTED_PRIVATE_KEY" in out:
                self.categories.add("pem_private_key")
            elif "[REDACTED_AWS_KEY]" in out:
                self.categories.add("cloud_token")
            elif "[REDACTED_GH_TOKEN]" in out or "[REDACTED_TOKEN]" in out:
                self.categories.add("provider_token")
            else:
                self.categories.add("phase2_header_or_credential")

        if "[REDACTED_PRIVATE_KEY" in out:
            return out

        low = out.lower()
        if ":" in out and (
            "x-session" in low
            or "x-access" in low
            or "x-refresh" in low
            or "proxy-auth" in low
        ):
            out, n = _EXTRA_HEADER_RE.subn(r"\1[REDACTED]", out)
            if n:
                self.extra_redaction_count += n
                self.categories.add("header_secret")

        if ("=" in out or ":" in out) and (
            "key" in low
            or "token" in low
            or "secret" in low
            or "pass" in low
            or "cred" in low
            or "pwd" in low
        ):
            def _mask_env(m: re.Match[str]) -> str:
                sep = m.group(2)
                if is_benign_secret_or_type(sep, m.group(3), key_name=m.group(1)):
                    return m.group(0)
                self.extra_redaction_count += 1
                self.categories.add("env_secret")
                return f"{m.group(1)}{sep}[REDACTED]"

            out = _ENV_SECRET_RE.sub(_mask_env, out)

        if "xox" in out:
            out, n = _SLACK_TOKEN_RE.subn("[REDACTED_TOKEN]", out)
            if n:
                self.extra_redaction_count += n
                self.categories.add("provider_token")
        if "glpat-" in out:
            out, n = _GITLAB_TOKEN_RE.subn("[REDACTED_TOKEN]", out)
            if n:
                self.extra_redaction_count += n
                self.categories.add("provider_token")
        if "AIza" in out:
            out, n = _GOOGLE_KEY_RE.subn("[REDACTED_TOKEN]", out)
            if n:
                self.extra_redaction_count += n
                self.categories.add("cloud_token")
        if "_live_" in out or "_test_" in out:
            out, n = _STRIPE_KEY_RE.subn("[REDACTED_TOKEN]", out)
            if n:
                self.extra_redaction_count += n
                self.categories.add("provider_token")
        return out


def redact_production_text(text: str) -> tuple[str, int, tuple[str, ...]]:
    """Redact arbitrary text using `ProductionRedactor`, preserving line count."""
    if not text:
        return "", 0, ()
    red = ProductionRedactor()
    lines = text.splitlines()
    out = "\n".join(red.redact_line(line) for line in lines)
    if text.endswith("\n"):
        out += "\n"
    return out, red.redaction_count, tuple(sorted(red.categories))


def sanitize_error_message(message: str, *, max_len: int = 240) -> str:
    """Redact potential secrets from validation/error messages before returning or logging."""
    redacted, _, _ = redact_production_text(message)
    flat = " ".join(redacted.splitlines()).strip()
    return flat[:max_len]


def _validate_root_candidate(root: str | Path) -> Path:
    s = str(root)
    if not s or "\x00" in s or "://" in s:
        raise WorkspaceSecurityError("Invalid authorized root path")
    return Path(os.path.realpath(s))


def _walk_open_regular_under_root(
    root: Path, rel_parts: tuple[str, ...], raw_display: str
) -> tuple[int, str, int]:
    """Descriptor-walk `rel_parts` beneath `root` using `openat(..., O_NOFOLLOW)`."""
    if not rel_parts:
        raise WorkspaceSecurityError(
            f"Log path resolves to a directory, not a file: {raw_display!r}"
        )
    for part in rel_parts:
        if not part or part in (".", "..") or "\x00" in part:
            raise WorkspaceSecurityError(
                f"Path traversal or invalid segment in log_path: {raw_display!r}"
            )

    if sys.platform == "win32":
        # Windows does not support os.open(..., dir_fd=...); walk with lstat + reparse check.
        # Note: NTFS reparse-point TOCTOU parity with POSIX openat(O_NOFOLLOW) is NOT claimed.
        reparse_flag = 0x0400  # FILE_ATTRIBUTE_REPARSE_POINT
        root_str = str(root)
        root_prefix = root_str if root_str.endswith(os.sep) else root_str + os.sep
        cur = root
        for part in rel_parts:
            cur = cur / part
            try:
                lst = os.lstat(cur)
            except OSError as exc:
                safe_err = sanitize_error_message(exc.strerror or str(exc))
                raise WorkspaceSecurityError(
                    f"Cannot safely access log_path component: {safe_err}"
                ) from exc
            attrs = int(getattr(lst, "st_file_attributes", 0))
            if stat.S_ISLNK(lst.st_mode) or (attrs & reparse_flag):
                safe_p = sanitize_error_message(raw_display)
                raise WorkspaceSecurityError(
                    f"Symlink or reparse point rejected for log_path: {safe_p!r}"
                )
        real_cur = os.path.realpath(cur)
        if not (real_cur == root_str or real_cur.startswith(root_prefix)):
            safe_p = sanitize_error_message(raw_display)
            raise WorkspaceSecurityError(f"log_path escapes authorized root: {safe_p!r}")
        win_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        try:
            file_fd = os.open(cur, win_flags)
        except OSError as exc:
            raise WorkspaceSecurityError(
                f"Cannot safely open log_path: {sanitize_error_message(exc.strerror or str(exc))}"
            ) from exc
        try:
            st = os.fstat(file_fd)
            if not stat.S_ISREG(st.st_mode):
                raise WorkspaceSecurityError(
                    f"Non-regular log file rejected: {sanitize_error_message(raw_display)!r}"
                )
            return file_fd, real_cur, int(st.st_size)
        except Exception:
            os.close(file_fd)
            raise

    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    step_flags = dir_flags | getattr(os, "O_NOFOLLOW", 0)
    file_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_BINARY", 0)
    )

    try:
        cur_fd = os.open(root, dir_flags)
    except OSError as exc:
        raise WorkspaceSecurityError(f"Authorized log root unavailable: {exc}") from exc

    try:
        for part in rel_parts[:-1]:
            try:
                next_fd = os.open(part, step_flags, dir_fd=cur_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    safe_p = sanitize_error_message(raw_display)
                    raise WorkspaceSecurityError(
                        f"Symlink component rejected for log_path: {safe_p!r}"
                    ) from exc
                safe_err = sanitize_error_message(exc.strerror or str(exc))
                raise WorkspaceSecurityError(
                    f"Cannot traverse log_path component: {safe_err}"
                ) from exc
            os.close(cur_fd)
            cur_fd = next_fd

        leaf = rel_parts[-1]
        try:
            file_fd = os.open(leaf, file_flags, dir_fd=cur_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise WorkspaceSecurityError(
                    f"Symlink rejected for log_path: {sanitize_error_message(raw_display)!r}"
                ) from exc
            raise WorkspaceSecurityError(
                f"Cannot safely open log_path: {sanitize_error_message(exc.strerror or str(exc))}"
            ) from exc
    finally:
        os.close(cur_fd)

    try:
        st = os.fstat(file_fd)
        if not stat.S_ISREG(st.st_mode):
            raise WorkspaceSecurityError(
                f"Non-regular log file rejected: {sanitize_error_message(raw_display)!r}"
            )
        canonical = str(root.joinpath(*rel_parts))
        return file_fd, canonical, int(st.st_size)
    except Exception:
        os.close(file_fd)
        raise


def open_authorized_log_fd(
    log_path: str,
    *,
    workspace_root: Path,
    authorized_roots: tuple[str, ...] = (),
) -> tuple[int, str, int]:
    """Open a regular log file strictly within `workspace_root` or explicit `authorized_roots`.

    Never auto-authorizes `log_path.parent`. Walks directory components via `dir_fd` +
    `O_NOFOLLOW` to prevent symlink escapes and path-check-then-reopen TOCTOU races.
    """
    if not log_path or "\x00" in log_path:
        raise WorkspaceSecurityError("Empty or NUL-containing log_path rejected")
    if "://" in log_path:
        raise WorkspaceSecurityError("Remote URI or file:// scheme forbidden for log_path")
    if sys.platform != "win32":
        if len(log_path) >= 2 and log_path[1] == ":" and log_path[0].isalpha():
            raise WorkspaceSecurityError("Unsupported drive-qualified log_path")
        if "\\" in log_path:
            raise WorkspaceSecurityError("Backslash path separators forbidden in log_path")
    elif "\\" in log_path and not Path(log_path).is_absolute():
        log_path = log_path.replace("\\", "/")

    canon_ws = _validate_root_candidate(workspace_root)
    extra_roots: list[Path] = []
    for r in authorized_roots:
        extra_roots.append(_validate_root_candidate(r))
    allowed_roots = [canon_ws, *extra_roots]

    raw_p = Path(log_path)
    if not raw_p.is_absolute():
        norm_parts = PurePosixPath(log_path).parts
        if any(p == ".." for p in norm_parts):
            raise WorkspaceSecurityError("Path traversal ('..') forbidden in log_path")
        clean_parts = tuple(p for p in norm_parts if p not in ("", "."))
        return _walk_open_regular_under_root(canon_ws, clean_parts, log_path)

    if any(p == ".." for p in raw_p.parts):
        raise WorkspaceSecurityError("Path traversal ('..') forbidden in log_path")

    for root in allowed_roots:
        try:
            rel = raw_p.relative_to(root)
        except ValueError:
            continue
        return _walk_open_regular_under_root(root, rel.parts, log_path)

    raise WorkspaceSecurityError(
        "log_path is outside the workspace and explicitly authorized roots"
    )


__all__ = [
    "SUPPORTED_REDACTION_PATTERNS",
    "ProductionRedactor",
    "open_authorized_log_fd",
    "redact_production_text",
    "sanitize_error_message",
]
