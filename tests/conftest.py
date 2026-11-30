from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

# Allow `import fake_codex` regardless of how pytest was invoked.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from local_agent_bridge.backends.codex_cli import CodexCLIBackend


@pytest.fixture(autouse=True)
def forbid_unmocked_codex_processes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Fail immediately if any Codex CLI backend runs without an injected fake runner.

    This guard guarantees that no bridge test can ever start a real ``codex``
    process or consume real ChatGPT-plan usage.
    """

    original = CodexCLIBackend._run_process
    monkeypatch.setenv("LOCAL_AGENT_BRIDGE_DATA", str(tmp_path / "console-data"))

    def guarded(self: CodexCLIBackend, *args: Any, **kwargs: Any) -> Any:
        if self._runner is None:
            raise AssertionError("Tests must never invoke the real Codex CLI")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(CodexCLIBackend, "_run_process", guarded)
