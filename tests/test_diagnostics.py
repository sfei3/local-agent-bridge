from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from local_agent_bridge import CONNECTION_TEST_USAGE_WARNING, LocalAgentBridge
from local_agent_bridge.backends.codex_cli import CodexCLIBackend

from fake_codex import CONNECTION_OK_MESSAGE, FAKE_EXECUTABLE, FakeCodexRunner, make_backend


def test_missing_cli_is_reported_without_starting_any_process(tmp_path: Path) -> None:
    def forbidden_runner(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("No subprocess may run when Codex is missing")

    backend = CodexCLIBackend(
        runner=forbidden_runner,
        executable_resolver=lambda _name: None,
        lock_path=tmp_path / "codex.lock",
    )

    diagnostic = backend.check_installation()

    assert diagnostic.ok is False
    assert diagnostic.code == "cli_not_installed"


def test_connection_test_retains_usage_warning_even_when_preflight_fails(
    tmp_path: Path,
) -> None:
    backend = CodexCLIBackend(
        runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("missing CLI must not start a process")
        ),
        executable_resolver=lambda _name: None,
        lock_path=tmp_path / "codex.lock",
    )

    diagnostic = backend.connection_test(tmp_path / "connection")

    assert diagnostic.code == "cli_not_installed"
    assert diagnostic.metadata["usage_warning"] == CONNECTION_TEST_USAGE_WARNING


def test_successful_installation_check_reports_version_without_usage(tmp_path: Path) -> None:
    runner = FakeCodexRunner()
    backend = make_backend(tmp_path, runner)

    diagnostic = backend.check_installation()

    assert diagnostic.ok is True
    assert diagnostic.code == "installed"
    assert diagnostic.executable == FAKE_EXECUTABLE
    assert diagnostic.version == "codex-cli 9.9.9"
    assert runner.exec_calls == []  # never consumes model usage


def test_broken_version_check_is_classified_as_unsupported_cli(tmp_path: Path) -> None:
    runner = FakeCodexRunner(version_exit_code=1, version_output="boom")
    backend = make_backend(tmp_path, runner)

    diagnostic = backend.check_installation()

    assert diagnostic.ok is False
    assert diagnostic.code == "unsupported_cli"


def test_chatgpt_authentication_is_accepted(tmp_path: Path) -> None:
    runner = FakeCodexRunner(auth_output="Logged in using ChatGPT")
    backend = make_backend(tmp_path, runner)

    diagnostic = backend.check_authentication()

    assert diagnostic.ok is True
    assert diagnostic.code == "authenticated"
    assert diagnostic.auth_method == "chatgpt"
    assert runner.exec_calls == []


@pytest.mark.parametrize(
    ("status", "exit_code", "expected_code", "expected_method"),
    [
        ("Logged in using an API key", 0, "wrong_auth_method", "api_key"),
        ("Logged in", 0, "wrong_auth_method", "unknown"),
        ("Not logged in", 1, "not_authenticated", None),
        ("Not logged in to ChatGPT", 0, "not_authenticated", None),
    ],
)
def test_api_key_and_ambiguous_authentication_are_rejected(
    tmp_path: Path,
    status: str,
    exit_code: int,
    expected_code: str,
    expected_method: str | None,
) -> None:
    runner = FakeCodexRunner(auth_output=status, auth_exit_code=exit_code)
    backend = make_backend(tmp_path, runner)

    diagnostic = backend.check_authentication()

    assert diagnostic.ok is False
    assert diagnostic.code == expected_code
    assert diagnostic.auth_method == expected_method
    assert runner.exec_calls == []


def test_bridge_diagnose_combines_checks_without_consuming_usage(tmp_path: Path) -> None:
    runner = FakeCodexRunner()
    bridge = LocalAgentBridge([make_backend(tmp_path, runner)])

    report = bridge.diagnose("codex_cli")

    assert report.ok is True
    assert report.installed is True
    assert report.authenticated is True
    assert report.authentication_method == "chatgpt"
    assert report.backend_id == "codex_cli"
    assert report.backend_label == "Codex — ChatGPT Subscription"
    assert report.billing_kind == "chatgpt_subscription"
    assert report.failure_code is None
    assert runner.exec_calls == []
    assert set(report.to_dict()) == {
        "backend_id",
        "backend_label",
        "billing_kind",
        "ok",
        "installed",
        "executable",
        "version",
        "authenticated",
        "authentication_method",
        "model",
        "failure_code",
        "message",
    }


def test_bridge_diagnose_reports_missing_installation(tmp_path: Path) -> None:
    backend = CodexCLIBackend(
        runner=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no process")),
        executable_resolver=lambda _name: None,
        lock_path=tmp_path / "codex.lock",
    )
    bridge = LocalAgentBridge([backend])

    report = bridge.diagnose("codex_cli")

    assert report.ok is False
    assert report.installed is False
    assert report.authenticated is None
    assert report.failure_code == "cli_not_installed"


def test_connection_test_is_explicit_mocked_and_labeled_as_consuming_usage(
    tmp_path: Path,
) -> None:
    runner = FakeCodexRunner(final_message=CONNECTION_OK_MESSAGE)
    bridge = LocalAgentBridge([make_backend(tmp_path, runner)])

    diagnostic = bridge.connection_test("codex_cli", tmp_path / "connection")

    assert diagnostic.ok is True
    assert diagnostic.code == "connection_ok"
    assert diagnostic.auth_method == "chatgpt"
    assert diagnostic.metadata["usage_warning"] == CONNECTION_TEST_USAGE_WARNING
    assert "consumes a small amount of Codex usage" in CONNECTION_TEST_USAGE_WARNING
    assert len(runner.exec_calls) == 1
    command, call = runner.exec_calls[0]
    assert command[command.index("--sandbox") + 1] == "read-only"
    assert call["shell"] is False


def test_connection_test_rejects_any_staged_artifact(tmp_path: Path) -> None:
    runner = FakeCodexRunner(
        final_message=CONNECTION_OK_MESSAGE,
        files={"unexpected.txt": "connection tests must not write files"},
    )
    backend = make_backend(tmp_path, runner)

    diagnostic = backend.connection_test(tmp_path / "connection")

    assert diagnostic.ok is False
    assert diagnostic.code == "unsafe_workspace"
    assert diagnostic.metadata["usage_warning"] == CONNECTION_TEST_USAGE_WARNING


def test_connection_test_rejects_link_in_reserved_temp_tree(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()

    def plant_link(workspace: Path) -> None:
        try:
            os.symlink(
                outside,
                workspace / ".local-agent-tmp" / "escape",
                target_is_directory=True,
            )
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"symlinks unavailable: {exc}")

    runner = FakeCodexRunner(
        final_message=CONNECTION_OK_MESSAGE,
        post_exec=plant_link,
    )
    backend = make_backend(tmp_path, runner)

    diagnostic = backend.connection_test(tmp_path / "connection")

    assert diagnostic.ok is False
    assert diagnostic.code == "unsafe_workspace"


def test_connection_failure_returns_sanitized_evidence_without_secrets(
    tmp_path: Path,
) -> None:
    secret = "bridge-sensitive-token-value"
    stdout = "\n".join(
        (
            '{"type":"thread.started","thread_id":"thread-test-123"}',
            (
                '{"type":"error","error":{"code":"invalid_json_schema",'
                '"message":"schema rejected","access_token":"' + secret + '"}}'
            ),
            '{"type":"turn.failed"}',
        )
    )
    runner = FakeCodexRunner(exec_exit_code=1, exec_stdout=stdout)
    backend = make_backend(tmp_path, runner)

    diagnostic = backend.connection_test(tmp_path / "connection")

    assert diagnostic.ok is False
    assert diagnostic.code == "invalid_response_schema"
    assert "thread_id" not in diagnostic.message
    assert "invalid_json_schema" not in diagnostic.message
    details = json.dumps(diagnostic.to_dict()["metadata"], sort_keys=True)
    assert "invalid_json_schema" in details
    assert "thread-test-123" in details
    assert secret not in details
    assert "[REDACTED]" in details


def test_model_detection_never_inspects_codex_configuration(tmp_path: Path) -> None:
    assert make_backend(tmp_path, FakeCodexRunner()).detect_model() is None
    assert (
        make_backend(tmp_path, FakeCodexRunner(), model="gpt-test-codex").detect_model()
        == "gpt-test-codex"
    )
