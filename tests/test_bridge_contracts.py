from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from local_agent_bridge import (
    AgentRunRequest,
    AgentRunResult,
    BackendCapabilities,
    BackendDiagnostic,
    LocalAgentBridge,
    LocalAgentBridgeError,
)


class StubBackend:
    backend_id = "stub"
    display_name = "Stub"
    billing_kind = "offline"

    def __init__(
        self,
        *,
        capabilities: BackendCapabilities | None = None,
        result_billing: str = "offline",
    ) -> None:
        self._capabilities = capabilities or BackendCapabilities(
            supports_structured_output=True,
            supports_file_artifacts=True,
            sandbox_modes=("read-only", "workspace-write"),
        )
        self.result_billing = result_billing
        self.run_calls = 0
        self.connection_workspace: str | Path | None = None

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._capabilities

    def check_installation(self) -> BackendDiagnostic:
        return BackendDiagnostic(
            ok=True,
            code="installed",
            message='installed access_token="plain-secret"',
            metadata={"api_key": "not-token-shaped", "normal": "kept"},
        )

    def check_authentication(self) -> BackendDiagnostic:
        return BackendDiagnostic(
            ok=True,
            code="authenticated",
            message='authenticated access_token="plain-secret"',
        )

    def connection_test(self, workspace: str | Path | None = None) -> BackendDiagnostic:
        self.connection_workspace = workspace
        return BackendDiagnostic(
            ok=False,
            code="command_failed",
            message="failed",
            metadata={"refresh_token": "plain-secret", "detail": "safe"},
        )

    def run(self, request: AgentRunRequest) -> AgentRunResult:
        self.run_calls += 1
        return AgentRunResult(
            ok=True,
            request_id=request.request_id or "generated",
            backend_id=self.backend_id,
            backend_label=self.display_name,
            billing_kind=self.result_billing,
            final_text="done",
            evidence={"request_metadata": {"password": "plain-secret", "note": "kept"}},
        )


def make_request(tmp_path: Path, **changes: Any) -> AgentRunRequest:
    values: dict[str, Any] = {
        "app_id": "test",
        "prompt": "do it",
        "workspace": tmp_path / "workspace",
        "request_id": "req-1",
    }
    values.update(changes)
    return AgentRunRequest(**values)


def test_bridge_rejects_result_billing_mismatch(tmp_path: Path) -> None:
    backend = StubBackend(result_billing="separately_billed_api")
    bridge = LocalAgentBridge([backend])

    with pytest.raises(LocalAgentBridgeError, match="billing_kind"):
        bridge.run(make_request(tmp_path), backend_id="stub")


def test_registry_rejects_structurally_incomplete_backend() -> None:
    class IncompleteBackend:
        backend_id = "incomplete"
        display_name = "Incomplete"
        billing_kind = "offline"
        capabilities = BackendCapabilities(sandbox_modes=("read-only",))

    with pytest.raises(LocalAgentBridgeError, match="protocol members"):
        LocalAgentBridge([IncompleteBackend()])  # type: ignore[list-item]


@pytest.mark.parametrize(
    ("capabilities", "request_changes", "message"),
    [
        (BackendCapabilities(sandbox_modes=()), {}, "sandbox"),
        (
            BackendCapabilities(
                supports_structured_output=False,
                supports_file_artifacts=True,
                sandbox_modes=("read-only",),
            ),
            {"output_schema": {"type": "object"}},
            "structured output",
        ),
        (
            BackendCapabilities(
                supports_structured_output=True,
                supports_file_artifacts=False,
                sandbox_modes=("workspace-write",),
            ),
            {"sandbox": "workspace-write"},
            "file artifacts",
        ),
        (
            BackendCapabilities(
                supports_structured_output=True,
                supports_file_artifacts=True,
                sandbox_modes=("read-only",),
                internet_modes=("disabled",),
            ),
            {"internet_mode": "live_research"},
            "internet mode",
        ),
    ],
)
def test_capability_mismatch_is_rejected_before_backend_run(
    tmp_path: Path,
    capabilities: BackendCapabilities,
    request_changes: dict[str, Any],
    message: str,
) -> None:
    backend = StubBackend(capabilities=capabilities)
    bridge = LocalAgentBridge([backend])

    with pytest.raises(LocalAgentBridgeError, match=message):
        bridge.run(make_request(tmp_path, **request_changes), backend_id="stub")

    assert backend.run_calls == 0


def test_bridge_sanitizes_diagnostics_and_passes_connection_workspace(
    tmp_path: Path,
) -> None:
    backend = StubBackend()
    bridge = LocalAgentBridge([backend])

    report = bridge.diagnose("stub")
    diagnostic = bridge.connection_test("stub", tmp_path / "connection")

    assert "plain-secret" not in report.message
    assert diagnostic.metadata == {"refresh_token": "[REDACTED]", "detail": "safe"}
    assert backend.connection_workspace == tmp_path / "connection"


def test_bridge_sanitizes_result_evidence_metadata(tmp_path: Path) -> None:
    bridge = LocalAgentBridge([StubBackend()])

    result = bridge.run(make_request(tmp_path), backend_id="stub")

    assert result.evidence["request_metadata"] == {
        "password": "[REDACTED]",
        "note": "kept",
    }
