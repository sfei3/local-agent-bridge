"""LocalAgentBridge: explicit routing of requests to registered backends."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Iterable

from . import safety
from .activity import record_result
from .backends.base import AgentBackend
from .contracts import (
    AgentRunRequest,
    AgentRunResult,
    BackendCapabilities,
    BackendDiagnostic,
    DiagnosticsReport,
)
from .errors import LocalAgentBridgeError
from .registry import BackendRegistry


class LocalAgentBridge:
    """Provider-neutral entry point for trusted local applications.

    The bridge holds explicitly registered backend instances.  It never
    instantiates backends implicitly and never falls back from one backend to
    another: the caller always names the backend it intends to bill against.
    """

    def __init__(
        self,
        backends: Iterable[AgentBackend] = (),
        *,
        registry: BackendRegistry | None = None,
    ) -> None:
        self._registry = registry if registry is not None else BackendRegistry()
        for backend in backends:
            self._registry.register(backend)

    def register(self, backend: AgentBackend) -> None:
        self._registry.register(backend)

    @property
    def backend_ids(self) -> tuple[str, ...]:
        return self._registry.ids

    def get_backend(self, backend_id: str) -> AgentBackend:
        """Return the registered backend or raise ``UnsupportedBackendError``."""

        return self._registry.get(backend_id)

    def run(self, request: AgentRunRequest, *, backend_id: str) -> AgentRunResult:
        """Execute *request* on exactly the named backend.

        Raises :class:`UnsupportedBackendError` when ``backend_id`` is not
        registered.  The returned result always records the actual backend id
        and billing kind of the backend that executed.
        """

        backend = self._registry.get(backend_id)
        capabilities = getattr(backend, "capabilities", None)
        if not isinstance(capabilities, BackendCapabilities):
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} did not expose valid BackendCapabilities"
            )
        if (
            not isinstance(capabilities.supports_structured_output, bool)
            or not isinstance(capabilities.supports_file_artifacts, bool)
            or not isinstance(capabilities.sandbox_modes, tuple)
            or any(not isinstance(mode, str) for mode in capabilities.sandbox_modes)
            or not isinstance(capabilities.internet_modes, tuple)
            or any(not isinstance(mode, str) for mode in capabilities.internet_modes)
        ):
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} exposed malformed capabilities"
            )
        if request.sandbox not in capabilities.sandbox_modes:
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} does not support sandbox {request.sandbox!r}"
            )
        if request.internet_mode not in capabilities.internet_modes:
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} does not support internet mode "
                f"{request.internet_mode!r}"
            )
        if request.output_schema is not None and not capabilities.supports_structured_output:
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} does not support structured output"
            )
        if request.sandbox == "workspace-write" and not capabilities.supports_file_artifacts:
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} does not support file artifacts"
            )
        result = backend.run(request)
        if not isinstance(result, AgentRunResult):
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} returned an invalid AgentRunResult"
            )
        if result.backend_id != backend.backend_id:
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} returned a result claiming to be "
                f"{result.backend_id!r}; refusing to relay mislabeled billing evidence"
            )
        if result.billing_kind != backend.billing_kind:
            raise LocalAgentBridgeError(
                f"backend {backend.backend_id!r} returned billing_kind "
                f"{result.billing_kind!r}, expected {backend.billing_kind!r}; refusing "
                "to relay mislabeled billing evidence"
            )
        result = replace(
            result,
            backend_label=safety.shorten(
                safety.sanitize_diagnostic_text(result.backend_label), 256
            ),
            error_message=(
                safety.shorten(safety.sanitize_diagnostic_text(result.error_message), 2_000)
                if result.error_message is not None
                else None
            ),
            evidence=safety.sanitize_metadata(result.evidence),
        )
        record_result(request, result)
        return result

    def diagnose(self, backend_id: str) -> DiagnosticsReport:
        """Non-consuming health report: installation plus authentication.

        This never invokes a model and therefore never consumes usage.
        """

        backend = self._registry.get(backend_id)
        installation = backend.check_installation()
        installation = self._clean_diagnostic(installation)
        installed = bool(installation.ok)
        if not installed:
            return self._report(backend, installation, installed=False, authenticated=None)
        authentication = backend.check_authentication()
        authentication = self._clean_diagnostic(authentication)
        return self._report(
            backend,
            authentication,
            installed=True,
            authenticated=authentication.authenticated,
        )

    def connection_test(
        self,
        backend_id: str,
        workspace: str | Path | None = None,
    ) -> BackendDiagnostic:
        """Explicit round-trip test.

        This test consumes a small amount of Codex usage from your ChatGPT
        plan.  Call it only after a deliberate human action, never
        automatically.
        """

        backend = self._registry.get(backend_id)
        return self._clean_diagnostic(backend.connection_test(workspace))

    @staticmethod
    def _clean_diagnostic(diagnostic: BackendDiagnostic) -> BackendDiagnostic:
        if not isinstance(diagnostic, BackendDiagnostic):
            raise LocalAgentBridgeError("backend returned an invalid BackendDiagnostic")
        metadata = safety.sanitize_metadata(diagnostic.metadata)
        return BackendDiagnostic(
            ok=bool(diagnostic.ok),
            code=safety.shorten(safety.sanitize_diagnostic_text(diagnostic.code), 128),
            message=safety.shorten(safety.sanitize_diagnostic_text(diagnostic.message), 2_000),
            executable=(
                safety.shorten(safety.sanitize_diagnostic_text(diagnostic.executable), 1_000)
                if diagnostic.executable is not None
                else None
            ),
            version=(
                safety.shorten(safety.sanitize_diagnostic_text(diagnostic.version), 1_000)
                if diagnostic.version is not None
                else None
            ),
            authenticated=diagnostic.authenticated,
            auth_method=(
                safety.shorten(safety.sanitize_diagnostic_text(diagnostic.auth_method), 128)
                if diagnostic.auth_method is not None
                else None
            ),
            model=(
                safety.shorten(safety.sanitize_diagnostic_text(diagnostic.model), 256)
                if diagnostic.model is not None
                else None
            ),
            metadata=metadata if isinstance(metadata, dict) else {},
        )

    @staticmethod
    def _report(
        backend: AgentBackend,
        diagnostic: BackendDiagnostic,
        *,
        installed: bool,
        authenticated: bool | None,
    ) -> DiagnosticsReport:
        return DiagnosticsReport(
            backend_id=backend.backend_id,
            backend_label=safety.shorten(
                safety.sanitize_diagnostic_text(backend.display_name), 256
            ),
            billing_kind=backend.billing_kind,
            ok=bool(diagnostic.ok),
            installed=installed,
            executable=diagnostic.executable,
            version=diagnostic.version,
            authenticated=authenticated,
            authentication_method=diagnostic.auth_method,
            model=diagnostic.model,
            failure_code=None if diagnostic.ok else diagnostic.code,
            message=diagnostic.message,
        )


__all__ = ["LocalAgentBridge"]
