from __future__ import annotations

import dataclasses
import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

import local_agent_bridge
from local_agent_bridge import (
    BILLING_CHATGPT_SUBSCRIPTION,
    BILLING_KINDS,
    FAILURE_CODES,
    INTERNET_MODES,
    SANDBOX_MODES,
    AgentRunRequest,
    AgentRunResult,
    BackendCapabilities,
    BackendDiagnostic,
    CodexCLIBackend,
    LocalAgentBridge,
    RequestValidationError,
)


def request(**overrides: object) -> AgentRunRequest:
    values: dict[str, object] = {
        "app_id": "ledger",
        "prompt": "Summarize the exported transactions.",
        "workspace": Path("C:/tmp/ledger-out"),
        "sandbox": "read-only",
        "timeout_seconds": 60.0,
    }
    values.update(overrides)
    return AgentRunRequest(**values)  # type: ignore[arg-type]


def test_package_exposes_a_complete_stable_public_api() -> None:
    assert local_agent_bridge.__version__ == "0.2.0"
    for name in local_agent_bridge.__all__:
        assert getattr(local_agent_bridge, name, None) is not None, name
    assert SANDBOX_MODES == ("read-only", "workspace-write")
    assert INTERNET_MODES == ("disabled", "live_research")
    assert BILLING_CHATGPT_SUBSCRIPTION in BILLING_KINDS
    assert {
        "cli_not_installed",
        "unsupported_cli",
        "not_authenticated",
        "wrong_auth_method",
        "backend_busy",
        "usage_limit",
        "command_failed",
        "timeout",
        "malformed_output",
        "invalid_response_schema",
        "no_artifact",
        "unsafe_workspace",
        "resource_limit",
        "unsupported_backend",
        "internet_policy_violation",
        "research_not_performed",
    } <= FAILURE_CODES


def test_request_is_frozen_and_normalizes_workspace_to_a_path() -> None:
    item = request(
        workspace="C:/tmp/elsewhere",
        metadata={"nested": {"items": [1, 2]}},
    )

    assert isinstance(item.workspace, Path)
    with pytest.raises(dataclasses.FrozenInstanceError):
        item.prompt = "changed"  # type: ignore[misc]
    with pytest.raises(TypeError):
        item.metadata["injected"] = True  # type: ignore[index]
    with pytest.raises(TypeError):
        item.metadata["nested"]["items"] += (3,)  # type: ignore[index,operator]


@pytest.mark.parametrize(
    "overrides",
    [
        {"app_id": " "},
        {"prompt": ""},
        {"sandbox": "full-access"},
        {"sandbox": "danger-full-access"},
        {"internet_mode": "indexed"},
        {"internet_mode": "unrestricted"},
        {"timeout_seconds": 0},
        {"timeout_seconds": -5},
        {"timeout_seconds": True},
        {"timeout_seconds": math.nan},
        {"timeout_seconds": math.inf},
        {"request_id": "  "},
        {"request_id": "../escape"},
        {"request_id": "..\\escape"},
        {"request_id": "a/b"},
        {"request_id": "a\\b"},
        {"request_id": "/absolute"},
        {"request_id": "C:\\absolute"},
        {"request_id": "."},
        {"request_id": ".."},
        {"app_id": 123},
        {"prompt": object()},
        {"workspace": 123},
        {"workspace": "   "},
        {"output_schema": ["not", "a", "mapping"]},
        {"output_schema": {"maximum": math.nan}},
        {"output_schema": {1: "non-string-key"}},
        {"metadata": {"handle": object()}},
        {"metadata": {"value": math.inf}},
        {"metadata": {1: "non-string-key"}},
    ],
)
def test_invalid_requests_are_rejected_at_construction(overrides: dict[str, object]) -> None:
    with pytest.raises(RequestValidationError):
        request(**overrides)


def test_output_schema_depth_size_and_cycles_are_bounded_before_execution() -> None:
    deep: dict[str, object] = {"type": "string"}
    for _ in range(34):
        deep = {"nested": deep}
    with pytest.raises(RequestValidationError, match="depth"):
        request(output_schema=deep)

    with pytest.raises(RequestValidationError, match="encoded size"):
        request(output_schema={"description": "x" * (257 * 1024)})

    recursive: dict[str, object] = {}
    recursive["self"] = recursive
    with pytest.raises(RequestValidationError, match="cycles"):
        request(output_schema=recursive)


def test_request_metadata_has_independent_depth_and_size_bounds() -> None:
    deep: dict[str, object] = {"value": 1}
    for _ in range(18):
        deep = {"nested": deep}
    with pytest.raises(RequestValidationError, match="depth"):
        request(metadata=deep)

    with pytest.raises(RequestValidationError, match="encoded size"):
        request(metadata={"note": "x" * (65 * 1024)})


def test_result_is_frozen_and_serializes_without_secret_fields() -> None:
    stamp = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    result = AgentRunResult(
        ok=True,
        request_id="req-1",
        backend_id="codex_cli",
        backend_label="Codex — ChatGPT Subscription",
        billing_kind="chatgpt_subscription",
        authentication_method="chatgpt",
        final_text="done",
        artifact_files=("C:/tmp/out/report.md",),
        started_at=stamp,
        completed_at=stamp,
        duration_seconds=0.0,
        evidence={"exit_code": 0, "nested": {"items": [1, 2]}},
    )

    with pytest.raises(dataclasses.FrozenInstanceError):
        result.ok = False  # type: ignore[misc]
    with pytest.raises(TypeError):
        result.evidence["injected"] = True  # type: ignore[index]
    with pytest.raises(TypeError):
        result.evidence["nested"]["items"] += (3,)  # type: ignore[index,operator]
    assert result.artifact_files == (Path("C:/tmp/out/report.md"),)
    serialized = result.to_dict()
    assert serialized["billing_kind"] == "chatgpt_subscription"
    assert serialized["started_at"] == "2026-01-02T03:04:05+00:00"
    assert set(serialized) == {
        "ok",
        "request_id",
        "backend_id",
        "backend_label",
        "billing_kind",
        "authentication_method",
        "model",
        "final_text",
        "structured_output",
        "artifact_files",
        "failure_code",
        "error_message",
        "exit_code",
        "started_at",
        "completed_at",
        "duration_seconds",
        "evidence",
    }


def test_diagnostic_to_dict_never_contains_credential_fields() -> None:
    diagnostic = BackendDiagnostic(
        ok=True,
        code="authenticated",
        message="ok",
        metadata={"nested": {"items": [1, 2]}},
    )

    with pytest.raises(TypeError):
        diagnostic.metadata["injected"] = True  # type: ignore[index]
    with pytest.raises(AttributeError):
        diagnostic.metadata["nested"]["items"].append(3)  # type: ignore[union-attr]

    assert set(diagnostic.to_dict()) == {
        "ok",
        "code",
        "message",
        "executable",
        "version",
        "authenticated",
        "auth_method",
        "model",
        "metadata",
    }
    assert diagnostic.to_dict()["metadata"] == {"nested": {"items": [1, 2]}}


def test_codex_backend_declares_its_billing_identity_and_capabilities() -> None:
    backend = CodexCLIBackend(runner=lambda *a, **k: None, executable_resolver=lambda _n: None)

    assert backend.backend_id == "codex_cli"
    assert backend.display_name == "Codex — ChatGPT Subscription"
    assert backend.billing_kind == "chatgpt_subscription"
    assert backend.capabilities == BackendCapabilities(
        supports_structured_output=True,
        supports_file_artifacts=True,
        sandbox_modes=("read-only", "workspace-write"),
        internet_modes=("disabled", "live_research"),
    )


def test_bridge_is_importable_and_starts_empty() -> None:
    bridge = LocalAgentBridge()

    assert bridge.backend_ids == ()
