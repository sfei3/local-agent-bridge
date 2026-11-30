"""The small typed protocol every execution backend must satisfy.

Future adapters (for example a Claude Code CLI backend, a separately billed
OpenAI or Anthropic API backend, or a Codex SDK backend) implement this same
protocol and are registered explicitly.  No backend may silently substitute
another backend, and API-backed backends must carry their own distinct
billing kind plus explicit user confirmation before use.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from ..contracts import (
    AgentRunRequest,
    AgentRunResult,
    BackendCapabilities,
    BackendDiagnostic,
)


@runtime_checkable
class AgentBackend(Protocol):
    """One locally invokable agent execution backend."""

    backend_id: str
    display_name: str
    billing_kind: str

    @property
    def capabilities(self) -> BackendCapabilities: ...

    def check_installation(self) -> BackendDiagnostic:
        """Verify the backend is installed. Must not consume model usage."""
        ...

    def check_authentication(self) -> BackendDiagnostic:
        """Verify authentication state. Must not consume model usage."""
        ...

    def connection_test(
        self,
        workspace: str | Path | None = None,
    ) -> BackendDiagnostic:
        """Round-trip test that DOES consume model usage; must be explicit."""
        ...

    def run(self, request: AgentRunRequest) -> AgentRunResult:
        """Execute one bounded request and return an auditable result."""
        ...


__all__ = ["AgentBackend"]
