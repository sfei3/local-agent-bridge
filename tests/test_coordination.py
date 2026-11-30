from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from local_agent_bridge import AgentRunRequest, BackendBusyError, CrossProcessLock
from local_agent_bridge.coordination import default_codex_lock_path

from fake_codex import FakeCodexRunner, make_backend


def test_lock_is_exclusive_across_independent_handles(tmp_path: Path) -> None:
    path = tmp_path / "codex.lock"
    first = CrossProcessLock(path)
    second = CrossProcessLock(path)

    assert first.try_acquire() is True
    assert first.is_held is True
    assert second.try_acquire() is False
    assert second.acquire(timeout_seconds=0.2, poll_interval=0.05) is False

    first.release()
    assert first.is_held is False
    assert second.try_acquire() is True
    second.release()


def test_lock_release_is_idempotent_and_reusable(tmp_path: Path) -> None:
    lock = CrossProcessLock(tmp_path / "codex.lock")

    lock.release()  # never held; must not raise
    assert lock.try_acquire() is True
    lock.release()
    lock.release()
    assert lock.try_acquire() is True
    lock.release()


def test_hold_raises_backend_busy_when_lock_is_taken(tmp_path: Path) -> None:
    path = tmp_path / "codex.lock"
    holder = CrossProcessLock(path)
    assert holder.try_acquire() is True
    try:
        waiter = CrossProcessLock(path)
        with pytest.raises(BackendBusyError) as excinfo:
            with waiter.hold(timeout_seconds=0.1):
                pass
        assert excinfo.value.failure_code == "backend_busy"
    finally:
        holder.release()


def test_lock_is_not_reentrant(tmp_path: Path) -> None:
    lock = CrossProcessLock(tmp_path / "codex.lock")
    assert lock.try_acquire() is True
    try:
        with pytest.raises(RuntimeError):
            lock.try_acquire()
    finally:
        lock.release()


def test_backend_returns_stable_backend_busy_failure_when_slot_is_held(
    tmp_path: Path,
) -> None:
    lock_path = tmp_path / "locks" / "codex.lock"
    holder = CrossProcessLock(lock_path)
    holder.path.parent.mkdir(parents=True, exist_ok=True)
    assert holder.try_acquire() is True
    try:
        runner = FakeCodexRunner()
        backend = make_backend(
            tmp_path, runner, lock_path=lock_path, busy_timeout_seconds=0.1
        )
        request = AgentRunRequest(
            app_id="ledger",
            prompt="Summarize.",
            workspace=tmp_path / "workspace",
            sandbox="read-only",
            timeout_seconds=17,
        )

        result = backend.run(request)

        assert result.ok is False
        assert result.failure_code == "backend_busy"
        assert result.backend_id == "codex_cli"
        # Diagnostics ran, but no usage-consuming exec ever started.
        assert runner.exec_calls == []
    finally:
        holder.release()


def test_serialized_execution_reacquires_after_previous_run_finishes(
    tmp_path: Path,
) -> None:
    runner = FakeCodexRunner()
    backend = make_backend(tmp_path, runner)
    request = AgentRunRequest(
        app_id="ledger",
        prompt="Summarize.",
        workspace=tmp_path / "workspace",
        sandbox="read-only",
        timeout_seconds=17,
    )

    first = backend.run(request)
    second = backend.run(request)

    assert first.ok is True and second.ok is True
    assert len(runner.exec_calls) == 2
    assert backend._execution_lock.is_held is False


def test_default_lock_path_is_shared_and_user_scoped() -> None:
    path = default_codex_lock_path()

    assert path.name == "codex-cli.lock"
    assert ".local-agent-bridge" in str(path)
    assert str(Path.home()) in str(path)


@pytest.mark.parametrize("terminate_holder", [False, True])
def test_lock_is_cross_process_and_released_after_exit_or_termination(
    tmp_path: Path,
    terminate_holder: bool,
) -> None:
    lock_path = tmp_path / "cross-process.lock"
    ready_path = tmp_path / "holder.ready"
    helper = "\n".join(
        (
            "import sys, time",
            "from pathlib import Path",
            "from local_agent_bridge import CrossProcessLock",
            "lock = CrossProcessLock(Path(sys.argv[1]))",
            "if not lock.try_acquire(): raise SystemExit(20)",
            "Path(sys.argv[2]).write_text('ready', encoding='utf-8')",
            "time.sleep(float(sys.argv[3]))",
            "lock.release()",
        )
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            helper,
            str(lock_path),
            str(ready_path),
            "30" if terminate_holder else "0.4",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        env=os.environ.copy(),
    )
    contender = CrossProcessLock(lock_path)
    try:
        deadline = time.monotonic() + 5.0
        while not ready_path.is_file() and time.monotonic() < deadline:
            if process.poll() is not None:
                detail = process.stderr.read() if process.stderr is not None else ""
                raise AssertionError(
                    f"lock-holder helper exited {process.returncode}: {detail}"
                )
            time.sleep(0.02)
        assert ready_path.is_file(), "lock-holder helper did not become ready"

        assert contender.acquire(timeout_seconds=0.2, poll_interval=0.02) is False

        if terminate_holder:
            process.terminate()
        process.wait(timeout=5.0)

        assert contender.acquire(timeout_seconds=2.0, poll_interval=0.02) is True
        contender.release()
    finally:
        contender.release()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5.0)
        if process.stderr is not None:
            process.stderr.close()
