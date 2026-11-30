"""Stable exception types shared by the bridge, registry, and backends."""

from __future__ import annotations


class LocalAgentBridgeError(Exception):
    """Base class for every error raised by local_agent_bridge."""

    failure_code: str | None = None


class RequestValidationError(LocalAgentBridgeError, ValueError):
    """An AgentRunRequest violated a construction-time invariant."""


class UnsupportedBackendError(LocalAgentBridgeError):
    """A caller requested a backend id that is not registered."""

    failure_code = "unsupported_backend"


class BackendBusyError(LocalAgentBridgeError):
    """Another process currently holds the serialized execution slot."""

    failure_code = "backend_busy"


class PathSafetyError(LocalAgentBridgeError, ValueError):
    """A path escaped its permitted root or is an unsafe filesystem entry."""

    failure_code = "unsafe_workspace"


class ResourceLimitError(LocalAgentBridgeError):
    """Generated output exceeded a configured file, byte, or entry limit."""

    failure_code = "resource_limit"


__all__ = [
    "BackendBusyError",
    "LocalAgentBridgeError",
    "PathSafetyError",
    "RequestValidationError",
    "ResourceLimitError",
    "UnsupportedBackendError",
]
