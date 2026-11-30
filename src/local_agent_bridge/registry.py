"""Explicit backend registry.

The registry never instantiates backends on its own and never falls back from
one backend to another.  Applications register exactly the backend instances
they intend to allow, and every lookup of an unknown id raises a stable
:class:`UnsupportedBackendError`.
"""

from __future__ import annotations

from .backends.base import AgentBackend
from .contracts import BILLING_KINDS, BackendCapabilities
from .errors import LocalAgentBridgeError, UnsupportedBackendError


class BackendRegistry:
    """Mapping of ``backend_id`` to one explicitly registered backend instance."""

    def __init__(self) -> None:
        self._backends: dict[str, AgentBackend] = {}

    def register(self, backend: AgentBackend) -> None:
        backend_id = str(getattr(backend, "backend_id", "") or "").strip()
        if not backend_id:
            raise LocalAgentBridgeError("backend must define a non-empty backend_id")
        billing_kind = str(getattr(backend, "billing_kind", "") or "")
        if billing_kind not in BILLING_KINDS:
            raise LocalAgentBridgeError(
                f"backend {backend_id!r} declares unknown billing_kind {billing_kind!r}; "
                f"expected one of: {', '.join(sorted(BILLING_KINDS))}"
            )
        display_name = getattr(backend, "display_name", None)
        if not isinstance(display_name, str) or not display_name.strip():
            raise LocalAgentBridgeError(
                f"backend {backend_id!r} must define a non-empty display_name"
            )
        capabilities = getattr(backend, "capabilities", None)
        if not isinstance(capabilities, BackendCapabilities):
            raise LocalAgentBridgeError(
                f"backend {backend_id!r} must expose BackendCapabilities"
            )
        missing_methods = [
            name
            for name in (
                "check_installation",
                "check_authentication",
                "connection_test",
                "run",
            )
            if not callable(getattr(backend, name, None))
        ]
        if missing_methods:
            raise LocalAgentBridgeError(
                f"backend {backend_id!r} is missing callable protocol members: "
                f"{', '.join(missing_methods)}"
            )
        if backend_id in self._backends:
            raise LocalAgentBridgeError(f"backend {backend_id!r} is already registered")
        self._backends[backend_id] = backend

    def get(self, backend_id: str) -> AgentBackend:
        try:
            return self._backends[str(backend_id)]
        except KeyError:
            registered = ", ".join(sorted(self._backends)) or "none"
            raise UnsupportedBackendError(
                f"backend {backend_id!r} is not registered (registered: {registered})"
            ) from None

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._backends))

    def __contains__(self, backend_id: object) -> bool:
        return backend_id in self._backends


__all__ = ["BackendRegistry"]
