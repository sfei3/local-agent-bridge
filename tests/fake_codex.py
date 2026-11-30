"""Command-shaped Codex CLI fake used by every bridge test.

The fake mimics ``codex --version``, ``codex login status``, and
``codex exec`` closely enough to exercise the backend's full control flow.
It never delegates to ``subprocess.run`` and therefore never consumes real
Codex usage.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

from local_agent_bridge.backends.codex_cli import CodexCLIBackend

FAKE_EXECUTABLE = "C:/fake-bin/codex"

CONNECTION_OK_MESSAGE = json.dumps(
    {"status": "ok", "message": CodexCLIBackend._CONNECTION_SENTINEL}
)


class FakeCodexRunner:
    def __init__(
        self,
        *,
        version_output: str = "codex-cli 9.9.9\n",
        version_exit_code: int = 0,
        auth_output: str = "Logged in using ChatGPT",
        auth_exit_code: int = 0,
        exec_exit_code: int = 0,
        exec_stdout: str | None = None,
        exec_stderr: str = "",
        files: dict[str, str] | None = None,
        final_message: str | None = "FAKE-FINAL-MESSAGE",
        raise_timeout: bool = False,
        post_exec: Callable[[Path], None] | None = None,
    ) -> None:
        self.version_output = version_output
        self.version_exit_code = version_exit_code
        self.auth_output = auth_output
        self.auth_exit_code = auth_exit_code
        self.exec_exit_code = exec_exit_code
        self.exec_stdout = exec_stdout
        self.exec_stderr = exec_stderr
        self.files = files or {}
        self.final_message = final_message
        self.raise_timeout = raise_timeout
        self.post_exec = post_exec
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        command = list(command)
        self.calls.append((command, dict(kwargs)))
        if command[1:] == ["--version"]:
            return subprocess.CompletedProcess(
                command, self.version_exit_code, self.version_output, ""
            )
        if command[1:] == ["login", "status"]:
            return subprocess.CompletedProcess(
                command, self.auth_exit_code, self.auth_output, ""
            )
        if len(command) < 2 or command[1] != "exec":
            raise AssertionError(f"Unexpected fake Codex command: {command}")
        if self.raise_timeout:
            raise subprocess.TimeoutExpired(
                command,
                kwargs.get("timeout", 1),
                output='{"type":"thread.started"}\n',
                stderr="Codex remained busy",
            )

        workspace = Path(kwargs["cwd"])
        for relative, content in self.files.items():
            destination = workspace / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(content, encoding="utf-8")
        if self.post_exec is not None:
            self.post_exec(workspace)
        if self.final_message is not None:
            final_path = Path(command[command.index("--output-last-message") + 1])
            final_path.write_text(self.final_message, encoding="utf-8")

        stdout = self.exec_stdout
        if stdout is None:
            stdout = (
                json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {"input_tokens": 12, "output_tokens": 4},
                    }
                )
                + "\n"
            )
        return subprocess.CompletedProcess(command, self.exec_exit_code, stdout, self.exec_stderr)

    @property
    def exec_calls(self) -> list[tuple[list[str], dict[str, Any]]]:
        return [call for call in self.calls if len(call[0]) > 1 and call[0][1] == "exec"]


def make_backend(tmp_path: Path, runner: Any, **kwargs: Any) -> CodexCLIBackend:
    """Backend wired to the fake runner, a fake resolver, and a test-local lock."""

    tmp_path.mkdir(parents=True, exist_ok=True)
    kwargs.setdefault("lock_path", tmp_path / "locks" / "codex.lock")
    kwargs.setdefault("timeout_seconds", 17)
    kwargs.setdefault("allowed_workspace_roots", (tmp_path,))
    return CodexCLIBackend(
        "codex",
        runner=runner,
        executable_resolver=lambda _name: FAKE_EXECUTABLE,
        **kwargs,
    )
