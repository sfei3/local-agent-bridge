"""Frozen public contracts exchanged between applications and backends.

These types are the stable API surface of the bridge.  New fields may be added
with defaults, but existing fields, billing kinds, and failure codes must not
change meaning between releases.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, Mapping

from .errors import RequestValidationError

SandboxMode = Literal["read-only", "workspace-write"]
SANDBOX_MODES: tuple[str, ...] = ("read-only", "workspace-write")

# Internet access is deliberately independent from filesystem sandboxing.
# ``live_research`` enables only a backend's declared first-party research
# tool; it never implies unrestricted shell networking.
InternetMode = Literal["disabled", "live_research"]
INTERNET_MODES: tuple[str, ...] = ("disabled", "live_research")

# -- Billing identities ------------------------------------------------------
# Machine-readable billing kinds. Every result records the billing identity of
# the backend that actually executed, so applications can never confuse
# subscription usage with separately billed API usage.
BILLING_CHATGPT_SUBSCRIPTION = "chatgpt_subscription"
BILLING_SEPARATELY_BILLED_API = "separately_billed_api"
BILLING_EXTERNAL_SUBSCRIPTION = "external_subscription"
BILLING_OFFLINE = "offline"
BILLING_UNKNOWN = "unknown"
BILLING_KINDS: frozenset[str] = frozenset(
    {
        BILLING_CHATGPT_SUBSCRIPTION,
        BILLING_SEPARATELY_BILLED_API,
        BILLING_EXTERNAL_SUBSCRIPTION,
        BILLING_OFFLINE,
        BILLING_UNKNOWN,
    }
)

# -- Failure codes ------------------------------------------------------------
# Stable machine-readable failure vocabulary. Backends may add codes, but they
# must never change the meaning of an existing code.
FAILURE_CODES: frozenset[str] = frozenset(
    {
        "cli_not_installed",
        "unsupported_cli",
        "not_authenticated",
        "wrong_auth_method",
        "authentication_check_failed",
        "backend_busy",
        "cancelled",
        "usage_limit",
        "command_failed",
        "timeout",
        "malformed_output",
        "invalid_response_schema",
        "no_artifact",
        "unsafe_workspace",
        "resource_limit",
        "unsupported_backend",
        "unsupported_artifact",
        "internet_policy_violation",
        "research_not_performed",
    }
)


_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_OUTPUT_SCHEMA_MAX_BYTES = 256 * 1024
_OUTPUT_SCHEMA_MAX_DEPTH = 32
_OUTPUT_SCHEMA_MAX_NODES = 4_096
_METADATA_MAX_BYTES = 64 * 1024
_METADATA_MAX_DEPTH = 16
_METADATA_MAX_NODES = 2_048


def _validate_json_shape(
    value: Any,
    *,
    field_name: str,
    max_depth: int,
    max_nodes: int,
) -> None:
    """Bound JSON depth/nodes and reject cycles before invoking json.dumps."""

    stack: list[tuple[bool, Any, int]] = [(True, value, 0)]
    active_container_ids: set[int] = set()
    nodes = 0
    while stack:
        entering, item, depth = stack.pop()
        if not entering:
            active_container_ids.remove(id(item))
            continue
        nodes += 1
        if nodes > max_nodes:
            raise RequestValidationError(
                f"{field_name} contains more than {max_nodes} JSON nodes"
            )
        if depth > max_depth:
            raise RequestValidationError(
                f"{field_name} exceeds the maximum JSON depth of {max_depth}"
            )
        if isinstance(item, Mapping):
            if any(not isinstance(key, str) for key in item):
                raise RequestValidationError(
                    f"{field_name} object keys must be strings"
                )
            identity = id(item)
            if identity in active_container_ids:
                raise RequestValidationError(f"{field_name} must not contain cycles")
            if len(item) > max_nodes - nodes:
                raise RequestValidationError(
                    f"{field_name} contains more than {max_nodes} JSON nodes"
                )
            active_container_ids.add(identity)
            stack.append((False, item, depth))
            stack.extend((True, child, depth + 1) for child in reversed(tuple(item.values())))
            continue
        if isinstance(item, (list, tuple)):
            identity = id(item)
            if identity in active_container_ids:
                raise RequestValidationError(f"{field_name} must not contain cycles")
            if len(item) > max_nodes - nodes:
                raise RequestValidationError(
                    f"{field_name} contains more than {max_nodes} JSON nodes"
                )
            active_container_ids.add(identity)
            stack.append((False, item, depth))
            stack.extend((True, child, depth + 1) for child in reversed(tuple(item)))
            continue
        if item is None or isinstance(item, (str, bool, int)):
            continue
        if isinstance(item, float) and math.isfinite(item):
            continue
        raise RequestValidationError(
            f"{field_name} contains a non-JSON-compatible {type(item).__name__}"
        )


def _deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _deep_freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_deep_freeze(item) for item in value)
    return value


def _deep_thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _deep_thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_deep_thaw(item) for item in value]
    if isinstance(value, list):
        return [_deep_thaw(item) for item in value]
    return value


def _json_object(
    value: Mapping[str, Any],
    *,
    field_name: str,
    deep_freeze: bool = True,
    max_bytes: int,
    max_depth: int,
    max_nodes: int,
) -> Mapping[str, Any]:
    """Return a detached JSON object, rejecting NaN and non-string keys."""

    _validate_json_shape(
        value,
        field_name=field_name,
        max_depth=max_depth,
        max_nodes=max_nodes,
    )
    try:
        encoded = json.dumps(dict(value), allow_nan=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > max_bytes:
            raise RequestValidationError(
                f"{field_name} exceeds the maximum encoded size of {max_bytes} bytes"
            )
        decoded = json.loads(encoded)
    except RequestValidationError:
        raise
    except (OverflowError, RecursionError, TypeError, ValueError) as exc:
        raise RequestValidationError(
            f"{field_name} must contain only finite JSON-compatible values: {exc}"
        ) from exc
    if not isinstance(decoded, dict):  # defensive: Mapping always serializes as an object
        raise RequestValidationError(f"{field_name} must be a JSON object")
    return _deep_freeze(decoded) if deep_freeze else MappingProxyType(decoded)


@dataclass(frozen=True)
class AgentRunRequest:
    """One bounded, provider-neutral agent invocation.

    ``workspace`` is the directory the agent runs in.  With ``read-only`` the
    agent may not write anything; with ``workspace-write`` it may create or
    modify files only below ``workspace``.
    """

    app_id: str
    prompt: str
    workspace: Path
    sandbox: SandboxMode = "read-only"
    output_schema: Mapping[str, object] | None = None
    timeout_seconds: float = 600.0
    request_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    internet_mode: InternetMode = "disabled"

    def __post_init__(self) -> None:
        if not isinstance(self.app_id, str) or not self.app_id.strip():
            raise RequestValidationError("app_id must be a non-empty string")
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise RequestValidationError("prompt must be a non-empty string")
        if not isinstance(self.workspace, (str, os.PathLike)):
            raise RequestValidationError("workspace must be a path-like value")
        if isinstance(self.workspace, str) and not self.workspace.strip():
            raise RequestValidationError("workspace must not be an empty path")
        try:
            object.__setattr__(self, "workspace", Path(self.workspace))
        except (TypeError, ValueError, OSError) as exc:
            raise RequestValidationError(f"workspace is not a valid path: {exc}") from exc
        if self.sandbox not in SANDBOX_MODES:
            raise RequestValidationError(
                f"sandbox must be one of {SANDBOX_MODES}, not {self.sandbox!r}"
            )
        if self.internet_mode not in INTERNET_MODES:
            raise RequestValidationError(
                f"internet_mode must be one of {INTERNET_MODES}, "
                f"not {self.internet_mode!r}"
            )
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(float(self.timeout_seconds))
            or self.timeout_seconds <= 0
        ):
            raise RequestValidationError("timeout_seconds must be a positive finite number")
        if self.request_id is not None:
            if not isinstance(self.request_id, str) or not _REQUEST_ID_PATTERN.fullmatch(
                self.request_id
            ):
                raise RequestValidationError(
                    "request_id must be a safe 1-128 character identifier containing only "
                    "letters, digits, '.', '_' or '-'"
                )
            if self.request_id in {".", ".."}:
                raise RequestValidationError("request_id must not be '.' or '..'")
        if self.output_schema is not None:
            if not isinstance(self.output_schema, Mapping):
                raise RequestValidationError("output_schema must be a mapping or None")
            object.__setattr__(
                self,
                "output_schema",
                _json_object(
                    self.output_schema,
                    field_name="output_schema",
                    deep_freeze=False,
                    max_bytes=_OUTPUT_SCHEMA_MAX_BYTES,
                    max_depth=_OUTPUT_SCHEMA_MAX_DEPTH,
                    max_nodes=_OUTPUT_SCHEMA_MAX_NODES,
                ),
            )
        if not isinstance(self.metadata, Mapping):
            raise RequestValidationError("metadata must be a mapping")
        object.__setattr__(
            self,
            "metadata",
            _json_object(
                self.metadata,
                field_name="metadata",
                max_bytes=_METADATA_MAX_BYTES,
                max_depth=_METADATA_MAX_DEPTH,
                max_nodes=_METADATA_MAX_NODES,
            ),
        )


@dataclass(frozen=True)
class AgentRunResult:
    """Auditable outcome of one agent invocation.

    ``evidence`` contains only sanitized operational metadata (hashes, sizes,
    durations, the exact command).  It never contains credentials, raw
    authentication output, or environment-variable values.
    """

    ok: bool
    request_id: str
    backend_id: str
    backend_label: str
    billing_kind: str
    authentication_method: str | None = None
    model: str | None = None
    final_text: str | None = None
    structured_output: object | None = None
    artifact_files: tuple[Path, ...] = ()
    failure_code: str | None = None
    error_message: str | None = None
    exit_code: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_seconds: float | None = None
    evidence: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "artifact_files", tuple(Path(p) for p in self.artifact_files))
        object.__setattr__(
            self,
            "evidence",
            _deep_freeze(dict(self.evidence or {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "request_id": self.request_id,
            "backend_id": self.backend_id,
            "backend_label": self.backend_label,
            "billing_kind": self.billing_kind,
            "authentication_method": self.authentication_method,
            "model": self.model,
            "final_text": self.final_text,
            "structured_output": self.structured_output,
            "artifact_files": [str(path) for path in self.artifact_files],
            "failure_code": self.failure_code,
            "error_message": self.error_message,
            "exit_code": self.exit_code,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "duration_seconds": self.duration_seconds,
            "evidence": _deep_thaw(self.evidence),
        }


@dataclass(frozen=True)
class BackendDiagnostic:
    """Credential-free result of an installation, authentication, or connection check."""

    ok: bool
    code: str
    message: str
    executable: str | None = None
    version: str | None = None
    authenticated: bool | None = None
    auth_method: str | None = None
    model: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "metadata",
            _deep_freeze(dict(self.metadata or {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "message": self.message,
            "executable": self.executable,
            "version": self.version,
            "authenticated": self.authenticated,
            "auth_method": self.auth_method,
            "model": self.model,
            "metadata": _deep_thaw(self.metadata),
        }


@dataclass(frozen=True)
class BackendCapabilities:
    """Feature surface a backend supports; used for explicit capability checks."""

    supports_structured_output: bool = False
    supports_file_artifacts: bool = False
    sandbox_modes: tuple[str, ...] = ()
    internet_modes: tuple[str, ...] = ("disabled",)


@dataclass(frozen=True)
class DiagnosticsReport:
    """Combined non-consuming health report for one backend."""

    backend_id: str
    backend_label: str
    billing_kind: str
    ok: bool
    installed: bool
    executable: str | None
    version: str | None
    authenticated: bool | None
    authentication_method: str | None
    model: str | None
    failure_code: str | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend_id": self.backend_id,
            "backend_label": self.backend_label,
            "billing_kind": self.billing_kind,
            "ok": self.ok,
            "installed": self.installed,
            "executable": self.executable,
            "version": self.version,
            "authenticated": self.authenticated,
            "authentication_method": self.authentication_method,
            "model": self.model,
            "failure_code": self.failure_code,
            "message": self.message,
        }


__all__ = [
    "AgentRunRequest",
    "AgentRunResult",
    "BILLING_CHATGPT_SUBSCRIPTION",
    "BILLING_EXTERNAL_SUBSCRIPTION",
    "BILLING_KINDS",
    "BILLING_OFFLINE",
    "BILLING_SEPARATELY_BILLED_API",
    "BILLING_UNKNOWN",
    "BackendCapabilities",
    "BackendDiagnostic",
    "DiagnosticsReport",
    "FAILURE_CODES",
    "INTERNET_MODES",
    "InternetMode",
    "SANDBOX_MODES",
    "SandboxMode",
]
