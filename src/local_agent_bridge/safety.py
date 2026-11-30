"""Filesystem-containment, environment-stripping, and redaction primitives.

This module was extracted from Token Battery's Codex executor.  It has no
provider-specific behavior: everything here is generic safety machinery for
running an untrusted-output agent process from a trusted local application.
"""

from __future__ import annotations

import math
import os
import re
import stat
import tempfile
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from .errors import PathSafetyError, ResourceLimitError

# Environment-variable names whose values must never reach a child agent
# process, plus generic markers that identify credential-shaped variables.
SENSITIVE_ENVIRONMENT_MARKERS: tuple[str, ...] = (
    "ACCESS_KEY",
    "API_KEY",
    "PASSWORD",
    "PRIVATE_KEY",
    "SECRET",
    "TOKEN",
)

# Small runtime allowlist forwarded to child processes.  This deliberately
# omits credential handles and config paths such as SSH_AUTH_SOCK, KUBECONFIG,
# DOCKER_CONFIG, NETRC, and GOOGLE_APPLICATION_CREDENTIALS as well as literal
# tokens/secrets.
ALLOWED_CHILD_ENVIRONMENT_VARIABLES: frozenset[str] = frozenset(
    {
        "ALL_PROXY",
        "APPDATA",
        "CODEX_CA_CERTIFICATE",
        "CODEX_HOME",
        "COLORTERM",
        "COMMONPROGRAMFILES",
        "COMSPEC",
        "HOME",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "LANG",
        "LANGUAGE",
        "LOCALAPPDATA",
        "NO_PROXY",
        "PATH",
        "PATHEXT",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "REQUESTS_CA_BUNDLE",
        "SSL_CERT_FILE",
        "SYSTEMROOT",
        "TEMP",
        "TERM",
        "TMP",
        "TMPDIR",
        "USER",
        "USERNAME",
        "USERPROFILE",
        "VIRTUAL_ENV",
        "WINDIR",
    }
)

# Diagnostic output may contain provider error envelopes.  Preserve the useful
# evidence, but scrub credential-shaped values before they can reach a UI or a
# persisted evidence file.
DIAGNOSTIC_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b(?:sess|session)-[A-Za-z0-9._-]{8,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    re.compile(
        r"(?i)(\b(?:OPENAI_API_KEY|CODEX_API_KEY|CODEX_ACCESS_TOKEN|"
        r"access[_-]?token|refresh[_-]?token|id[_-]?token|api[_-]?key|"
        r"password|secret|authorization)\b(?:\\?[\"'])?\s*[:=]\s*"
        r"(?:\\?[\"'])?)([^\s,}\"']+)"
    ),
)
# Indexes of patterns whose leading capture group must be preserved.
_KEEP_PREFIX_PATTERN_INDEXES = frozenset({0, 4})
_SENSITIVE_METADATA_NAMES = frozenset(
    {
        "ACCESS_KEY",
        "ACCESS_TOKEN",
        "API_KEY",
        "AUTHORIZATION",
        "CLIENT_SECRET",
        "CREDENTIAL",
        "ID_TOKEN",
        "PASSWORD",
        "PRIVATE_KEY",
        "REFRESH_TOKEN",
        "SECRET",
        "SESSION_TOKEN",
        "TOKEN",
    }
)
_SENSITIVE_METADATA_SUFFIXES = tuple(f"_{name}" for name in _SENSITIVE_METADATA_NAMES)


def _is_sensitive_metadata_key(value: str) -> bool:
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").upper()
    return normalized in _SENSITIVE_METADATA_NAMES or normalized.endswith(
        _SENSITIVE_METADATA_SUFFIXES
    )


def coerce_text(value: Any) -> str:
    """Decode bytes and stringify arbitrary values without raising."""

    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def shorten(value: str, limit: int = 1_000) -> str:
    """Collapse whitespace and truncate long diagnostic text."""

    text = " ".join(value.strip().split())
    return text if len(text) <= limit else text[:limit] + "..."


def sanitize_diagnostic_text(value: Any) -> str:
    """Remove credential-shaped values from evidence while preserving context."""

    text = coerce_text(value)
    for index, pattern in enumerate(DIAGNOSTIC_SECRET_PATTERNS):
        if index in _KEEP_PREFIX_PATTERN_INDEXES:
            text = pattern.sub(r"\1[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return "".join(
        character for character in text if character in "\n\r\t" or ord(character) >= 32
    )


def sanitize_metadata(
    value: Any,
    *,
    max_depth: int = 8,
    max_items: int = 256,
    max_string_chars: int = 16_384,
) -> Any:
    """Return a bounded, credential-redacted JSON-shaped metadata value.

    Values under credential-shaped keys are removed even when the value itself
    does not resemble a token.  This is intended for diagnostics/evidence, not
    for transforming prompts or model output.
    """

    remaining = [max(1, int(max_items))]

    def clean(item: Any, *, depth: int, key_hint: str = "") -> Any:
        if depth > max_depth:
            return "[TRUNCATED]"
        if key_hint and _is_sensitive_metadata_key(key_hint):
            return "[REDACTED]"
        if isinstance(item, Mapping):
            result: dict[str, Any] = {}
            for raw_key, raw_value in item.items():
                if remaining[0] <= 0:
                    result["[TRUNCATED]"] = True
                    break
                remaining[0] -= 1
                key = shorten(sanitize_diagnostic_text(raw_key), 256)
                result[key] = clean(raw_value, depth=depth + 1, key_hint=key)
            return result
        if isinstance(item, (list, tuple)):
            result_list: list[Any] = []
            for child in item:
                if remaining[0] <= 0:
                    result_list.append("[TRUNCATED]")
                    break
                remaining[0] -= 1
                result_list.append(clean(child, depth=depth + 1))
            return result_list
        if isinstance(item, str):
            cleaned = sanitize_diagnostic_text(item)
            return cleaned if len(cleaned) <= max_string_chars else cleaned[:max_string_chars] + "..."
        if isinstance(item, float) and not math.isfinite(item):
            return "[NON_FINITE]"
        if item is None or isinstance(item, (bool, int, float)):
            return item
        return shorten(sanitize_diagnostic_text(item), max_string_chars)

    return clean(value, depth=0)


def build_child_environment(
    *,
    blocked: Iterable[str] = (),
    source: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a minimal child environment stripped of credential-shaped values."""

    environment = os.environ if source is None else source
    blocked_upper = {str(name).strip().upper() for name in blocked if str(name).strip()}
    result: dict[str, str] = {}
    for key, value in environment.items():
        upper = key.upper()
        if not (
            upper in ALLOWED_CHILD_ENVIRONMENT_VARIABLES or upper.startswith("LC_")
        ):
            continue
        if upper in blocked_upper or any(
            marker in upper for marker in SENSITIVE_ENVIRONMENT_MARKERS
        ):
            continue
        if upper in {"ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY"}:
            candidate = str(value)
            try:
                parsed = urlsplit(candidate if "://" in candidate else f"//{candidate}")
            except ValueError:
                continue
            if parsed.username is not None or parsed.password is not None:
                # Never normalize/rewrite a secret-bearing proxy URI: simply
                # keep the entire variable out of the child environment.
                continue
        result[key] = value
    return result


def safe_join(root: str | Path, relative: str | Path) -> Path:
    """Resolve *relative* below *root*, raising on traversal or absolute paths."""

    root_path = Path(root).resolve()
    relative_path = Path(relative)
    if relative_path.is_absolute() or relative_path.drive:
        raise PathSafetyError(f"path must be relative to {root_path}: {relative!r}")
    destination = (root_path / relative_path).resolve()
    try:
        destination.relative_to(root_path)
    except ValueError as exc:
        raise PathSafetyError(f"path escapes permitted root {root_path}: {relative!r}") from exc
    return destination


def ensure_contained(root: str | Path, path: str | Path) -> Path:
    """Resolve an existing or prospective path and prove it is below *root*."""

    root_path = Path(root).resolve()
    candidate = Path(path).resolve()
    try:
        candidate.relative_to(root_path)
    except ValueError as exc:
        raise PathSafetyError(f"{candidate} is outside permitted root {root_path}") from exc
    return candidate


def _lexical_absolute(path: str | Path) -> Path:
    """Return an absolute path without resolving links/reparse points."""

    return Path(os.path.abspath(os.fspath(path)))


def ensure_plain_directory_path(
    path: str | Path,
    *,
    create: bool = False,
) -> Path:
    """Reject links/reparse points in every existing component of a directory path."""

    candidate = _lexical_absolute(path)
    components = [*reversed(candidate.parents), candidate]

    def inspect() -> None:
        for component in components:
            if not os.path.lexists(component):
                continue
            if is_unsafe_filesystem_link(component):
                raise PathSafetyError(
                    f"directory path contains a link/reparse component: {component}"
                )
            if not component.is_dir():
                raise PathSafetyError(f"directory path contains a non-directory: {component}")

    inspect()
    if create:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise PathSafetyError(f"could not create directory {candidate}: {exc}") from exc
        inspect()
    return candidate.resolve()


def is_dangerously_broad_path(path: str | Path) -> bool:
    """Return True for roots that are never suitable as a bounded agent workspace."""

    resolved = Path(path).resolve()
    candidates: set[Path] = {Path(resolved.anchor).resolve()}
    try:
        home = Path.home().resolve()
        candidates.update((home, home.parent))
    except OSError:
        pass
    try:
        candidates.add(Path(tempfile.gettempdir()).resolve())
    except OSError:
        pass
    return resolved in candidates


def is_unsafe_filesystem_link(path: Path) -> bool:
    """Detect symlinks, junctions/reparse points, and multi-link regular files."""

    try:
        if path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)()):
            return True
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if reparse_flag and getattr(info, "st_file_attributes", 0) & reparse_flag:
        return True
    return stat.S_ISREG(info.st_mode) and getattr(info, "st_nlink", 1) != 1


def bounded_tree_entries(root: Path, *, limit: int) -> tuple[Path, ...]:
    """Enumerate a possibly model-written tree without following links.

    Raises :class:`ResourceLimitError` when the tree contains more than
    ``limit`` entries and :class:`PathSafetyError` when a directory cannot be
    inspected.  Link-like entries are returned but never traversed.
    """

    pending = [root]
    entries: list[Path] = []
    while pending:
        directory = pending.pop()
        try:
            iterator = os.scandir(directory)
        except OSError as exc:
            raise PathSafetyError(f"could not inspect directory: {directory}: {exc}") from exc
        with iterator:
            for entry in iterator:
                path = Path(entry.path)
                entries.append(path)
                if len(entries) > limit:
                    raise ResourceLimitError(
                        f"tree below {root} contains more than {limit} filesystem entries"
                    )
                if is_unsafe_filesystem_link(path):
                    # Never traverse links; the caller decides how to report them.
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
    return tuple(sorted(entries, key=lambda path: path.relative_to(root).as_posix()))


def atomic_write_text(destination: Path, content: str) -> None:
    """Replace an evidence file without following a model-created link.

    The write happens in a same-directory temporary file which is fsynced and
    then moved over the destination with ``os.replace``, so a symlink planted
    at ``destination`` is replaced rather than followed.
    """

    ensure_plain_directory_path(destination.parent, create=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _stable_file_identity(info: os.stat_result) -> tuple[int, ...]:
    return (
        int(info.st_mode),
        int(info.st_dev),
        int(info.st_ino),
        int(info.st_size),
        int(getattr(info, "st_mtime_ns", int(info.st_mtime * 1_000_000_000))),
        int(getattr(info, "st_nlink", 1)),
        int(getattr(info, "st_file_attributes", 0)),
    )


def _require_plain_single_link_file(info: os.stat_result, path: Path) -> None:
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if (
        not stat.S_ISREG(info.st_mode)
        or getattr(info, "st_nlink", 1) != 1
        or bool(reparse_flag and getattr(info, "st_file_attributes", 0) & reparse_flag)
    ):
        raise PathSafetyError(f"file is not a stable plain single-link file: {path}")


def _stable_file_digest(
    path: Path,
    *,
    max_bytes: int | None,
) -> tuple[int, str]:
    """Return size/hash from one stable bounded read or fail closed on mutation."""

    try:
        before = path.lstat()
        _require_plain_single_link_file(before, path)
        if max_bytes is not None and before.st_size > max_bytes:
            raise ResourceLimitError(f"file exceeds {max_bytes} bytes: {path}")

        digest = sha256()
        total = 0
        with path.open("rb") as handle:
            opened_before = os.fstat(handle.fileno())
            _require_plain_single_link_file(opened_before, path)
            if _stable_file_identity(opened_before) != _stable_file_identity(before):
                raise PathSafetyError(f"file changed while it was being opened: {path}")
            if max_bytes is not None and opened_before.st_size > max_bytes:
                raise ResourceLimitError(f"file exceeds {max_bytes} bytes: {path}")
            while chunk := handle.read(64 * 1024):
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise ResourceLimitError(f"file grew beyond {max_bytes} bytes: {path}")
                digest.update(chunk)
            opened_after = os.fstat(handle.fileno())
            _require_plain_single_link_file(opened_after, path)

        after = path.lstat()
        _require_plain_single_link_file(after, path)
    except (PathSafetyError, ResourceLimitError):
        raise
    except OSError as exc:
        raise PathSafetyError(f"file could not be read stably: {path}: {exc}") from exc

    identities = {
        _stable_file_identity(before),
        _stable_file_identity(opened_before),
        _stable_file_identity(opened_after),
        _stable_file_identity(after),
    }
    if len(identities) != 1 or total != opened_before.st_size:
        raise PathSafetyError(f"file changed while it was being hashed: {path}")
    return total, digest.hexdigest()


def file_sha256(path: Path, *, max_bytes: int | None = None) -> str:
    """Hash a stable plain file incrementally under an optional byte bound."""

    _size, digest = _stable_file_digest(path, max_bytes=max_bytes)
    return digest


def file_evidence(
    path: Path,
    root: Path,
    *,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    """Content-addressed, root-relative description of one produced file."""

    size, digest = _stable_file_digest(path, max_bytes=max_bytes)
    return {
        "path": path.relative_to(root.resolve()).as_posix(),
        "bytes": size,
        "sha256": digest,
    }


__all__ = [
    "ALLOWED_CHILD_ENVIRONMENT_VARIABLES",
    "DIAGNOSTIC_SECRET_PATTERNS",
    "SENSITIVE_ENVIRONMENT_MARKERS",
    "atomic_write_text",
    "bounded_tree_entries",
    "build_child_environment",
    "coerce_text",
    "ensure_contained",
    "ensure_plain_directory_path",
    "file_evidence",
    "file_sha256",
    "is_unsafe_filesystem_link",
    "is_dangerously_broad_path",
    "safe_join",
    "sanitize_diagnostic_text",
    "sanitize_metadata",
    "shorten",
]
